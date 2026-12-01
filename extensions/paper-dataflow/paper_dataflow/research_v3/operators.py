"""V3 stage composition. Six generic processing nodes remain native DataFlow."""
from pathlib import Path
from io import StringIO
import pandas as pd

from dataflow.utils.registry import OPERATOR_REGISTRY
from paper_dataflow.research_sft.common import file_hash, read_json, read_jsonl, require, strict_json, canonical, write_json, write_jsonl
from paper_dataflow.research_sft.native_ops import ResearchOperator, ResearchPaperCatalog, ResearchEvidenceNumericCheck, records
from paper_dataflow.research_sft.native_runtime import job_root
from paper_dataflow.operators.paper.generate.preparation import MinerU4PDFParser, MinerU4PageExtractor
from paper_dataflow.research_v2.operators import (
    FrameStorage, ResearchV2EvidenceBuilder, ResearchV2CandidateNormalizer,
    ResearchV2ReviewGate, ResearchV2InformativeSelector, ResearchV2AlpacaExporter,
    ResearchV2TaskPacketBuilder, ResearchV2ReviewPacketBuilder,
)


class StageStorage(FrameStorage):
    """Preserve FileStorage JSON semantics at removed disk boundaries.

    Pandas JSON rounding/parsing affects coordinates used in evidence IDs. An
    in-memory serialization roundtrip retains V2 identity without extra files.
    """
    def write(self, frame):
        if frame.empty:
            self.frame = frame.copy()
        else:
            text = frame.to_json(orient="records", lines=True, force_ascii=False)
            self.frame = pd.read_json(StringIO(text), lines=True)


@OPERATOR_REGISTRY.register()
class ResearchV3PaperCatalog(ResearchPaperCatalog):
    def __init__(self, config_path: str, work_dir: str, limit_papers: int = 40, paper_offset: int = 0):
        require(type(limit_papers) is int and limit_papers >= 0, "Invalid paper limit")
        require(type(paper_offset) is int and paper_offset >= 0, "Invalid paper offset")
        super().__init__(config_path, work_dir, limit_papers=0)
        self.batch_limit, self.paper_offset = limit_papers, paper_offset

    @staticmethod
    def get_desc(lang="zh"):
        return "核验论文与固定划分，选择训练论文；独立冻结V3配置和处理代码。"

    def run(self, storage, input_key: str = "source_path", output_key: str = "native_run_dir"):
        result = super().run(storage, input_key, output_key)
        root = job_root(self.work_dir, storage.cache_path)
        from paper_dataflow.research_sft.common import read_jsonl
        papers = read_jsonl(root / "active_papers.jsonl")
        selected = papers[self.paper_offset:self.paper_offset + self.batch_limit] if self.batch_limit else papers[self.paper_offset:]
        require(bool(selected), "Paper offset is beyond the training set")
        from paper_dataflow.research_v2 import operators as v2
        from paper_dataflow.research_v2 import selection, serving
        from paper_dataflow.research_sft import native_ops
        from paper_dataflow.operators.paper.generate import preparation
        from paper_dataflow import efficient_sft
        from . import reporting, task_quality
        paths = [Path(module.__file__) for module in (v2, native_ops, preparation, selection, serving, efficient_sft, reporting, task_quality)]
        paths.append(Path(__file__))
        signature = {"version": 3, "config": file_hash(root / "runtime-config.json"),
                     "scope": {"limit_papers": self.batch_limit, "paper_offset": self.paper_offset},
                     "code": {str(path.relative_to(Path(__file__).parents[1])): file_hash(path) for path in paths}}
        target = root / "v3_manifest.json"
        if target.exists():
            require(read_json(target) == signature, "V3 implementation changed; create a new task")
        else:
            write_json(target, signature)
        write_jsonl(root / "active_papers.jsonl", selected)
        self.output(storage, [{**row, output_key: str(root)} for row in selected])
        return result


@OPERATOR_REGISTRY.register()
class ResearchV3EvidencePreparation(ResearchOperator):
    def __init__(self, mineru_script: str, output_dir: str, evidence_cache_dir: str,
                 tier: str = "basic", timeout_seconds: int = 1800, api_url: str = ""):
        super().__init__()
        self.parser = MinerU4PDFParser(mineru_script, output_dir, tier, timeout_seconds, api_url)
        self.extractor = MinerU4PageExtractor()
        self.builder = ResearchV2EvidenceBuilder(evidence_cache_dir)

    @staticmethod
    def get_desc(lang="zh"):
        return "调用MinerU并提取页面，建立证据与表格索引；复用校验通过的解析归档，缓存独立。"

    def run(self, storage, input_key: str = "source_path", output_key: str = "evidence_record"):
        frame, _ = records(storage)
        scoped = StageStorage(frame)
        self.parser.run(scoped, input_key=input_key, output_key="parsed_document")
        self.extractor.run(scoped, input_key="parsed_document", output_key="source_page")
        self.builder.run(scoped, input_key="source_page", output_key=output_key)
        storage.write(scoped.frame)
        return [output_key]


