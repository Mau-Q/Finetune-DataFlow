"""Compact V2 adapters. Model generation and filtering remain native DataFlow nodes."""
import shutil
from pathlib import Path

import pandas as pd

from dataflow.utils.registry import OPERATOR_REGISTRY
from paper_dataflow.efficient_sft import compact_packets, compact_review_inputs, expand_generation, parse_joint_reviews
from paper_dataflow.research_sft.common import digest, file_hash, load_config, read_json, read_jsonl, require, run_lock, write_json, write_jsonl
from paper_dataflow.research_sft.native_ops import (
    ResearchOperator, ResearchPaperCatalog, ResearchEvidenceChunker, ResearchEvidenceIndexer,
    context, pipeline_for, records,
)
from paper_dataflow.research_sft.quality import candidate_from_model, numeric_check, parse_candidates
from paper_dataflow.research_sft.release import publish
from paper_dataflow.research_sft.native_runtime import job_root
from .selection import approved_pool, choose, coverage


class FrameStorage:
    """A scoped frame for composing existing operators without advancing outer storage."""
    def __init__(self, frame):
        self.frame = frame

    def read(self, kind):
        return self.frame

    def write(self, frame):
        self.frame = frame


@OPERATOR_REGISTRY.register()
class ResearchV2PaperCatalog(ResearchPaperCatalog):
    @staticmethod
    def get_desc(lang="zh"):
        return "核验论文身份与固定划分，仅选择训练论文；V2独立记录配置和代码版本。"

    def run(self, storage, input_key: str = "source_path", output_key: str = "native_run_dir"):
        output = super().run(storage, input_key, output_key)
        # FileStorage.read() still returns this step's INPUT after write().
        # Resolve the same run identity as start_run instead of rereading input.
        root = job_root(self.work_dir, storage.cache_path)
        config_path = root / "runtime-config.json"
        signature = {"version": 2, "config": file_hash(config_path),
                     "code": {p.name: file_hash(p) for p in sorted(Path(__file__).parent.glob("*.py"))}}
        target = root / "v2_manifest.json"
        if target.exists():
            require(read_json(target) == signature, "V2 implementation changed; create a new task")
        else:
            write_json(target, signature)
        return output


