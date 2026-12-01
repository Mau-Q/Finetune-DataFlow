"""Stratified human queues and atomic, independently verifiable Alpaca releases."""
from __future__ import annotations

import math
import random
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from .common import DIMENSIONS, TASKS, digest, file_hash, read_json, read_jsonl, require, write_json, write_jsonl
from .quality import deduplicate
from .source_export import source_record
from .training import local_embeddings, sample_hash, training_record, validate_factory


def select(samples, papers, config, counter, root, decisions=()):
    if config.get("review_mode", "human") == "llm":
        from .final_review import select_llm
        return select_llm(samples, papers, config, counter, root)
    decision_map = {(d["sample_id"], d["sample_hash"]): d for d in decisions}
    token_audit, eligible, tasks, excluded = [], [], [], []
    for raw in samples:
        sample = dict(raw)
        sample["sample_hash"] = sample_hash(sample)
        sample["train_token_count"] = counter.sample(sample)
        sample["tokenizer_fingerprint"] = counter.fingerprint
        decision = decision_map.get((sample["sample_id"], sample["sample_hash"]))
        sample["human_status"] = decision["decision"] if decision else "NOT_SAMPLED"
        if decision and decision["decision"] == "REJECT":
            excluded.append({**sample, "status": "HUMAN_REJECT"})
            continue
        if sample["auto_status"] == "REVIEW":
            tasks.append(sample)
        if sample.get("hard_errors") or sample["auto_status"] not in {"AUTO_PASS", "REVIEW"}:
            excluded.append(sample)
            continue
        if sample["auto_status"] == "REVIEW" and not (decision and decision["decision"] == "PASS"):
            continue
        if sample["train_token_count"] > config["cutoff_len"]:
            token_audit.append({**sample, "status": "OVERFLOW"})
            continue
        eligible.append(sample)
    vectors = local_embeddings(eligible, config) if eligible and config["mode"] == "live" else None
    kept, duplicates = deduplicate(eligible, vectors, config.get("semantic_threshold"))
    grouped = defaultdict(list)
    for sample in kept:
        grouped[sample["paper_id"], sample["task_type"]].append(sample)
    chosen, shortfalls = [], []
    training_papers = sorted([p for p in papers if p["split"] == "train"], key=lambda x: x["paper_id"])
    for paper in training_papers:
        for task in TASKS:
            target = config["tasks"][task]["target"]
            # Favor section/claim diversity before stable tie-breaking.
            options = sorted(grouped[paper["paper_id"], task],
                             key=lambda s: (-len({c["kind"] for c in s["claims"]}), s["sample_id"]))
            if task=="literature_evidence":
                options.sort(key=lambda s:not any(c["kind"]=="insufficient_evidence" for c in s["claims"]))
            chosen.extend(options[:target])
            if len(options) < target:
                shortfalls.append({"paper_id": paper["paper_id"], "task_type": task, "target": target,
                                   "actual": len(options), "missing": target-len(options)})
    pilot_ids = {p["paper_id"] for p in training_papers[:config["pilot_papers"]]}
    strata = defaultdict(list)
    for sample in chosen:
        stage = "pilot" if sample["paper_id"] in pilot_ids else "formal"
        strata[stage, sample["research_area"], sample["task_type"]].append(sample)
    required = {s["sample_id"]: s for s in tasks}
    for (stage, area, task), group in sorted(strata.items()):
        count = math.ceil(len(group) * config[f"{stage}_review_rate"])
        ordered = sorted(group, key=lambda s: digest([config["seed"], s["sample_id"]]))
        for sample in ordered[:count]:
            required[sample["sample_id"]] = sample
        for sample in group:
            if sample["task_type"] == "result_analysis" and sample["numeric_checks"]:
                required[sample["sample_id"]] = sample
    human_tasks = []
    for sample in required.values():
        decision = decision_map.get((sample["sample_id"], sample["sample_hash"]))
        human_tasks.append({**sample, "human_status": decision["decision"] if decision else "PENDING",
                            "review_instructions": "Inspect original PDF and evidence; PASS needs every dimension PASS, otherwise REJECT or REVISE."})
    required_ids = set(required)
    for sample in chosen:
        if sample["sample_id"] in required_ids:
            d = decision_map.get((sample["sample_id"], sample["sample_hash"]))
            sample["human_status"] = d["decision"] if d else "PENDING"
    write_jsonl(root / "selection.jsonl", chosen)
    write_jsonl(root / "human_tasks.jsonl", human_tasks)
    archive=read_jsonl(root/"human_tasks.archive.jsonl") if (root/"human_tasks.archive.jsonl").exists() else []
    write_jsonl(root/"human_tasks.archive.jsonl",list({(t["sample_id"],t["sample_hash"]):t for t in archive+human_tasks}.values()))
    write_jsonl(root / "quota_shortfalls.jsonl", shortfalls)
    write_jsonl(root / "dedup.jsonl", duplicates)
    write_jsonl(root / "token_checks.jsonl", token_audit)
    write_jsonl(root / "selection_excluded.jsonl", excluded)
    return chosen, human_tasks, shortfalls


