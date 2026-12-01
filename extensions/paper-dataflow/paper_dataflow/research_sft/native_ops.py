"""Fine-grained native DataFlow operators; no stage-hiding Pandas callbacks."""
from __future__ import annotations

import copy
from collections import defaultdict
from pathlib import Path

import pandas as pd

from dataflow.core import OperatorABC
from dataflow.utils.registry import OPERATOR_REGISTRY

from .catalog import catalog
from .common import canonical, digest, file_hash, load_config, read_json, read_jsonl, require, write_json, write_jsonl
from .cpu_parser import CPUPaperParser, cpu_chunks
from .evidence import extract_tables, validate_chunk
from .final_review import final_decisions
from .native_runtime import job_root
from .protocol import CANDIDATE, GENERATION_SCHEMA, REPAIR_SYSTEM
from .quality import merge_reviews, numeric_check, parse_candidates
from .runner import ResearchPipeline, balanced_papers

CPUPaperParser.WEBUI_CATEGORY = ("knowledge_cleaning", "generate")


def records(storage):
    frame = storage.read("dataframe")
    require(not frame.empty, "上游没有可处理的数据；请检查上一节点的隔离/失败记录。")
    return frame, frame.to_dict("records")


def context(rows):
    roots = {r["native_run_dir"] for r in rows}
    require(len(roots) == 1, "不能混合不同运行的中间产物")
    root = Path(next(iter(roots))).resolve(strict=True)
    return root, root / "runtime-config.json"


def pipeline_for(rows):
    root, cfg = context(rows)
    return ResearchPipeline(cfg, root)


def start_run(storage, config_path, work_dir, training_tokenizer_path="", training_python=""):
    cfg = load_config(config_path)
    cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    cfg["review_mode"] = "llm"
    if training_tokenizer_path:
        cfg["tokenizer_path"] = training_tokenizer_path
    if training_python:
        cfg["training_python"] = training_python
    root = job_root(work_dir, storage.cache_path)
    root.mkdir(parents=True, exist_ok=True)
    target = root / "runtime-config.json"
    if target.exists():
        require(read_json(target) == cfg, "本任务配置已变化，请使用新的平台任务")
    else:
        write_json(target, cfg)
    p = ResearchPipeline(target, root)
    p.freeze()
    return p


class ResearchOperator(OperatorABC):
    WEBUI_CATEGORY = ("core_text", "refine")
    DESCRIPTION = ""

    @staticmethod
    def get_desc(lang="zh"):
        return "科研论文数据处理独立算子"

    def output(self, storage, rows):
        require(rows, "当前节点没有合格输出，详见运行目录中的隔离记录")
        storage.write(pd.DataFrame(rows))