@OPERATOR_REGISTRY.register()
class ResearchV2EvidenceBuilder(ResearchOperator):
    def __init__(self, cache_dir: str):
        self.cache_dir = Path(cache_dir).expanduser().resolve()

    @staticmethod
    def get_desc(lang="zh"):
        return "合并证据切分、来源校验与表格索引，按PDF内容和处理版本复用证据快照。"

    def run(self, storage, input_key: str = "source_page", output_key: str = "evidence_record"):
        frame, rows = records(storage)
        root, cfg_path = context(rows)
        cfg = load_config(cfg_path)
        from paper_dataflow.research_sft import evidence, page_chunker
        key = digest({"pages": [row[input_key] for row in rows],
                      "papers": sorted({(row["paper_id"], row["document_id"], row["split"]) for row in rows}),
                      "catalog": file_hash(cfg["catalog_path"]),
                      "chunk_bytes": cfg.get("chunk_bytes", 1536),
                      "implementation": [file_hash(Path(evidence.__file__)), file_hash(Path(page_chunker.__file__))]})
        directory = self.cache_dir / key
        directory.mkdir(parents=True, exist_ok=True)
        names = ("pages.jsonl", "chunks.jsonl", "tables.jsonl", "paper_index.jsonl",
                 "parse_failures.jsonl", "preparation_summary.json", "evidence_manifest.json")
        with run_lock(directory):
            manifest = directory / "snapshot.json"
            hashes = read_json(manifest).get("files", {}) if manifest.exists() else {}
            valid = set(hashes) == set(names) and all(
                (directory / name).is_file() and file_hash(directory / name) == expected
                for name, expected in hashes.items())
            if valid:
                for name in names:
                    shutil.copyfile(directory / name, root / name)
                print("[V2证据缓存] 命中，复用已校验证据快照", flush=True)
            else:
                scoped = FrameStorage(frame)
                ResearchEvidenceChunker().run(scoped, input_key=input_key)
                ResearchEvidenceIndexer().run(scoped)
                for name in names:
                    shutil.copyfile(root / name, directory / name)
                write_json(manifest, {"key": key, "files": {name: file_hash(directory / name) for name in names}})
        self.output(storage, [{"native_run_dir": str(root), output_key: {"snapshot": key}}])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchV2TaskPacketBuilder(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "按配置题型与证据预算组卷，直接输出短标签材料；避免单独的压缩转换节点。"

    def run(self, storage, input_key: str = "evidence_record", output_key: str = "slim_generation_input"):
        _, rows = records(storage)
        pipeline = pipeline_for(rows)
        try:
            active = read_jsonl(pipeline.root / "active_papers.jsonl")
            requests = [{"paper_id": paper["paper_id"], "task_type": task, "missing": settings["initial"]}
                        for paper in active for task, settings in pipeline.config["tasks"].items()]
            packets, skipped = pipeline.build_packets(shortages=requests)
            write_jsonl(pipeline.root / "task_packets.jsonl", packets)
            write_jsonl(pipeline.root / "skipped_slots.jsonl", skipped)
            frame = compact_packets(pd.DataFrame([
                {"task_packet": packet, "native_run_dir": str(pipeline.root)} for packet in packets]))
            require(not frame.empty, "No evidence-backed task packets")
            if output_key != "slim_generation_input":
                frame = frame.rename(columns={"slim_generation_input": output_key})
            storage.write(frame)
            return ["task_packet", output_key]
        finally:
            pipeline.close()


@OPERATOR_REGISTRY.register()
class ResearchV2CandidateNormalizer(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "还原短标签、解析候选并核对原文引用；一次输出instruction、input、output和溯源记录。"

    def run(self, storage, input_key: str = "generation_raw", output_key: str = "sample_record",
            output_instruction_key: str = "instruction", output_input_key: str = "input",
            output_response_key: str = "output"):
        frame, rows = records(storage)
        pipeline = pipeline_for(rows)
        try:
            papers, pages, chunks, _ = pipeline.evidence()
            expanded = expand_generation(frame.rename(columns={input_key: "generation_raw"}))
            good, invalid = [], []
            for row in expanded.to_dict("records"):
                packet = row["task_packet"]
                accepted, bad, _ = parse_candidates(row["generation_expanded"], packet,
                                                    papers[packet["paper_id"]], chunks, pages)
                good.extend(accepted)
                invalid.extend(bad)
            write_jsonl(pipeline.root / "candidates.jsonl", good)
            write_jsonl(pipeline.root / "generation_invalid.jsonl", invalid)
            self.output(storage, [{output_key: sample, "native_run_dir": str(pipeline.root),
                                   output_instruction_key: sample["instruction"], output_input_key: sample["input"],
                                   output_response_key: sample["output"]} for sample in good])
            return [output_key, output_instruction_key, output_input_key, output_response_key]
        finally:
            pipeline.close()


@OPERATOR_REGISTRY.register()
class ResearchV2ReviewPacketBuilder(ResearchOperator):
    def __init__(self, batch_size: int = 3):
        require(type(batch_size) is int and 1 <= batch_size <= 3, "V2 review batch must be 1..3")
        self.batch_size = batch_size

    @staticmethod
    def get_desc(lang="zh"):
        return "将硬检查与去重后的候选组为联合审核批次，直接生成短编号审核材料。"

    def run(self, storage, input_key: str = "checked_sample", output_key: str = "joint_review_input"):
        _, rows = records(storage)
        root, _ = context(rows)
        accepted = [{**row[input_key], "auto_status": "REVIEW", "official_filters_applied": True} for row in rows]
        require(all(not sample.get("hard_errors") for sample in accepted), "Hard failures cannot enter review")
        write_jsonl(root / "verified_candidates.jsonl", accepted)
        batches = [{"native_run_dir": str(root), "review_samples": accepted[start:start + self.batch_size]}
                   for start in range(0, len(accepted), self.batch_size)]
        frame = compact_review_inputs(pd.DataFrame(batches))
        if output_key != "joint_review_input":
            frame = frame.rename(columns={"joint_review_input": output_key})
        storage.write(frame)
        return [output_key, "review_samples"]


@OPERATOR_REGISTRY.register()
class ResearchV2ReviewGate(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "严格绑定审核编号与样本内容；保存全部合格候选、隔离原因及规则技能标签。"

    def run(self, storage, input_key: str = "final_review_raw", output_key: str = "approved_sample"):
        frame, rows = records(storage)
        root, cfg_path = context(rows)
        parse_joint_reviews(frame.rename(columns={input_key: "final_review_raw"}))
        config = load_config(cfg_path)
        pool, rejected = approved_pool(read_jsonl(root / "verified_candidates.jsonl"),
                                       read_jsonl(root / "llm_final_reviews.jsonl"), config["quality_gate"])
        write_jsonl(root / "approved_pool.jsonl", pool)
        write_jsonl(root / "pool_rejections.jsonl", rejected)
        write_json(root / "coverage_report.json", coverage(pool))
        write_json(root / "pool_manifest.json", {"version": 2, "samples": len(pool),
                   "files": {name: file_hash(root / name) for name in
                             ("approved_pool.jsonl", "verified_candidates.jsonl", "llm_final_reviews.jsonl")}})
        self.output(storage, [{"native_run_dir": str(root), output_key: sample} for sample in pool])
        return [output_key]


def select_pool(root, config, samples):
    selected, audit, report = choose(samples, config.get("v2_selection", {}), config["tasks"])
    write_jsonl(root / "selection.jsonl", selected)
    write_jsonl(root / "selection_audit.jsonl", audit)
    write_json(root / "selection_report.json", report)
    write_json(root / "selected_coverage.json", coverage(selected))
    (root / "缺额说明.md").write_text(
        f"# V2 选样结果\n\n目标 {report['target']} 条，导出 {report['selected']} 条，缺额 {report['missing']} 条。\n\n"
        "仅发布通过硬检查和联合审核的候选。题型和领域分布见 selected_coverage.json，"
        "逐条选择原因见 selection_audit.jsonl。\n", encoding="utf-8")
    write_jsonl(root / "quota_shortfalls.jsonl", [report] if report["missing"] else [])
    write_jsonl(root / "human_tasks.jsonl", [])
    return selected, report


@OPERATOR_REGISTRY.register()
class ResearchV2InformativeSelector(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "仅从审核合格池按技能稀缺、论文覆盖和组合增益选样，约束每篇上限并记录选择原因。"

    def run(self, storage, input_key: str = "approved_sample", output_key: str = "selected_sample"):
        _, rows = records(storage)
        root, cfg_path = context(rows)
        selected, _ = select_pool(root, load_config(cfg_path), [row[input_key] for row in rows])
        self.output(storage, [{"native_run_dir": str(root), output_key: sample} for sample in selected])
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchV2AlpacaExporter(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "复核选中样本的来源、数值及审核，导出Alpaca三字段供WebUI收录与评测，另存来源、技能元数据和缺额说明。"

    def run(self, storage, input_key: str = "selected_sample"):
        _, rows = records(storage)
        pipeline = pipeline_for(rows)
        try:
            samples = [row[input_key] for row in rows]
            require(samples == read_jsonl(pipeline.root / "selection.jsonl"), "Selected snapshot changed")
            papers, pages, chunks, tables = pipeline.evidence()
            packets = {packet["packet_id"]: packet for packet in read_jsonl(pipeline.root / "task_packets.jsonl")}
            from paper_dataflow.research_sft.protocol import CANDIDATE
            for sample in samples:
                raw = {key: sample[key] for key in CANDIDATE["properties"]}
                rebuilt = candidate_from_model(raw, packets[sample["packet_id"]], papers[sample["paper_id"]], chunks, pages)
                require(rebuilt["sample_id"] == sample["sample_id"] and rebuilt["input"] == sample["input"],
                        "Export source or sample identity mismatch")
                require(not numeric_check(sample, tables)[0], "Export numeric verification failed")
            directory = publish(pipeline.root, samples, [], read_jsonl(pipeline.root / "quota_shortfalls.jsonl"),
                                list(papers.values()), pipeline.config, pipeline.token_counter(), allow_shortfall=True)
            report = {
                "release": str(directory), "samples": len(samples), "state": "RELEASED", "published": True,
                "pool": str(pipeline.root / "approved_pool.jsonl"),
                "selection_report": str(pipeline.root / "selection_report.json"),
            }
            # The final DataFrame is the WebUI training artifact. Keep reports and
            # full source/review records separate from the three-field contract.
            write_json(pipeline.root / "webui_release_report.json", report)
            alpaca = [{key: sample[key] for key in ("instruction", "input", "output")} for sample in samples]
            write_jsonl(pipeline.root / "webui_alpaca.jsonl", alpaca)
            write_jsonl(pipeline.root / "webui_provenance.jsonl", [
                {"row_index": index, "sample_id": sample["sample_id"],
                 "paper_id": sample["paper_id"], "task_type": sample["task_type"],
                 "selected_sample_path": str(pipeline.root / "selection.jsonl")}
                for index, sample in enumerate(samples)])
            self.output(storage, alpaca)
            return ["instruction", "input", "output"]
        finally:
            pipeline.close()