def import_decisions(rows, tasks, existing):
    expected = {t["sample_id"]: t for t in tasks}
    seen, result = set(), list(existing)
    for row in rows:
        require(row.get("sample_id") in expected and row["sample_id"] not in seen, "Unknown or duplicate human ID")
        seen.add(row["sample_id"])
        task = expected[row["sample_id"]]
        require(row.get("sample_hash") == task["sample_hash"], "Stale human review: record content changed")
        require(row.get("decision") in {"PASS", "REJECT", "REVISE"}, "Human decision must be PASS/REJECT/REVISE")
        require(isinstance(row.get("reason"), str) and row["reason"].strip(), "Human decision needs a reason")
        if row["decision"] in {"PASS", "REJECT"}:
            dims=row.get("dimensions", {})
            require(set(dims)==set(DIMENSIONS) and all(v in {"PASS","FAIL","UNCERTAIN"} for v in dims.values()),
                    "Human reviews need every dimension")
        if row["decision"] == "PASS":
            require(not task.get("hard_errors"), "Fix hard-check errors before human acceptance")
            require(row.get("dimensions") == {d: "PASS" for d in DIMENSIONS}, "Human PASS needs every dimension PASS")
        if row["decision"] == "REVISE":
            require(isinstance(row.get("corrected"), dict), "REVISE requires corrected output/claims/numeric_checks")
            require(set(row["corrected"]) == {"output", "claims", "numeric_checks"}, "Only answer fields may be revised")
        result = [r for r in result if (r["sample_id"], r["sample_hash"]) != (row["sample_id"], row["sample_hash"])]
        result.append(row)
    return result


