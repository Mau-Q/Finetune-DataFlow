"""Auditable rule annotations and deterministic selection of approved candidates."""
from collections import Counter
import heapq

from paper_dataflow.research_sft.compact_review import SCORE_COLUMNS
from paper_dataflow.research_sft.common import DIMENSIONS, TASKS, digest, require
from paper_dataflow.research_sft.training import sample_hash


SKILLS = {
    "method_explanation": ("原理", "机制", "方法", "mechanism"),
    "formula_interpretation": ("公式", "损失", "formula", "loss"),
    "ablation_analysis": ("消融", "ablation"),
    "baseline_selection": ("基线", "baseline", "对照"),
    "variable_control": ("控制变量", "公平", "control"),
    "metric_selection": ("指标", "metric", "评价"),
    "limitation_analysis": ("局限", "限制", "边界", "limitation"),
    "hypothesis_formulation": ("假设", "hypothes"),
}


def annotate(sample):
    result = dict(sample)
    text = (sample["instruction"] + "\n" + sample["output"]).lower()
    skills = {name for name, words in SKILLS.items() if any(word in text for word in words)}
    if sample.get("numeric_checks"):
        skills.add("numeric_extraction")
    if any(check["operation"] != "identity" for check in sample.get("numeric_checks", [])):
        skills.add("table_comparison")
    if any(claim["kind"] == "insufficient_evidence" for claim in sample["claims"]):
        skills.add("uncertainty_handling")
    if any(claim.get("support") for claim in sample["claims"]):
        skills.add("evidence_grounding")
    result.update(domain=sample["research_area"], skill_tags=sorted(skills),
                  difficulty_level=None, tag_source="rules", annotation_version="research-v2-rules-1")
    return result


def approved_pool(samples, decisions, gates):
    lookup = {(row["sample_id"], row["sample_hash"]): row for row in decisions}
    thresholds = [gates[name] for name in (
        "min_question_quality", "min_answer_alignment", "min_answer_verifiability",
        "min_downstream_value", "min_alpagasus")]
    pool, rejected = [], []
    seen = set()
    for sample in samples:
        key = (sample["sample_id"], sample_hash(sample))
        require(key[0] not in seen, "Duplicate candidate identity")
        seen.add(key[0])
        decision = lookup.get(key)
        valid = (sample.get("split") == "train" and not sample.get("hard_errors")
                 and sample.get("auto_status") in {"AUTO_PASS", "REVIEW"}
                 and sample.get("official_filters_applied") is True
                 and decision is not None and decision.get("review_source") == "llm"
                 and decision.get("human_reviewed") is False and decision["decision"] == "PASS"
                 and all(decision["dimensions"].get(name) == "PASS" for name in DIMENSIONS))
        # The column names, rather than JSON dictionary order, determine score identity.
        scores = [(decision or {}).get("quality_scores", {}).get(name, 0) for name in SCORE_COLUMNS]
        valid = valid and all(isinstance(score, (int, float)) and not isinstance(score, bool)
                              and score >= threshold for score, threshold in zip(scores, thresholds))
        if valid:
            pool.append(annotate({**sample, "human_status": "NOT_PERFORMED", "review_source": "llm",
                                  "sample_hash": key[1], "final_review": decision}))
        else:
            rejected.append({"sample_id": key[0], "reason": "HARD_OR_REVIEW_GATE", "decision": decision})
    return sorted(pool, key=lambda sample: sample["sample_id"]), rejected


def coverage(samples):
    return {
        "samples": len(samples), "papers": len({sample["paper_id"] for sample in samples}),
        "task_counts": dict(Counter(sample["task_type"] for sample in samples)),
        "domain_counts": dict(Counter(sample["domain"] for sample in samples)),
        "skill_counts": dict(Counter(tag for sample in samples for tag in sample["skill_tags"])),
        "difficulty_unknown": sum(sample["difficulty_level"] is None for sample in samples),
    }


def choose(samples, policy, tasks):
    """Satisfy explicit minima first, then recompute rarity and coverage gains."""
    budget = policy.get("total_budget")
    if budget is None:
        budget = len({sample["paper_id"] for sample in samples}) * sum(v["target"] for v in tasks.values())
    cap = policy.get("max_samples_per_paper", sum(v["target"] for v in tasks.values()))
    require(type(budget) is int and budget > 0 and type(cap) is int and cap > 0, "Invalid selection budget/cap")
    minimums = [("task_type", key, value) for key, value in policy.get("task_type_minimum", {}).items()]
    minimums += [("domain", key, value) for key, value in policy.get("domain_minimum", {}).items()]
    require(all(type(value) is int and value >= 0 for _, _, value in minimums), "Invalid coverage minimum")
    require(set(policy.get("task_type_minimum", {})) <= set(TASKS), "Unknown task minimum")
    weights = {"skill": 1.0, "paper": 1.0, "combination": 0.5, **policy.get("weights", {})}
    require(all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100
                for v in weights.values()), "Invalid selection weights")
    remaining = {sample["sample_id"]: sample for sample in samples}
    require(len(remaining) == len(samples), "Duplicate selection candidate")
    selected, audit = [], []
    papers, skills, pairs = Counter(), Counter(), Counter()
    task_counts, domains = Counter(), Counter()
    frequencies = Counter(tag for sample in samples for tag in sample["skill_tags"])

    def score(sample):
        skill_gain = sum(1 / ((1 + skills[tag]) * frequencies[tag]) for tag in sample["skill_tags"])
        combination = tuple(sample["skill_tags"])
        return (weights["skill"] * skill_gain + weights["paper"] / (1 + papers[sample["paper_id"]])
                + weights["combination"] / (1 + pairs[combination]))

    def tie(sample):
        return digest([policy.get("seed", 42), sample["sample_id"]])

    def take(best, reason):
        value = score(best)
        selected.append(best)
        remaining.pop(best["sample_id"])
        papers[best["paper_id"]] += 1
        skills.update(best["skill_tags"])
        pairs[tuple(best["skill_tags"])] += 1
        task_counts[best["task_type"]] += 1
        domains[best["domain"]] += 1
        audit.append({"sample_id": best["sample_id"], "selected": True,
                      "selection_reason": reason, "marginal_value": value})

    for field, name, minimum in minimums:
        counts = task_counts if field == "task_type" else domains
        while counts[name] < minimum:
            candidates = [s for s in remaining.values() if s[field] == name and papers[s["paper_id"]] < cap]
            require(candidates and len(selected) < budget, f"Infeasible selection minimum: {field}={name}")
            take(min(candidates, key=lambda sample: (-score(sample), tie(sample))), f"minimum:{field}:{name}")
    # Marginal gains only decrease. Lazy heap updates avoid a full pool scan per selection.
    heap = [(-score(sample), tie(sample), sample["sample_id"], len(selected)) for sample in remaining.values()]
    heapq.heapify(heap)
    while heap and len(selected) < budget:
        _, order, sample_id, evaluated_at = heapq.heappop(heap)
        sample = remaining[sample_id]
        if papers[sample["paper_id"]] >= cap:
            continue
        if evaluated_at != len(selected):
            heapq.heappush(heap, (-score(sample), order, sample_id, len(selected)))
            continue
        take(sample, "coverage_marginal_gain")
    audit.extend({"sample_id": sample["sample_id"], "selected": False,
                  "selection_reason": "PAPER_CAP" if papers[sample["paper_id"]] >= cap else "BUDGET"}
                 for sample in sorted(remaining.values(), key=lambda sample: sample["sample_id"]))
    return selected, audit, {"target": budget, "selected": len(selected), "missing": budget - len(selected)}