@OPERATOR_REGISTRY.register()
class ResearchV3CandidateValidator(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "还原短标签与原文引用，展开Alpaca字段，并核对表格数值、单位和计算。"

    def run(self, storage, input_key: str = "generation_raw", output_key: str = "checked_sample",
            output_instruction_key: str = "instruction", output_input_key: str = "input",
            output_response_key: str = "output"):
        frame, rows = records(storage)
        from .reporting import observe_generation, save_funnel
        root = Path(rows[0]["native_run_dir"])
        write_jsonl(root / "generation_observations.jsonl", observe_generation(rows))
        from .task_quality import expand_reply, error_categories
        from paper_dataflow.research_sft.native_ops import pipeline_for
        from paper_dataflow.research_sft.quality import parse_candidates
        import jsonschema
        pipeline = pipeline_for(rows)
        try:
            papers, pages, chunks, _ = pipeline.evidence()
            good, invalid = [], []
            for row in rows:
                packet = row["task_packet"]
                try:
                    expanded = expand_reply(row[input_key], packet)
                    accepted, bad, _ = parse_candidates(expanded, packet, papers[packet["paper_id"]], chunks, pages)
                    for failure in bad:
                        failure["reason"] = failure.get("raw", {}).get("slim_invalid", failure["reason"])
                    good.extend(accepted)
                    invalid.extend(bad)
                except (ValueError, KeyError, TypeError, jsonschema.ValidationError) as exc:
                    invalid.append({"packet_id": packet["packet_id"], "paper_id": packet["paper_id"],
                                    "reason": str(exc), "status": "REJECT"})
            write_jsonl(root / "candidates.jsonl", good)
            write_jsonl(root / "generation_invalid.jsonl", invalid)
            scoped = StageStorage(pd.DataFrame([{"sample_record": s, "native_run_dir": str(root),
                output_instruction_key: s["instruction"], output_input_key: s["input"],
                output_response_key: s["output"]} for s in good]))
            require(bool(good), "No source-validated candidates; inspect generation_invalid.jsonl")
        finally:
            pipeline.close()
        ResearchEvidenceNumericCheck().run(scoped, input_key="sample_record", output_key=output_key)
        for sample in scoped.frame[output_key]:
            sample["hard_error_categories"] = error_categories(sample["hard_errors"])
        write_jsonl(root / "hard_checked.jsonl", scoped.frame[output_key].to_list())
        save_funnel(root)
        storage.write(scoped.frame)
        return [output_key, output_instruction_key, output_input_key, output_response_key]


@OPERATOR_REGISTRY.register()
class ResearchV3ReviewPublisher(ResearchOperator):
    @staticmethod
    def get_desc(lang="zh"):
        return "核验联合审核、保存合格池并选样，复核来源后发布数据及四类任务漏斗；保留待整理的训练字段。"

    def run(self, storage, input_key: str = "final_review_raw", output_key: str = "selected_sample"):
        frame, _ = records(storage)
        scoped = StageStorage(frame)
        ResearchV2ReviewGate().run(scoped, input_key=input_key, output_key="approved_sample")
        ResearchV2InformativeSelector().run(scoped, input_key="approved_sample", output_key=output_key)
        root = Path(scoped.frame.iloc[0]["native_run_dir"])
        note = root / "缺额说明.md"
        note.write_text(note.read_text(encoding="utf-8").replace("# V2 选样结果", "# V3 选样结果"), encoding="utf-8")
        selected = scoped.frame.copy()
        ResearchV2AlpacaExporter().run(scoped, input_key=output_key)
        # Publish/verification remains explicit custom logic; the following native
        # PandasOperator performs only a literal three-column projection.
        for key in ("instruction", "input", "output"):
            selected[key] = scoped.frame[key].to_list()
        from .reporting import save_funnel
        stages = {}
        if hasattr(storage, "_get_cache_file_path"):
            stages = {"exact_dedup": storage._get_cache_file_path(7),
                      "near_dedup": storage._get_cache_file_path(8)}
        save_funnel(root, stages, exported=True)
        storage.write(selected)
        return [output_key, "instruction", "input", "output"]


# Public names follow DataFlow's functional naming convention. The implementations
# above and V2 names remain registered so frozen historical tasks still resolve.
# These aliases are project extensions, not operators from upstream DataFlow.
OPERATOR_RENAMES = {
    "ResearchV3PaperCatalog": "PaperCatalogFilter",
    "ResearchV3EvidencePreparation": "MinerUToEvidenceConverter",
    "ResearchV2TaskPacketBuilder": "SFTTaskGenerator",
    "ResearchV3CandidateValidator": "GroundedSampleRefiner",
    "ResearchV2ReviewPacketBuilder": "SFTReviewBatchGenerator",
    "ResearchV3ReviewPublisher": "ReviewedSampleExporter",
}


@OPERATOR_REGISTRY.register()
class PaperCatalogFilter(ResearchV3PaperCatalog):
    """Project extension for paper-level split and batch selection."""
    WEBUI_CATEGORY = ("core_text", "filter")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return ResearchV3PaperCatalog.get_desc(lang)


@OPERATOR_REGISTRY.register()
class MinerUToEvidenceConverter(ResearchV3EvidencePreparation):
    """Project adapter for self-hosted MinerU and source-preserving evidence."""
    WEBUI_CATEGORY = ("knowledge_cleaning", "generate")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return ResearchV3EvidencePreparation.get_desc(lang)


@OPERATOR_REGISTRY.register()
class SFTTaskGenerator(ResearchV2TaskPacketBuilder):
    """Project task-packet builder; does not invoke a model."""
    WEBUI_CATEGORY = ("core_text", "generate")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return "构造四类任务；优先选择条件一致的同表指标，定性题使用含实际对比观察的原文。"

    def run(self, storage, input_key: str = "evidence_record", output_key: str = "slim_generation_input"):
        from .task_quality import prepare_packet, prompt_material
        frame, _ = records(storage)
        scoped = StageStorage(frame)
        super().run(scoped, input_key, output_key)
        root = Path(scoped.frame.iloc[0]["native_run_dir"])
        chunks = {c["chunk_id"]: c for c in read_jsonl(root / "chunks.jsonl")}
        paper_chunks = {}
        for eid, chunk in chunks.items():
            paper_chunks.setdefault(chunk["paper_id"], {})[eid] = chunk
        by_paper = {}
        for table in read_jsonl(root / "tables.jsonl"):
            by_paper.setdefault(table["paper_id"], []).append(table)
        prepared, skipped = [], read_jsonl(root / "skipped_slots.jsonl")
        for row in scoped.frame.to_dict("records"):
            packet = row["task_packet"]
            packet_new = prepare_packet(packet, by_paper.get(packet["paper_id"], []),
                                        paper_chunks.get(packet["paper_id"], {}))
            if packet_new is None:
                skipped.append({"paper_id": packet["paper_id"], "task_type": packet["task_type"],
                                "missing": packet["requested"], "reason": "NO_RELIABLE_COMPARISON_EVIDENCE"})
                continue
            prepared.append({**row, "task_packet": packet_new, output_key: prompt_material(packet_new)})
        require(bool(prepared), "No task packets satisfy V3 evidence requirements")
        write_jsonl(root / "task_packets.jsonl", [r["task_packet"] for r in prepared])
        write_jsonl(root / "skipped_slots.jsonl", skipped)
        storage.write(pd.DataFrame(prepared))
        return ["task_packet", output_key]


@OPERATOR_REGISTRY.register()
class GroundedSampleRefiner(ResearchV3CandidateValidator):
    """Project source, citation and numeric validation stage."""
    WEBUI_CATEGORY = ("core_text", "refine")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return ResearchV3CandidateValidator.get_desc(lang)


@OPERATOR_REGISTRY.register()
class SFTReviewBatchGenerator(ResearchV2ReviewPacketBuilder):
    """Project review-packet builder; does not invoke a model."""
    WEBUI_CATEGORY = ("core_text", "generate")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return "将候选组为联合审核批次，为结果分析附上组题时确定的定量或定性模式。"

    def run(self, storage, input_key: str = "checked_sample", output_key: str = "joint_review_input"):
        frame, rows = records(storage)
        root = Path(rows[0]["native_run_dir"])
        modes = {packet["packet_id"]: packet["comparison_mode"]
                 for packet in read_jsonl(root / "task_packets.jsonl")
                 if "comparison_mode" in packet}
        scoped = StageStorage(frame)
        keys = super().run(scoped, input_key, output_key)
        materials = []
        for batch in scoped.frame.to_dict("records"):
            material = strict_json(batch[output_key])
            for item, sample in zip(material["samples"], batch["review_samples"], strict=True):
                if sample["task_type"] == "result_analysis":
                    mode = modes.get(sample["packet_id"], "numeric" if sample.get("numeric_checks") else "qualitative")
                    require(mode in {"numeric", "qualitative"}, "Invalid result-analysis review mode")
                    item["comparison_mode"] = mode
            materials.append(canonical(material))
        scoped.frame[output_key] = materials
        storage.write(scoped.frame)
        return keys


@OPERATOR_REGISTRY.register()
class ReviewedSampleExporter(ResearchV3ReviewPublisher):
    """Project review gate, constrained selection and verified publication."""
    WEBUI_CATEGORY = ("core_text", "refine")
    OPERATOR_ORIGIN = "project"

    @staticmethod
    def get_desc(lang="zh"):
        return ResearchV3ReviewPublisher.get_desc(lang)