def publish(root, samples, human_tasks, shortfalls, papers, config, counter, allow_shortfall=False, loader_check=None):
    require(samples, "No publishable samples")
    require(all(t["human_status"] in {"PASS", "REJECT", "REVISE"} for t in human_tasks),
            "Designated human reviews remain pending")
    require(not any(t["human_status"] == "REVISE" for t in human_tasks), "Revised answers require re-verification and new human review")
    require(allow_shortfall or not shortfalls, "Quota shortfall; replenish or explicitly use --allow-shortfall")
    llm_mode = config.get("review_mode", "human") == "llm"
    if llm_mode:
        from .common import DIMENSIONS
        final_rows=read_jsonl(root/"llm_final_reviews.jsonl")
        final_map={(r["sample_id"],r["sample_hash"]):r for r in final_rows}
        for sample in samples:
            decision=final_map.get((sample["sample_id"],sample_hash(sample)))
            require(sample.get("human_status")=="NOT_PERFORMED" and sample.get("review_source")=="llm",
                    "Model final review must never be labelled as human approval")
            require(decision and decision["review_source"]=="llm" and decision["human_reviewed"] is False
                    and decision["decision"]=="PASS"
                    and all(decision["dimensions"].get(d)=="PASS" for d in DIMENSIONS),
                    "Missing, stale or non-passing model final review")
            require(not sample.get("hard_errors") and sample["auto_status"] in {"AUTO_PASS","REVIEW"},
                    "Final model cannot override hard or preliminary rejection")
    else:
        require(all(s["human_status"] in {"PASS", "NOT_SAMPLED"} for s in samples), "Selected sample is pending/rejected")
    require(all(s["train_token_count"] <= config["cutoff_len"] for s in samples), "Token budget exceeded")
    identities = {}
    for p in papers:
        for key in (("group", p["paper_group_id"]), ("document", p["document_id"])):
            require(key not in identities or identities[key] == p["split"], "Release split leakage")
            identities[key] = p["split"]
        require(file_hash(p["source_path"]) == p["document_id"], "Source changed since freeze")
    require(all(s["split"] == "train" for s in samples), "Heldout sample cannot be published")
    if not llm_mode and (root / "human_decisions.jsonl").exists():
        all_decisions=read_jsonl(root / "human_decisions.jsonl")
        latest={r["sample_id"]:r for r in all_decisions}
        scored=[r for r in latest.values() if r["decision"] in {"PASS","REJECT"}]
        if scored:
            correct=sum(r["dimensions"]["grounded"]=="PASS" for r in scored)/len(scored)
            unsupported=sum(r["dimensions"]["grounded"]=="FAIL" for r in scored)/len(scored)
            require(correct>=0.85 and unsupported<=0.10, "Human batch grounding thresholds failed; expand review and repair the batch")
    ordered = sorted(samples, key=lambda s: (TASKS[s["task_type"]][0], s["paper_id"], s["task_type"], s["sample_id"]))
    require(len({s["sample_id"] for s in ordered}) == len(ordered), "Duplicate release sample_id")
    check = loader_check or validate_factory(ordered, config)
    if config["mode"] == "live":
        require(check.get("actual_training_loader_verified") is True
                and check.get("records_hash") == digest([training_record(s) for s in ordered])
                and check.get("tokenizer_fingerprint") == counter.fingerprint
                and check.get("cutoff_len") == config["cutoff_len"], "Stale or invalid actual loader check")
    release_id = digest([config, [sample_hash(s) for s in ordered], check])[:20]
    parent = root / ("demo-release" if config["mode"] == "demo" else "release")
    target = parent / release_id
    if target.exists():
        verify_release(target)
        return target
    staging = parent / (release_id + ".staging")
    require(not staging.exists(), f"Incomplete staging directory exists: {staging}; inspect it before retry")
    staging.mkdir(parents=True)
    try:
        datasets = {}
        paper_map = {p["paper_id"]: p for p in papers}
        chunk_map = {c["chunk_id"]: c for c in read_jsonl(root/"chunks.jsonl")}
        write_jsonl(root / "source_links.jsonl",
                    [source_record(s, paper_map[s["paper_id"]], chunk_map) for s in ordered])
        for domain in ("literature", "experiment"):
            selected = [s for s in ordered if TASKS[s["task_type"]][0] == domain]
            name = f"ai_{domain}_train.json"
            records, meta = [], []
            for index, sample in enumerate(selected):
                record = training_record(sample)
                records.append(record)
                if check.get("actual_training_loader_verified"):
                    require(sample["sample_id"] in check["counts"],"Loader check omitted a sample")
                    sample={**sample,"train_token_count":check["counts"][sample["sample_id"]],
                            "length_method":"llamafactory_supervised_preprocessor"}
                meta.append({k: v for k,v in sample.items() if k not in record} | {
                    "release_id": release_id, "training_file": name, "record_index": index,
                    "record_sha256": digest(record)})
            write_json(staging / name, records)
            write_jsonl(staging / f"ai_{domain}_meta.jsonl", meta)
            datasets[f"ai_{domain}_train"] = {
                "file_name": name, "formatting": "alpaca",
                "columns": {"prompt": "instruction", "query": "input", "response": "output"}}
        used_papers={s["paper_id"] for s in ordered}
        used_ids={eid for s in ordered for eid in s["evidence_ids"]}
        write_jsonl(staging/"source_manifest.jsonl",[p for p in papers if p["paper_id"] in used_papers])
        write_jsonl(staging/"evidence_used.jsonl",[c for c in read_jsonl(root/"chunks.jsonl") if c["chunk_id"] in used_ids])
        write_json(staging / "dataset_info.fragment.json", datasets)
        write_json(staging / "loader_check.json", check)
        write_jsonl(staging / "human_review.jsonl", read_jsonl(root / "human_decisions.jsonl") if not llm_mode and (root / "human_decisions.jsonl").exists() else [])
        if llm_mode:
            write_jsonl(staging/"llm_final_reviews.jsonl",read_jsonl(root/"llm_final_reviews.jsonl"))
        write_jsonl(staging / "quota_shortfalls.jsonl", shortfalls)
        write_jsonl(staging / "audit.jsonl", read_jsonl(root / "verified_candidates.jsonl"))
        write_json(staging / "metrics.json", {
            "demo": config["mode"] == "demo", "released": len(ordered),
            "review_mode":config.get("review_mode","human"),
            "human_reviewed_samples":0 if llm_mode else sum(s.get("human_status")=="PASS" for s in ordered),
            "llm_final_passed_samples":len(ordered) if llm_mode else 0,
            "task_counts": dict(Counter(s["task_type"] for s in ordered)),
            "area_counts": dict(Counter(s["research_area"] for s in ordered)),
            "difficulty_counts": dict(Counter(s.get("difficulty","unrated") for s in ordered)),
            "shortfall_count": sum(s["missing"] for s in shortfalls),
            "insufficient_evidence_samples": sum(any(c["kind"]=="insufficient_evidence" for c in s["claims"]) for s in ordered),
            "human_review_required": len(human_tasks), "human_review_completed": len(human_tasks),
            "quality_claim": "No population accuracy or training improvement inferred from export."})
        manifest = {"release_id": release_id, "demo": config["mode"] == "demo", "review_mode":config.get("review_mode","human"),
                    "config_hash": digest(config), "tokenizer_fingerprint": counter.fingerprint,
                    "files": {p.name: file_hash(p) for p in sorted(staging.iterdir()) if p.is_file()}}
        write_json(staging / "release_manifest.json", manifest)
        verify_release(staging)
        staging.rename(target)
    except Exception:
        # Retain staging for inspection; never recursively delete a user directory.
        raise
    return target


