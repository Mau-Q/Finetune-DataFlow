"""Per-task loss accounting, independent of model inference and training payloads."""
from collections import Counter
from pathlib import Path
from paper_dataflow.research_sft.common import read_json, read_jsonl, write_json, write_jsonl, strict_json

LABELS = {"literature_extract": "事实提取", "literature_evidence": "文献理解",
          "experiment_design": "实验设计", "result_analysis": "结果分析"}


def observe_generation(rows):
    result = []
    for row in rows:
        packet = row["task_packet"]
        count, error, reason = None, "", ""
        try:
            reply = strict_json(row["generation_raw"])
            if not isinstance(reply, dict) or not isinstance(reply.get("candidates"), list):
                raise ValueError("No candidate array")
            count = len(reply["candidates"])
            reason = reply.get("skip_reason", "")
        except (ValueError, TypeError) as exc:
            error = str(exc)
        result.append({"packet_id": packet["packet_id"], "task_type": packet["task_type"],
                       "requested": packet["requested"], "returned": count,
                       "unreadable_reply": bool(error), "error": error, "skip_reason": reason})
    return result


def _load(root, name):
    path = root / name
    return read_jsonl(path) if path.exists() else None


def _counts(rows):
    if rows is None:
        return None
    return Counter(row["task_type"] for row in rows)


def task_funnel(root, native_stages=None, exported=False):
    root = Path(root)
    cfg = read_json(root / "runtime-config.json")
    papers = _load(root, "active_papers.jsonl")
    paper_count = len(papers) if papers is not None else None
    packets = _load(root, "task_packets.jsonl")
    observations = _load(root, "generation_observations.jsonl")
    candidates = _counts(_load(root, "candidates.jsonl"))
    hard = _load(root, "hard_checked.jsonl")
    hard_pass = _counts([s for s in hard if not s.get("hard_errors")] if hard is not None else None)
    verified = _counts(_load(root, "verified_candidates.jsonl"))
    approved = _counts(_load(root, "approved_pool.jsonl"))
    selected = _counts(_load(root, "selection.jsonl"))
    invalid = _load(root, "generation_invalid.jsonl") or []
    packet_types = {p["packet_id"]: p["task_type"] for p in packets or []}
    selection_audit = _load(root, "selection_audit.jsonl") or []
    pool = _load(root, "approved_pool.jsonl") or []
    sample_types = {sample["sample_id"]: sample["task_type"] for sample in pool}
    native = {}
    for stage, path in (native_stages or {}).items():
        rows = read_jsonl(path) if Path(path).is_file() else None
        native[stage] = _counts([r["checked_sample"] for r in rows] if rows is not None else None)

    def number(counter, task):
        return counter.get(task, 0) if counter is not None else None

    report = {"version": 3, "papers": paper_count, "counts_are_observed": True, "tasks": []}
    for task, label in LABELS.items():
        settings = cfg["tasks"][task]
        obs = [o for o in observations if o["task_type"] == task] if observations is not None else None
        returned = sum(o["returned"] for o in obs if o["returned"] is not None) if obs is not None else None
        unknown = sum(o["returned"] is None for o in obs) if obs is not None else None
        requested = sum(p["requested"] for p in packets if p["task_type"] == task) if packets is not None else None
        planned = paper_count * settings["initial"] if paper_count is not None else None
        target = paper_count * settings["target"] if paper_count is not None else None
        exact = number(native.get("exact_dedup"), task)
        near = number(native.get("near_dedup", verified), task)
        valid = number(candidates, task)
        checked = number(hard_pass, task)
        quality = number(approved, task)
        chosen = number(selected, task)
        count = chosen if exported else None
        def loss(a, b):
            return max(a-b, 0) if a is not None and b is not None else None
        row = {"task_type": task, "label": label, "planned_candidates": planned, "planned_export": target,
               "packet_requested": requested, "generated_known": returned, "unknown_generation_packets": unknown,
               "valid_candidates": valid, "hard_pass": checked, "after_exact_dedup": exact,
               "after_near_dedup": near, "quality_pass": quality, "selected": chosen, "exported": count,
               "shortfall": loss(target, count), "surplus": loss(count, target),
               "quality_pass_rate": quality / near if quality is not None and near else None,
               "losses": {"before_generation": loss(planned, requested),
                          "model_underfill_known": loss(requested, returned) if unknown == 0 else None,
                          "candidate_validation_known": loss(returned, valid) if unknown == 0 else None,
                          "hard_checks": loss(valid, checked), "exact_dedup": loss(checked, exact),
                          "near_dedup": loss(exact, near), "joint_review": loss(near, quality),
                          "selection": loss(quality, chosen)}}
        row["hard_failure_reasons"] = dict(Counter(
            reason for sample in hard or [] if sample["task_type"] == task
            for reason in sample.get("hard_errors", [])))
        row["hard_failure_categories"] = dict(Counter(
            category for sample in hard or [] if sample["task_type"] == task
            for category in sample.get("hard_error_categories", [])))
        row["candidate_validation_reasons"] = dict(Counter(
            str(sample.get("reason", "unknown")).splitlines()[0][:160]
            for sample in invalid if packet_types.get(sample.get("packet_id")) == task))
        row["selection_exclusion_reasons"] = dict(Counter(
            entry["selection_reason"] for entry in selection_audit
            if not entry["selected"] and sample_types.get(entry["sample_id"]) == task))
        report["tasks"].append(row)
    budget = cfg.get("v2_selection", {}).get("total_budget")
    actual = sum(row["exported"] for row in report["tasks"]) if exported else None
    report["total_budget"] = budget
    report["exported"] = actual
    report["budget_shortfall"] = max(budget-actual, 0) if budget is not None and actual is not None else None
    report["note"] = "生成量仅统计可读取的实际候选；未知回复不推算。题型缺额可与总预算缺额不同，题型间允许替补。"
    return report


def save_funnel(root, native_stages=None, exported=False):
    report = task_funnel(root, native_stages, exported)
    write_json(Path(root) / "task_funnel.json", report)
    lines = ["# V3 四类任务漏斗", "",
             "| 任务 | 候选计划 | 实际组卷 | 已知生成量 | 原文校验通过 | 数值通过 | 精确去重后 | 近似去重后 | 审核通过 | 导出目标 | 导出 | 缺额 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    fields = ("planned_candidates", "packet_requested", "generated_known", "valid_candidates", "hard_pass",
              "after_exact_dedup", "after_near_dedup", "quality_pass", "planned_export", "exported", "shortfall")
    for row in report["tasks"]:
        values = ["未测" if row[k] is None else str(row[k]) for k in fields]
        lines.append("| " + row["label"] + " | " + " | ".join(values) + " |")
    lines.extend(["", report["note"], "", "各阶段损失及未知回复数量见 task_funnel.json。"])
    (Path(root) / "task_funnel.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report
