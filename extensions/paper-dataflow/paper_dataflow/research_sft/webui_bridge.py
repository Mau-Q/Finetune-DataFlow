"""DataFlow PandasOperator adapters for the CLI stages, with explicit human/config checkpoints.

Every function is executed only by a submitted WebUI job. Registration/validation never invokes it.
The returned frame contains control reports, not automatically approved SFT rows.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pandas as pd

from .common import load_config, read_jsonl, require, run_lock
from .runner import ResearchPipeline

STAGES = {
    "A": ("catalog_report", "论文建档与划分"),
    "B": ("preparation_report", "PDF解析与证据准备"),
    "C": ("generation_report", "四类任务生成"),
    "D": ("verification_report", "自动审核与有限修正"),
    "E": ("selection_report", "去重配额与人工审核"),
    "F": ("release_report", "审核后发布"),
}


def _missing(config, keys):
    return [key for key in keys if config.get(key) is None or config.get(key) == ""]


def run_stage(frame, stage, config_path, run_dir, reuse_source=None, prepare_limit=20):
    require(stage in STAGES, "Unknown research SFT WebUI stage")
    require(not frame.empty, "Research SFT input is empty")
    config_path = str(Path(config_path).expanduser().resolve(strict=True))
    run_dir = str(Path(run_dir).expanduser().resolve())
    report_key, label = STAGES[stage]
    if stage == "A":
        config = load_config(config_path)
        records = read_jsonl(config["catalog_path"])
        require({"paper_id", "document_id"} <= set(frame.columns), "Select the registered paper catalog dataset")
        expected = {(r["paper_id"], r["document_id"]) for r in records}
        supplied = set(zip(frame["paper_id"], frame["document_id"]))
        require(supplied == expected and len(frame) == len(records), "WebUI dataset differs from the frozen catalog")
        output = pd.DataFrame([{"sft_run_context": {
            "config_path": config_path, "run_dir": run_dir, "state": "READY",
            "control_record": True, "production_samples_collected": 0}}])
    else:
        require(len(frame) == 1 and "sft_run_context" in frame, "Missing upstream research SFT context")
        output = frame.copy()
        context = copy.deepcopy(output.iloc[0]["sft_run_context"])
        require(context["config_path"] == config_path and context["run_dir"] == run_dir, "Mixed research SFT runs")
        output.at[output.index[0], "sft_run_context"] = context
    context = output.iloc[0]["sft_run_context"]
    if stage != "A" and context["state"] != "READY":
        output[report_key] = [{"state": context["state"], "stage": stage, "skipped": True,
                               "reason": "Resume from the saved configuration/human checkpoint."}]
        return output
    pipeline = ResearchPipeline(config_path, run_dir)
    try:
        with run_lock(pipeline.root):
            if stage == "A":
                report = pipeline.plan()
                if reuse_source and not (pipeline.root / "evidence_manifest.json").exists():
                    pipeline.attach_evidence(reuse_source)
                    report["reused_source"] = str(Path(reuse_source).resolve())
            elif stage == "B":
                report = pipeline.prepare(limit=prepare_limit)
            elif stage == "C":
                missing = [] if pipeline.config["mode"] == "demo" else _missing(
                    pipeline.config, ("tokenizer_path", "generator", "reviewer", "max_cost"))
                if missing:
                    context.update(state="WAITING_CONFIGURATION", missing=missing)
                    report = {"state": context["state"], "missing": missing, "model_calls": 0,
                              "config_path": config_path}
                else:
                    report = pipeline.generate()
            elif stage == "D":
                require((pipeline.root / "candidates.jsonl").exists(), "Run generation before automatic review")
                report = pipeline.verify()
            elif stage == "E":
                missing = [] if pipeline.config["mode"] == "demo" else _missing(
                    pipeline.config, ("tokenizer_path", "embedding_model_path",
                                      "semantic_threshold", "semantic_calibration_id"))
                if missing:
                    context.update(state="WAITING_CONFIGURATION", missing=missing)
                    report = {"state": context["state"], "missing": missing, "config_path": config_path}
                else:
                    require((pipeline.root / "verified_candidates.jsonl").exists(), "Run automatic review before selection")
                    report = pipeline.select()
            else:
                require((pipeline.root / "selection.jsonl").exists(), "Run selection and human review before publishing")
                pipeline.select()
                tasks = read_jsonl(pipeline.root / "human_tasks.jsonl")
                shortfalls = read_jsonl(pipeline.root / "quota_shortfalls.jsonl")
                pending = sum(t["human_status"] not in {"PASS", "REJECT"} for t in tasks)
                if pending or (pipeline.root / "human_revision_pending.json").exists():
                    context["state"] = "WAITING_HUMAN"
                    report = {"state": context["state"], "pending": pending,
                              "human_tasks": str(pipeline.root / "human_tasks.jsonl"), "published": False}
                elif shortfalls:
                    context["state"] = "WAITING_QUOTA"
                    report = {"state": context["state"], "shortfall_file": str(pipeline.root / "quota_shortfalls.jsonl"),
                              "missing_samples": sum(r["missing"] for r in shortfalls), "published": False}
                elif pipeline.config["mode"] == "live" and not (pipeline.root / "loader_check.json").exists():
                    context["state"] = "WAITING_TRAINING_CHECK"
                    report = {"state": context["state"], "action": "Run loader-check in the configured training environment.",
                              "published": False}
                else:
                    report = pipeline.release()
                    context["state"] = "RELEASED"
                    report["published"] = True
            output[report_key] = [report]
            context["last_stage"] = stage
            context["last_stage_label"] = label
            output.at[output.index[0], "sft_run_context"] = context
            return output
    finally:
        pipeline.close()