@OPERATOR_REGISTRY.register()
class ResearchPaperCatalog(ResearchOperator):
    def __init__(self, config_path: str, work_dir: str, limit_papers: int = 20,
                 training_tokenizer_path: str = "", training_python: str = ""):
        super().__init__()
        self.config_path, self.work_dir = config_path, work_dir
        self.limit, self.tokenizer, self.training_python = limit_papers, training_tokenizer_path, training_python

    @staticmethod
    def get_desc(lang="zh"):
        return "核验真实PDF清单和版本组，隔离验证/测试/替补；limit_papers=0处理全部训练论文。"

    def run(self, storage, input_key: str = "source_path", output_key: str = "native_run_dir"):
        frame, rows = records(storage)
        p = start_run(storage, self.config_path, self.work_dir, self.tokenizer, self.training_python)
        try:
            expected = read_jsonl(p.config["catalog_path"])
            require({(r["paper_id"], r["document_id"]) for r in rows}
                    == {(r["paper_id"], r["document_id"]) for r in expected}, "输入清单与已核对文献库不一致")
            selected = balanced_papers([r for r in p.freeze() if r["split"] == "train"], p.config["seed"])
            if self.limit:
                selected = selected[:self.limit]
            write_jsonl(p.root / "active_papers.jsonl", selected)
            self.output(storage, [{**r, output_key: str(p.root)} for r in selected])
            return [output_key]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchPreparedEvidenceLoader(ResearchOperator):
    def __init__(self, config_path: str, work_dir: str, training_tokenizer_path: str = "", training_python: str = ""):
        super().__init__()
        self.config_path, self.work_dir = config_path, work_dir
        self.tokenizer, self.training_python = training_tokenizer_path, training_python

    @staticmethod
    def get_desc(lang="zh"):
        return "从已校验的证据准备目录接入，创建当前任务的独立冻结运行，不复用旧模型批准。"

    def run(self, storage, input_key: str = "source_run", output_key: str = "evidence_record"):
        _, rows = records(storage)
        require(len(rows) == 1, "一次只能接入一个证据准备目录")
        p = start_run(storage, self.config_path, self.work_dir, self.tokenizer, self.training_python)
        try:
            if not (p.root / "evidence_manifest.json").exists():
                p.attach_evidence(rows[0][input_key])
            _, _, chunks, _ = p.evidence()
            self.output(storage, [{output_key: c, "native_run_dir": str(p.root)} for c in chunks.values()])
            return [output_key, "native_run_dir"]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchEvidenceChunker(ResearchOperator):
    WEBUI_CATEGORY = ("knowledge_cleaning", "generate")

    @staticmethod
    def get_desc(lang="zh"):
        return "按章节及相邻原文块切分；保留逐段页码/坐标/字符区间，表格原子保存。"

    def run(self, storage, input_key: str = "source_page", output_key: str = "chunk_record"):
        _, rows = records(storage)
        root, cfg_path = context(rows)
        cfg = load_config(cfg_path)
        groups, papers = defaultdict(list), {}
        for row in rows:
            groups[row["paper_id"]].append(row[input_key])
            papers[row["paper_id"]] = row
        pages = [page for group in groups.values() for page in group]
        write_jsonl(root / "pages.jsonl", pages)
        chunks = []
        for pid, group in groups.items():
            chunks.extend(cpu_chunks(papers[pid], sorted(group, key=lambda p: p["page_number"]), cfg))
        self.output(storage, [{output_key: c, "native_run_dir": str(root)} for c in chunks])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchEvidenceIndexer(ResearchOperator):
    WEBUI_CATEGORY = ("knowledge_cleaning", "generate")

    @staticmethod
    def get_desc(lang="zh"):
        return "校验原文来源，建立章节、表格及单元格索引，保存证据完整性清单。"

    def run(self, storage, input_key: str = "chunk_record", output_key: str = "evidence_record"):
        _, rows = records(storage)
        root, cfg_path = context(rows)
        cfg = load_config(cfg_path)
        chunks = [r[input_key] for r in rows]
        pages = read_jsonl(root / "pages.jsonl")
        page_map = {(p["document_id"], p["page_number"]): p for p in pages}
        for chunk in chunks:
            validate_chunk(chunk, page_map)
        tables = [t for chunk in chunks for t in extract_tables(chunk)]
        write_jsonl(root / "chunks.jsonl", chunks)
        write_jsonl(root / "tables.jsonl", tables)
        write_jsonl(root / "parse_failures.jsonl", [])
        write_jsonl(root / "paper_index.jsonl", [
            {"paper_id": pid, "chunk_ids": [c["chunk_id"] for c in chunks if c["paper_id"] == pid]}
            for pid in sorted({c["paper_id"] for c in chunks})])
        write_json(root / "evidence_manifest.json", {
            "files": {name: file_hash(root / name) for name in ("pages.jsonl", "chunks.jsonl", "tables.jsonl")},
            "catalog_sha256": file_hash(cfg["catalog_path"])})
        write_json(root / "preparation_summary.json", {"prepared_papers": len({c["paper_id"] for c in chunks}),
            "pages": len(pages), "chunks": len(chunks), "tables": len(tables), "review_mode": "llm"})
        self.output(storage, [{output_key: c, "native_run_dir": str(root)} for c in chunks])
        write_jsonl(root / "prepared_chunks.jsonl", [{output_key: c, "native_run_dir": str(root)} for c in chunks])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchTaskPacketBuilder(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "按四类任务和证据预算组卷，生成量7/7/4/3；最终配额5/5/3/2，含受控证据不足任务。"

    def run(self, storage, input_key: str = "evidence_record", output_key: str = "generation_input"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            packets, skipped = p.build_packets()
            write_jsonl(p.root / "task_packets.jsonl", packets)
            write_jsonl(p.root / "skipped_slots.jsonl", skipped)
            self.output(storage, [{"task_packet": packet, output_key: canonical(packet),
                                   "native_run_dir": str(p.root)} for packet in packets])
            return ["task_packet", output_key]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchCandidateParser(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "逐项严格解析生成JSON，验证任务/引用，系统构造最终训练input；坏样本独立隔离。"

    def run(self, storage, input_key: str = "generation_raw", output_key: str = "sample_record"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            papers, pages, chunks, _ = p.evidence()
            good, bad = [], []
            for row in rows:
                packet = row["task_packet"]
                try:
                    accepted, invalid, _ = parse_candidates(row[input_key], packet, papers[packet["paper_id"]], chunks, pages)
                    good.extend(accepted)
                    bad.extend(invalid)
                except Exception as exc:
                    bad.append({"packet_id": packet["packet_id"], "reason": str(exc), "raw": row[input_key]})
            write_jsonl(p.root / "candidates.jsonl", good)
            write_jsonl(p.root / "generation_invalid.jsonl", bad)
            self.output(storage, [{output_key: s, "native_run_dir": str(p.root)} for s in good])
            return [output_key]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchEvidenceNumericCheck(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "复核论文/页码/字符区间，按表格行列和单位重算数值；模型不能覆盖硬检查失败。"

    def run(self, storage, input_key: str = "sample_record", output_key: str = "checked_sample"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            _, _, _, tables = p.evidence()
            samples = []
            for row in rows:
                sample = dict(row[input_key])
                errors, calculations = numeric_check(sample, tables)
                sample.update(hard_errors=errors, numeric_audit=calculations,
                              auto_status="REVIEW" if errors else "HARD_PASS")
                samples.append(sample)
            write_jsonl(p.root / "hard_checked.jsonl", samples)
            self.output(storage, [{**row, output_key: sample, "native_run_dir": str(p.root)}
                                  for row, sample in zip(rows, samples)])
            return [output_key]
        finally:
            p.close()


def review_payload(sample):
    return {k: sample[k] for k in ("sample_id", "task_type", "instruction", "input", "output", "claims")}


def batch_reviews(rows, field, stage, storage, output_key, batch_size):
    root, _ = context(rows)
    accepted = []
    for row in rows:
        sample = row[field]
        if sample.get("hard_errors"):
            continue
        if stage == "final" and sample["auto_status"] not in {"AUTO_PASS", "REVIEW"}:
            continue
        accepted.append(sample)
    batches = []
    for i in range(0, len(accepted), batch_size):
        batch = accepted[i:i+batch_size]
        batches.append({"review_samples": batch, output_key: canonical({"samples": [review_payload(s) for s in batch]}),
                        "native_run_dir": str(root)})
    require(batches, "没有可审核样本；硬检查或初审拒绝记录已保留，未调用后续模型。")
    storage.write(pd.DataFrame(batches))


@OPERATOR_REGISTRY.register()
class ResearchPreReviewBatchBuilder(ResearchOperator):
    def __init__(self, batch_size: int = 5):
        super().__init__()
        require(1 <= batch_size <= 5, "审核批次必须为1到5")
        self.batch_size = batch_size

    @staticmethod
    def get_desc(lang="zh"):
        return "仅将硬检查合格样本送入初审；审核实际训练可见input，不提供额外答案证据。"

    def run(self, storage, input_key: str = "checked_sample", output_key: str = "review_input"):
        _, rows = records(storage)
        batch_reviews(rows, input_key, "preliminary", storage, output_key, self.batch_size)
        return [output_key, "review_samples"]


@OPERATOR_REGISTRY.register()
class ResearchPreReviewParser(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "按sample_id配对初审，多维PASS/FAIL/UNCERTAIN；未知或重复ID不放行。"

    def run(self, storage, input_key: str = "review_raw", output_key: str = "reviewed_sample"):
        _, rows = records(storage)
        root, _ = context(rows)
        samples = []
        for row in rows:
            samples.extend(merge_reviews(row[input_key], row["review_samples"]))
        checked = read_jsonl(root / "hard_checked.jsonl")
        seen = {s["sample_id"] for s in samples}
        samples.extend(s for s in checked if s["sample_id"] not in seen)
        write_jsonl(root / "verified_candidates.jsonl", samples)
        self.output(storage, [{output_key: s, "native_run_dir": str(root)} for s in samples])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchAnswerRefiner(ResearchOperator):
    WEBUI_CATEGORY = ("core_text", "generate")

    def __init__(self, llm_serving, system_prompt: str = REPAIR_SYSTEM, json_schema: dict = None):
        super().__init__()
        self.llm_serving, self.system_prompt = llm_serving, system_prompt
        self.schema = json_schema or GENERATION_SCHEMA

    @staticmethod
    def get_desc(lang="zh"):
        return "显式的可选修正模型节点；仅处理非事实型可修复问题，每条最多一次，其他样本不调用模型。"

    def run(self, storage, input_key: str = "reviewed_sample", output_key: str = "refined_sample"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            papers, pages, chunks, tables = p.evidence()
            packets = {x["packet_id"]: x for x in read_jsonl(p.root / "task_packets.jsonl")}
            results, revisions = [], []
            for row in rows:
                sample = row[input_key]
                if sample["auto_status"] != "REPAIRABLE" or sample["revision"] >= 1 or sample.get("hard_errors"):
                    results.append(sample)
                    continue
                packet = packets[sample["packet_id"]]
                payload = {"packet": packet, "candidate": {k: sample[k] for k in CANDIDATE["properties"]},
                           "errors": sample.get("review_reason")}
                raw = self.llm_serving.generate_from_input(
                    user_inputs=[canonical(payload)], system_prompt=self.system_prompt, json_schema=self.schema)[0]
                try:
                    accepted, bad, _ = parse_candidates(raw, {**packet, "requested": 1},
                                                       papers[sample["paper_id"]], chunks, pages)
                    require(len(accepted) == 1 and not bad, "修正输出必须恰好一条合法候选")
                    fixed = accepted[0]
                    require(all(fixed[k] == sample[k] for k in ("local_id", "task_type", "instruction", "evidence_ids")),
                            "修正不得更换问题或证据")
                    fixed.update(revision=sample["revision"]+1, parent_revision=sample["revision"])
                    errors, calc = numeric_check(fixed, tables)
                    fixed.update(hard_errors=errors, numeric_audit=calc, auto_status="REVIEW",
                                 refinement_source="llm", review_reason="修正后必须重新终审")
                    sample = fixed
                except Exception as exc:
                    sample = {**sample, "auto_status": "REJECT", "review_reason": str(exc)}
                results.append(sample)
                revisions.append(sample)
            write_jsonl(p.root / "verified_candidates.jsonl", results)
            write_jsonl(p.root / "revisions.jsonl", revisions)
            self.output(storage, [{output_key: s, "native_run_dir": str(p.root)} for s in results])
            return [output_key]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchFinalReviewBatchBuilder(ResearchOperator):
    def __init__(self, batch_size: int = 5):
        super().__init__()
        require(1 <= batch_size <= 5, "终审批次必须为1到5")
        self.batch_size = batch_size

    @staticmethod
    def get_desc(lang="zh"):
        return "为全部可准入候选构造独立终审请求，替代人工审核；不给终审模型展示初审通过结论。"

    def run(self, storage, input_key: str = "refined_sample", output_key: str = "final_review_input"):
        _, rows = records(storage)
        batch_reviews(rows, input_key, "final", storage, output_key, self.batch_size)
        return [output_key, "review_samples"]


@OPERATOR_REGISTRY.register()
class ResearchFinalReviewParser(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "严格匹配终审ID与内容指纹，保存LLM审核来源；FAIL/UNCERTAIN隔离，不伪造人工批准。"

    def run(self, storage, input_key: str = "final_review_raw", output_key: str = "final_reviewed_sample"):
        _, rows = records(storage)
        root, _ = context(rows)
        decisions, samples = [], []
        models=read_json(root/"model_roles.json") if (root/"model_roles.json").exists() else {}
        judge=models.get("final_reviewer",{}).get("model","offline_fixture_or_unreported_model")
        for row in rows:
            decisions.extend(final_decisions(row[input_key], row["review_samples"], judge))
            samples.extend(row["review_samples"])
        write_jsonl(root / "llm_final_reviews.jsonl", decisions)
        self.output(storage, [{output_key: s, "native_run_dir": str(root)} for s in samples])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchDedupQuotaSelector(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "仅采用终审全PASS样本，精确/语义去重、训练长度检查，按5/5/3/2选择并报告缺额。"

    def run(self, storage, input_key: str = "final_reviewed_sample", output_key: str = "selected_sample"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            p.select()
            chosen = read_jsonl(p.root / "selection.jsonl")
            self.output(storage, [{output_key: s, "native_run_dir": str(p.root)} for s in chosen])
            return [output_key]
        finally:
            p.close()


@OPERATOR_REGISTRY.register()
class ResearchApprovedSamplesLoader(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "只接入已完成大模型终审及筛选的运行目录；不能把旧人工流程或未审核证据当成终审通过。"

    def run(self, storage, input_key: str = "source_run", output_key: str = "selected_sample"):
        _, rows = records(storage)
        require(len(rows) == 1 and rows[0].get(input_key), "请选择已完成终审和筛选的运行目录")
        root = Path(rows[0][input_key]).resolve(strict=True)
        cfg = load_config(root / "runtime-config.json")
        require(cfg.get("review_mode") == "llm" and (root / "llm_final_reviews.jsonl").exists(),
                "该运行尚未完成大模型终审")
        chosen = read_jsonl(root / "selection.jsonl")
        self.output(storage, [{output_key: s, "native_run_dir": str(root)} for s in chosen])
        return [output_key, "native_run_dir"]


@OPERATOR_REGISTRY.register()
class ResearchAlpacaExporter(ResearchOperator):
    def __init__(self, allow_shortfall: bool = False):
        super().__init__()
        self.allow_shortfall = allow_shortfall

    @staticmethod
    def get_desc(lang="zh"):
        return "再次检查来源/终审/训练编码后导出两域Alpaca及元数据；缺额/训练环境未就绪时保存检查点。"

    def run(self, storage, input_key: str = "selected_sample", output_key: str = "release_report"):
        _, rows = records(storage)
        p = pipeline_for(rows)
        try:
            shortfalls = read_jsonl(p.root / "quota_shortfalls.jsonl")
            if shortfalls and not self.allow_shortfall:
                result = {"state": "WAITING_QUOTA", "published": False,
                          "missing": sum(r["missing"] for r in shortfalls)}
            elif p.config["mode"] == "live" and not p.config.get("training_python") and not (p.root / "loader_check.json").exists():
                result = {"state": "WAITING_TRAINING_CHECK", "published": False}
            else:
                result = {**p.release(self.allow_shortfall), "state": "RELEASED", "published": True}
            self.output(storage, [{output_key: result, "native_run_dir": str(p.root), "review_source": "llm"}])
            return [output_key]
        finally:
            p.close()
