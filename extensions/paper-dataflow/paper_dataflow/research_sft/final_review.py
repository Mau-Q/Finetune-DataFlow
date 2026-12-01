"""Model-only final review policy. Never creates human approval records."""
from collections import Counter, defaultdict

from .common import DIMENSIONS, TASKS, digest, read_jsonl, require, write_jsonl
from .quality import deduplicate, merge_reviews
from .training import local_embeddings, sample_hash

FINAL_REVIEW_SYSTEM = (
    "你是发布前的独立科研数据终审模型，本轮替代人工复核，但不得声称有人审核。"
    "只根据实际instruction/input/output和证据审核，不使用论文记忆补充证据。"
    "逐项检查事实来源、实验条件、数字解释、方案可行性和不确定性。"
    "上一轮通过不构成正确性证据；发现冲突、不完整或不确定时标FAIL或UNCERTAIN。"
    "每个sample_id每维返回PASS/FAIL/UNCERTAIN，非全PASS说明原因；repairable固定false。只输出严格JSON。"
)


def final_decisions(raw, samples, judge_model="unknown"):
    reviewed = merge_reviews(raw, samples)
    result = []
    for sample in reviewed:
        review = sample.get("review")
        decision = "PASS" if sample["auto_status"] == "AUTO_PASS" else (
            "REJECT" if sample["auto_status"] == "REJECT" else "UNCERTAIN")
        if sample.get("hard_errors"):
            decision = "REJECT"
        result.append({
            "sample_id": sample["sample_id"], "sample_hash": sample_hash(sample),
            "decision": decision, "review_source": "llm", "human_reviewed": False,
            "judge_model": judge_model,
            "dimensions": {d: review[d] if review else "UNCERTAIN" for d in DIMENSIONS},
            "reason": sample.get("review_reason", "Invalid final review"),
        })
    return result


def select_llm(samples, papers, config, counter, root):
    scope = config.get("selection_paper_ids")
    if scope is not None:
        require(scope and len(scope)==len(set(scope)), "Invalid pilot paper scope")
        known = {p["paper_id"] for p in papers if p["split"]=="train"}
        require(set(scope) <= known, "Pilot scope must contain only known training papers")
        require(all(s["paper_id"] in scope for s in samples), "Candidate outside frozen pilot scope")
        papers = [p for p in papers if p["paper_id"] in scope]
    rows = read_jsonl(root / "llm_final_reviews.jsonl") if (root / "llm_final_reviews.jsonl").exists() else []
    decisions = {(r["sample_id"], r["sample_hash"]): r for r in rows}
    eligible, excluded = [], []
    for original in samples:
        sample = dict(original)
        sample["sample_hash"] = sample_hash(sample)
        sample["human_status"] = "NOT_PERFORMED"
        sample["review_source"] = "llm"
        sample["final_review"] = decisions.get((sample["sample_id"], sample["sample_hash"]))
        decision = sample["final_review"]
        if sample.get("hard_errors") or sample["auto_status"] not in {"AUTO_PASS", "REVIEW"}:
            excluded.append({**sample, "status": "HARD_OR_PRELIMINARY_REJECT"})
            continue
        if not decision or decision.get("review_source") != "llm" or decision.get("human_reviewed") is not False:
            excluded.append({**sample, "status": "MISSING_FINAL_REVIEW"})
            continue
        if decision["decision"] != "PASS" or any(decision["dimensions"].get(d) != "PASS" for d in DIMENSIONS):
            excluded.append({**sample, "status": "FINAL_REVIEW_QUARANTINE"})
            continue
        sample["train_token_count"] = counter.sample(sample)
        sample["tokenizer_fingerprint"] = counter.fingerprint
        if sample["train_token_count"] > config["cutoff_len"]:
            excluded.append({**sample, "status": "OVERFLOW"})
            continue
        eligible.append(sample)
    vectors = local_embeddings(eligible, config) if eligible and config["mode"] == "live" else None
    kept, duplicates = deduplicate(eligible, vectors, config.get("semantic_threshold"))
    grouped = defaultdict(list)
    for sample in kept:
        grouped[sample["paper_id"], sample["task_type"]].append(sample)
    chosen, shortfalls = [], []
    for paper in sorted(papers, key=lambda p: p["paper_id"]):
        if paper["split"] != "train":
            continue
        for task in TASKS:
            target = config["tasks"][task]["target"]
            options = sorted(grouped[paper["paper_id"], task], key=lambda s: s["sample_id"])
            if task == "literature_evidence":
                options.sort(key=lambda s: not any(c["kind"] == "insufficient_evidence" for c in s["claims"]))
            chosen.extend(options[:target])
            if len(options) < target:
                shortfalls.append({"paper_id": paper["paper_id"], "task_type": task, "target": target,
                                   "actual": len(options), "missing": target - len(options)})
    write_jsonl(root / "selection.jsonl", chosen)
    write_jsonl(root / "quota_shortfalls.jsonl", shortfalls)
    write_jsonl(root / "llm_review_quarantine.jsonl", excluded)
    write_jsonl(root / "dedup.jsonl", duplicates)
    write_jsonl(root / "human_tasks.jsonl", [])
    return chosen, [], shortfalls