def verify_release(path):
    path = Path(path)
    manifest = read_json(path / "release_manifest.json")
    for name, expected in manifest["files"].items():
        require(Path(name).name == name and file_hash(path / name) == expected, "Release file hash mismatch")
    sources={p["paper_id"]:p for p in read_jsonl(path/"source_manifest.jsonl")}
    evidence={c["chunk_id"]:c for c in read_jsonl(path/"evidence_used.jsonl")}
    seen = set()
    for domain in ("literature", "experiment"):
        records = read_json(path / f"ai_{domain}_train.json")
        meta = read_jsonl(path / f"ai_{domain}_meta.jsonl")
        require(len(records) == len(meta), "Training/metadata count mismatch")
        for index, (record, row) in enumerate(zip(records, meta)):
            require(set(record) == {"instruction", "input", "output"}
                    and all(isinstance(v, str) and v.strip() for v in record.values()), "Invalid Alpaca record")
            require(row["record_index"] == index and row["record_sha256"] == digest(record), "Metadata mapping mismatch")
            require(row["paper_id"] in sources and sources[row["paper_id"]]["document_id"]==row["document_id"],
                    "Release source manifest mismatch")
            require(all(eid in evidence and evidence[eid]["paper_id"]==row["paper_id"] for eid in row["evidence_ids"]),
                    "Release evidence mapping mismatch")
            require(row["sample_id"] not in seen, "Duplicate sample_id")
            seen.add(row["sample_id"])
    return {"status": "PASS", "samples": len(seen), "demo": manifest["demo"]}
