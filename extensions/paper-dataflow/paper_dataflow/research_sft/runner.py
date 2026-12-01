"""Persistent, CLI-first orchestration of all six research SFT stages."""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from .catalog import audit_text_overlap, catalog
from .common import TASKS, Ledger, digest, file_hash, load_config, read_json, read_jsonl, require, write_json, write_jsonl
from .evidence import prepare, validate_chunk
from .model import BudgetServing, call_operator
from .protocol import CANDIDATE, GENERATION_SCHEMA, GENERATOR_SYSTEM, REPAIR_SYSTEM, REVIEW_SCHEMA, REVIEW_SYSTEM, TASK_PROMPTS, VERSION
from .quality import candidate_from_model, merge_reviews, numeric_check, parse_candidates
from .release import import_decisions, publish, select
from .training import TokenCounter, sample_hash, tokenizer_fingerprint, training_record, validate_factory


def balanced_papers(papers, seed):
    groups = defaultdict(list)
    for p in sorted(papers, key=lambda p: digest([seed,p["paper_id"]])):
        groups[p["research_area"]].append(p)
    result = []
    while any(groups.values()):
        for area in sorted(groups):
            if groups[area]:
                result.append(groups[area].pop())
    return result


class ResearchPipeline:
    def __init__(self, config_path, run_dir):
        self.config = load_config(config_path)
        self.root = Path(run_dir).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.counter, self._ledger, self._services = None, None, {}

    def freeze(self):
        c = self.config
        source = Path(c["catalog_path"]).expanduser().resolve(strict=True)
        config = {k:v for k,v in c.items() if not k.startswith("_")}
        code = {p.name:file_hash(p) for p in Path(__file__).parent.glob("*.py")}
        signature = {"config":config, "catalog_sha256":file_hash(source),
                     "implementation_hash":digest(code), "protocol_version":VERSION}
        if c.get("tokenizer_path"):
            signature["tokenizer_fingerprint"] = tokenizer_fingerprint(c["tokenizer_path"])
        frozen = self.root/"run.json"
        if frozen.exists():
            require(read_json(frozen)==signature, "Run inputs/config/code changed; use a new run directory")
        else:
            write_json(frozen, signature)
        if not (self.root/"split_manifest.json").exists():
            papers = catalog(read_jsonl(source), seed=c["seed"],
                             sizes=c.get("auto_split_sizes"), area_quotas=c.get("train_area_quotas"))
            counts = Counter(p["split"] for p in papers)
            for split,n in c.get("expected_splits",{}).items():
                require(counts[split]==n, f"Expected {n} {split} papers, found {counts[split]}")
            write_json(self.root/"split_manifest.json", {"papers":papers,"counts":dict(counts),
                       "catalog_sha256":file_hash(source),"status":"VERSION_GROUPS_FROZEN_TEXT_AUDIT_PENDING"})
            write_json(self.root/"split_manifest.integrity.json",{"sha256":file_hash(self.root/"split_manifest.json")})
            write_jsonl(self.root/"selected_train.jsonl",[p for p in papers if p["split"]=="train"])
            write_jsonl(self.root/"heldout_manifest.jsonl",[p for p in papers if p["split"] in {"validation","test"}])
        require(file_hash(self.root/"split_manifest.json")==read_json(self.root/"split_manifest.integrity.json")["sha256"],
                "Frozen paper split manifest changed")
        return read_json(self.root/"split_manifest.json")["papers"]

    def plan(self):
        papers = self.freeze()
        keys = ("tokenizer_path","embedding_model_path","semantic_threshold","semantic_calibration_id",
                "generator","reviewer","max_cost")
        count = sum(p["split"]=="train" for p in papers)
        report = {"mode":self.config["mode"],"papers_by_split":dict(Counter(p["split"] for p in papers)),
                  "target_by_task":{t:count*self.config["tasks"][t]["target"] for t in TASKS},
                  "initial_candidate_target":count*sum(self.config["tasks"][t]["initial"] for t in TASKS),
                  "parser_backend":self.config.get("parser_backend","mineru4"),
                  "missing_live_bindings":[k for k in keys if self.config.get(k) is None],
                  "note":"No inference; corpus relevance and near-duplicate review remain necessary."}
        write_json(self.root/"plan.json",report)
        return report

    def attach_evidence(self,source):
        """Reuse integrity-checked preparation when API bindings change; never reuse sample approvals."""
        import shutil
        self.freeze()
        source=Path(source).resolve(strict=True)
        require(source!=self.root,"Source and destination runs must differ")
        old=read_json(source/"run.json")["config"]
        require(old["mode"]==self.config["mode"],"Cannot attach demo evidence to live runs")
        old_integrity=read_json(source/"evidence_manifest.json")
        require(old_integrity["catalog_sha256"]==file_hash(self.config["catalog_path"]),"Different source catalogs")
        keys=("parser_backend","cpu_tables") if self.config.get("parser_backend")=="pymupdf" else (
            "parser_backend","tokenizer_path","chunk_tokens","mineru_script")
        require(all(old.get(k)==self.config.get(k) for k in keys),"Different evidence preparation parameters")
        for name,expected in old_integrity["files"].items():
            require(file_hash(source/name)==expected,"Source evidence was modified")
        names=(*old_integrity["files"],"evidence_manifest.json","paper_index.jsonl","parse_failures.jsonl","preparation_summary.json")
        for name in names:
            require(not (self.root/name).exists(),"Destination already has prepared evidence")
        for name in names:
            shutil.copyfile(source/name,self.root/name)
        if self.config["mode"]=="live" and self.config.get("parser_backend")=="pymupdf":
            from .cpu_parser import cpu_chunks
            from .evidence import extract_tables
            papers={p["paper_id"]:p for p in self.freeze()}
            all_pages=read_jsonl(self.root/"pages.jsonl")
            by_doc=defaultdict(list)
            for page in all_pages:
                by_doc[page["document_id"]].append(page)
            chunks=[]
            for paper in papers.values():
                if paper["split"]=="train" and paper["document_id"] in by_doc:
                    chunks.extend(cpu_chunks(paper,by_doc[paper["document_id"]],self.config))
            tables=[t for c in chunks for t in extract_tables(c)]
            write_jsonl(self.root/"chunks.jsonl",chunks)
            write_jsonl(self.root/"tables.jsonl",tables)
            summary=read_json(self.root/"preparation_summary.json")
            summary.update(chunks=len(chunks),tables=len(tables),rechunked_from_saved_pages=True)
            write_json(self.root/"preparation_summary.json",summary)
            write_json(self.root/"evidence_manifest.json",{"files":{name:file_hash(self.root/name) for name in
                ("pages.jsonl","chunks.jsonl","tables.jsonl")},"catalog_sha256":file_hash(self.config["catalog_path"])})
            write_jsonl(self.root/"paper_index.jsonl",[
                {"paper_id":p["paper_id"],"title":p["title"],"chunk_ids":[c["chunk_id"] for c in chunks if c["paper_id"]==p["paper_id"]]}
                for p in papers.values() if p["split"]=="train"])
        self.evidence()
        write_json(self.root/"attached_evidence.json",{"source_run":str(source),"integrity":old_integrity})
        return {"attached_from":str(source),"preparation":read_json(self.root/"preparation_summary.json")}

    def token_counter(self):
        if self.counter is None:
            if self.config["mode"]=="live":
                require(self.config.get("tokenizer_path"),"Bind training tokenizer before generation/selection")
            self.counter = TokenCounter(self.config)
        return self.counter

    def service(self, role):
        if role in self._services:
            return self._services[role]
        if self.config["mode"]=="demo":
            from .demo import demo_serving
            serving = demo_serving()
        else:
            binding = self.config.get(role)
            require(binding is not None,f"Bind {role} API service")
            require(self.config.get("max_cost") is not None,"Set max_cost before model calls")
            if self._ledger is None:
                self._ledger = Ledger(self.root/"requests.sqlite3",self.config["max_model_requests"],self.config["max_cost"])
            from transformers import AutoTokenizer
            require(binding.get("tokenizer_path"),"Bind tokenizer matching each serving model")
            tok = AutoTokenizer.from_pretrained(binding["tokenizer_path"],local_files_only=True,trust_remote_code=False)
            serving = BudgetServing(binding,self._ledger,role,lambda text:len(tok.encode(text,add_special_tokens=False)),
                                    retries=self.config.get("network_retries",2))
        self._services[role] = serving
        return serving

    def close(self):
        if self._ledger:
            write_jsonl(self.root/"request_ledger.jsonl",self._ledger.report())
            self._ledger.close()
            self._ledger = None
        for serving in self._services.values():
            if hasattr(serving,"cleanup"):
                serving.cleanup()
        self._services.clear()

    def prepare(self, limit=None):
        train = balanced_papers([p for p in self.freeze() if p["split"]=="train"],self.config["seed"])
        selected = train[:limit] if limit else train
        pages,chunks,tables,failures = prepare(selected,self.config,self.root,
            read_jsonl(self.config["demo_pages"]) if self.config["mode"]=="demo" else None,
            read_jsonl(self.config["demo_chunks"]) if self.config["mode"]=="demo" else None)
        audit_text_overlap(chunks)
        if self.config.get("corpus_text_audit_path"):
            audit = read_json(self.config["corpus_text_audit_path"])
            require(audit["catalog_sha256"]==file_hash(self.config["catalog_path"]),"Stale text audit")
            require(not audit["cross_split_duplicates"],"Resolve cross-split near-duplicates")
        report = {"prepared_papers":len({c["paper_id"] for c in chunks}),"selected":len(selected),
                  "training_total":len(train),"pages":len(pages),"chunks":len(chunks),
                  "tables":len(tables),"failures":len(failures),"parser":self.config.get("parser_backend","mineru4")}
        write_json(self.root/"evidence_manifest.json",{"files":{name:file_hash(self.root/name) for name in
            ("pages.jsonl","chunks.jsonl","tables.jsonl")},"catalog_sha256":file_hash(self.config["catalog_path"])})
        write_json(self.root/"preparation_summary.json",report)
        return report

    def evidence(self):
        papers = {p["paper_id"]:p for p in self.freeze()}
        integrity=read_json(self.root/"evidence_manifest.json")
        for name, expected in integrity["files"].items():
            require(file_hash(self.root/name)==expected, "Prepared evidence changed: "+name)
        if self.config["mode"]=="live" and self.config.get("corpus_text_audit_path"):
            audit=read_json(self.config["corpus_text_audit_path"])
            require(audit["catalog_sha256"]==file_hash(self.config["catalog_path"]), "Stale text audit")
            require(not audit["cross_split_duplicates"] and not audit["failures"], "Resolve corpus overlap/audit failures first")
        pages = {(p["document_id"],p["page_number"]):p for p in read_jsonl(self.root/"pages.jsonl")}
        chunks = {c["chunk_id"]:c for c in read_jsonl(self.root/"chunks.jsonl")}
        tables = {t["table_id"]:t for t in read_jsonl(self.root/"tables.jsonl")}
        for c in chunks.values():
            require(c["paper_id"] in papers and papers[c["paper_id"]]["split"]=="train","Unknown/heldout paper")
            validate_chunk(c,pages)
        return papers,pages,chunks,tables

    def build_packets(self, shortages=None, round_number=0):
        papers,pages,chunks,tables = self.evidence()
        scope = self.config.get("selection_paper_ids")
        if scope is not None:
            require(scope and len(scope)==len(set(scope)), "Invalid pilot paper scope")
            require(all(pid in papers and papers[pid]["split"]=="train" for pid in scope),
                    "Pilot scope must contain only known training papers")
            papers = {pid: papers[pid] for pid in scope}
        counter = self.token_counter()
        packets,skipped = [],[]
        grouped = defaultdict(list)
        for chunk in chunks.values():
            if chunk["eligible_for_qa"]:
                grouped[chunk["paper_id"]].append(chunk)
        requests = shortages if shortages is not None else [
            {"paper_id":p["paper_id"],"task_type":t,"missing":self.config["tasks"][t]["initial"]}
            for p in papers.values() if p["split"]=="train" for t in TASKS]
        negative_count=int(sum(p["split"]=="train" for p in papers.values())*
                           self.config["tasks"]["literature_evidence"]["target"]*
                           self.config.get("insufficient_evidence_fraction",0.1))
        negative_papers={p["paper_id"] for p in balanced_papers(
            [p for p in papers.values() if p["split"]=="train"],self.config["seed"])[:negative_count]}
        remaining = defaultdict(lambda:6)
        previous = read_jsonl(self.root/"candidates.jsonl") if (self.root/"candidates.jsonl").exists() else []
        for request in requests:
            pid,task,n = request["paper_id"],request["task_type"],request["missing"]
            if round_number:
                n = min(n,remaining[pid])
                remaining[pid] -= n
            if not n:
                continue
            options = grouped[pid]
            if task=="result_analysis":
                options = [c for c in options if c["section"] in {"tables","results","ablation"}]
            options = sorted(options,key=lambda c:(c["section"]!="tables" if task=="result_analysis" else False,
                              digest([self.config["seed"],pid,task,c["chunk_id"]])))
            if not options:
                skipped.append({**request,"reason":"No eligible evidence","round":round_number})
                continue
            batch = self.config.get("max_candidates_per_packet",3)
            negative_slot=(task=="literature_evidence" and pid in negative_papers and not round_number and len(options)>=2)
            sizes=([1] if negative_slot else [])
            rest=n-len(sizes)
            sizes.extend(min(batch,rest-start) for start in range(0,rest,batch))
            for index,request_size in enumerate(sizes):
                start=sum(sizes[:index])
                selected,total = [],0
                rotated = options[index%len(options):]+options[:index%len(options)]
                for chunk in rotated:
                    length = counter.text(chunk["text"])
                    if total+length<=self.config["packet_tokens"]:
                        selected.append(chunk)
                        total += length
                    if len(selected)>=self.config.get("evidence_per_packet",3):
                        break
                if not selected:
                    skipped.append({**request,"reason":"Evidence exceeds budget","round":round_number})
                    continue
                ids = [c["chunk_id"] for c in selected]
                packet = {"paper_id":pid,"task_type":task,"requested":request_size,"round":round_number,
                    "slot_start":start,"evidence_ids":ids,"task_guidance":TASK_PROMPTS[task],
                    "evidence":[{"evidence_id":c["chunk_id"],"label":f"E{i+1}","text":c["text"]} for i,c in enumerate(selected)],
                    "tables":[t for t in tables.values() if t["chunk_id"] in ids],
                    "accepted_questions":[s["instruction"] for s in previous if round_number and s.get("generation_round",0)<round_number and s["paper_id"]==pid and s["task_type"]==task]}
                packet["candidate_policy"]="grounded"
                if task=="literature_evidence" and pid in negative_papers and index==0 and not round_number and len(selected)>=2:
                    withheld=packet["evidence"].pop()
                    packet["evidence_ids"].remove(withheld["evidence_id"])
                    packet["tables"]=[t for t in packet["tables"] if t["chunk_id"] in packet["evidence_ids"]]
                    packet["withheld_reference"]={"text":withheld["text"],
                        "purpose":"只用于构造需要此片段才能回答的问题，不得复制到答案或可见证据。"}
                    packet["candidate_policy"]="insufficient_evidence"
                    packet["task_guidance"]+=" 此包生成证据不足任务，答案只说明可见证据不足，claims全部为insufficient_evidence。"
                    packet["requested"]=1
                packet["packet_id"] = digest(packet)
                packets.append(packet)
        return packets,skipped

    def generate(self, shortages=None, round_number=0):
        papers,pages,chunks,tables = self.evidence()
        packets,skipped = self.build_packets(shortages,round_number)
        existing = read_jsonl(self.root/"candidates.jsonl") if (self.root/"candidates.jsonl").exists() else []
        stored = read_jsonl(self.root/"task_packets.jsonl") if (self.root/"task_packets.jsonl").exists() else []
        packet_map,candidates = {p["packet_id"]:p for p in stored},{s["sample_id"]:s for s in existing}
        invalid = read_jsonl(self.root/"generation_invalid.jsonl") if (self.root/"generation_invalid.jsonl").exists() else []
        for packet in packets:
            pid = packet["packet_id"]
            cache = self.root/"generation"/(pid+".json")
            packet_map[pid] = packet
            if cache.exists():
                parsed = read_json(cache)
            else:
                raw = call_operator(self.root,"generate",packet,self.service("generator"),GENERATOR_SYSTEM,GENERATION_SCHEMA)
                try:
                    good,bad,omitted = parse_candidates(raw,packet,papers[packet["paper_id"]],chunks,pages)
                    parsed = {"candidates":good,"invalid":bad,"skipped":omitted}
                except Exception as exc:
                    parsed = {"candidates":[],"invalid":[{"packet_id":pid,"status":"REVIEW","raw":raw,"reason":str(exc)}],"skipped":[]}
                write_json(cache,parsed)
            for s in parsed["candidates"]:
                if s["sample_id"] in candidates:
                    require(candidates[s["sample_id"]]==s,"Candidate ID collision")
                candidates[s["sample_id"]] = s
            invalid.extend(parsed["invalid"])
            write_jsonl(self.root/"candidates.jsonl",list(candidates.values()))
            write_jsonl(self.root/"task_packets.jsonl",list(packet_map.values()))
        write_jsonl(self.root/"candidates.jsonl",list(candidates.values()))
        write_jsonl(self.root/"task_packets.jsonl",list(packet_map.values()))
        write_jsonl(self.root/"generation_invalid.jsonl",list({digest(r):r for r in invalid}.values()))
        write_jsonl(self.root/"skipped_slots.jsonl",skipped)
        return {"candidates":len(candidates),"packets_this_round":len(packets),"round":round_number}

    def verify(self):
        papers,pages,chunks,tables = self.evidence()
        packets = {p["packet_id"]:p for p in read_jsonl(self.root/"task_packets.jsonl")}
        candidates = read_jsonl(self.root/"candidates.jsonl")
        if (self.root/"human_revisions.jsonl").exists():
            latest = {s["sample_id"]:s for s in read_jsonl(self.root/"human_revisions.jsonl")}
            candidates = [latest.get(s["sample_id"],s) for s in candidates]
        verified,revisions,ready = [],[],[]
        for sample in candidates:
            raw = {k:sample[k] for k in CANDIDATE["properties"]}
            rebuilt = candidate_from_model(raw,packets[sample["packet_id"]],papers[sample["paper_id"]],chunks,pages)
            require(rebuilt["sample_id"]==sample["sample_id"], "Candidate identity changed")
            rebuilt.update(sample_id=sample["sample_id"],revision=sample["revision"])
            errors,calculations = numeric_check(rebuilt,tables)
            rebuilt.update(hard_errors=errors,numeric_audit=calculations)
            if errors:
                verified.append({**rebuilt,"auto_status":"REVIEW","review_reason":"; ".join(errors)})
            else:
                ready.append(rebuilt)
        groups = defaultdict(list)
        for s in ready:
            groups[s["paper_id"]].append(s)
        for group in groups.values():
            for index in range(0,len(group),self.config["review_batch_size"]):
                batch = group[index:index+self.config["review_batch_size"]]
                payload = {"samples":[{k:s[k] for k in ("sample_id","task_type","instruction","input","output","claims")} for s in batch]}
                raw = call_operator(self.root,"review",payload,self.service("reviewer"),REVIEW_SYSTEM,REVIEW_SCHEMA)
                for s in merge_reviews(raw,batch):
                    if s["auto_status"]=="REPAIRABLE" and s["revision"]<1:
                        s = self.repair(s,packets[s["packet_id"]],papers,pages,chunks,tables)
                        revisions.append(s)
                    verified.append(s)
        write_jsonl(self.root/"verified_candidates.jsonl",verified)
        write_jsonl(self.root/"revisions.jsonl",revisions)
        (self.root/"human_revision_pending.json").unlink(missing_ok=True)
        return {"candidates":len(verified),"statuses":dict(Counter(s["auto_status"] for s in verified))}

    def repair(self,sample,packet,papers,pages,chunks,tables):
        raw_fields = {k:sample[k] for k in CANDIDATE["properties"]}
        raw = call_operator(self.root,"repair",{"packet":packet,"candidate":raw_fields,"errors":sample.get("review_reason","")},
            self.service("repair") if self.config.get("repair") else self.service("generator"),REPAIR_SYSTEM,GENERATION_SCHEMA)
        try:
            good,bad,_ = parse_candidates(raw,{**packet,"requested":1},papers[sample["paper_id"]],chunks,pages)
            require(len(good)==1 and not bad,"Repair must return one valid candidate")
            fixed = good[0]
            require(all(fixed[k]==sample[k] for k in ("local_id","task_type","instruction","evidence_ids")),"Repair changed assigned task")
            fixed.update(sample_id=sample["sample_id"],revision=sample["revision"]+1,parent_hash=sample_hash(sample))
            errors,calc = numeric_check(fixed,tables)
            fixed.update(hard_errors=errors,numeric_audit=calc)
            if errors:
                return {**fixed,"auto_status":"REVIEW","review_reason":"; ".join(errors)}
            payload = {"samples":[{k:fixed[k] for k in ("sample_id","task_type","instruction","input","output","claims")}]}
            review = call_operator(self.root,"review",payload,self.service("reviewer"),REVIEW_SYSTEM,REVIEW_SCHEMA)
            result = merge_reviews(review,[fixed])[0]
            if result["auto_status"]=="REPAIRABLE":
                result["auto_status"] = "REJECT"
            return result
        except (ValueError,KeyError,TypeError) as exc:
            return {**sample,"auto_status":"REJECT","review_reason":f"Invalid repair: {exc}"}

    def final_review(self):
        from .final_review import FINAL_REVIEW_SYSTEM, final_decisions
        require(self.config.get("review_mode")=="llm","final-review requires review_mode=llm")
        samples=[s for s in read_jsonl(self.root/"verified_candidates.jsonl")
                 if not s.get("hard_errors") and s["auto_status"] in {"AUTO_PASS","REVIEW"}]
        rows=[]
        for i in range(0,len(samples),self.config["review_batch_size"]):
            batch=samples[i:i+self.config["review_batch_size"]]
            payload={"samples":[{k:s[k] for k in ("sample_id","task_type","instruction","input","output","claims")} for s in batch]}
            role="final_reviewer" if self.config.get("final_reviewer") else "reviewer"
            serving=self.service(role)
            raw=call_operator(self.root,"final_review",payload,serving,FINAL_REVIEW_SYSTEM,REVIEW_SCHEMA)
            rows.extend(final_decisions(raw,batch,getattr(serving,"model_name","offline_fixture")))
        write_jsonl(self.root/"llm_final_reviews.jsonl",rows)
        return {"reviewed":len(rows),"decisions":dict(Counter(r["decision"] for r in rows)),
                "review_source":"llm","human_reviewed":False}

    def select(self):
        decisions = read_jsonl(self.root/"human_decisions.jsonl") if (self.root/"human_decisions.jsonl").exists() else []
        selected,tasks,shortfalls = select(read_jsonl(self.root/"verified_candidates.jsonl"),self.freeze(),self.config,
                                         self.token_counter(),self.root,decisions)
        return {"selected":len(selected),"human_tasks":len(tasks),
                "human_pending":sum(t["human_status"]=="PENDING" for t in tasks),
                "missing_samples":sum(s["missing"] for s in shortfalls)}

    def human_import(self,path):
        tasks = read_jsonl(self.root/"human_tasks.jsonl")
        if (self.root/"human_tasks.archive.jsonl").exists():
            archived=read_jsonl(self.root/"human_tasks.archive.jsonl")
            tasks=list({(t["sample_id"],t["sample_hash"]):t for t in archived+tasks}.values())
            # Keep the current revision per sample; old rejections remain revisable until superseded.
            tasks=list({t["sample_id"]:t for t in tasks}.values())
        old = read_jsonl(self.root/"human_decisions.jsonl") if (self.root/"human_decisions.jsonl").exists() else []
        rows = read_jsonl(path)
        decisions = import_decisions(rows,tasks,old)
        corrections = []
        by_id = {t["sample_id"]:t for t in tasks}
        for row in rows:
            if row["decision"]=="REVISE":
                prev = by_id[row["sample_id"]]
                corrections.append({**prev,**row["corrected"],"revision":prev["revision"]+1,"parent_hash":sample_hash(prev)})
        if corrections:
            prior = read_jsonl(self.root/"human_revisions.jsonl") if (self.root/"human_revisions.jsonl").exists() else []
            write_jsonl(self.root/"human_revisions.jsonl",list({s["sample_id"]:s for s in prior+corrections}.values()))
            write_json(self.root/"human_revision_pending.json",{"sample_ids":[s["sample_id"] for s in corrections]})
        write_jsonl(self.root/"human_decisions.jsonl",decisions)
        return {"imported":len(rows),"revisions_require_verify":len(corrections)}

    def replenish(self):
        path = self.root/"replenishment.json"
        state = read_json(path) if path.exists() else {"round":0}
        require(state["round"]<self.config["max_replenishment_rounds"],"Replenishment limit reached")
        shortages = read_jsonl(self.root/"quota_shortfalls.jsonl")
        require(shortages,"No shortfalls")
        active = state.get("active") or {"round":state["round"]+1,"shortages":shortages}
        state["active"] = active
        write_json(path,state)
        result = self.generate(active["shortages"],active["round"])
        write_json(path,{"round":active["round"]})
        return result

    def release(self,allow_shortfall=False):
        require(not (self.root/"human_revision_pending.json").exists(),"Reverify human revisions first")
        self.select()
        samples = read_jsonl(self.root/"selection.jsonl")
        papers,pages,chunks,tables = self.evidence()
        packets={p["packet_id"]:p for p in read_jsonl(self.root/"task_packets.jsonl")}
        for s in samples:
            raw={k:s[k] for k in CANDIDATE["properties"]}
            rebuilt=candidate_from_model(raw,packets[s["packet_id"]],papers[s["paper_id"]],chunks,pages)
            require(rebuilt["input"]==s["input"] and rebuilt["sample_id"]==s["sample_id"],"Release input/identity differs from evidence")
            for eid in s["evidence_ids"]:
                validate_chunk(chunks[eid],pages)
            require(not numeric_check(s,tables)[0],"Numeric verification failed at release")
        check = read_json(self.root/"loader_check.json") if (self.root/"loader_check.json").exists() else None
        path = publish(self.root,samples,read_jsonl(self.root/"human_tasks.jsonl"),read_jsonl(self.root/"quota_shortfalls.jsonl"),
                       list(papers.values()),self.config,self.token_counter(),allow_shortfall,check)
        return {"release":str(path),"samples":len(samples),"demo":self.config["mode"]=="demo"}
