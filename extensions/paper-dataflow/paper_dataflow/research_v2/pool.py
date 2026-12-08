"""Offline global deduplication and reselection, including compatible historical V1 pools."""
from pathlib import Path

import pandas as pd

from dataflow.operators.general_text import HashDeduplicateFilter, MinHashDeduplicateFilter
from paper_dataflow.research_sft.common import file_hash, load_config, read_json, read_jsonl, require, write_json, write_jsonl
from paper_dataflow.research_sft.quality import candidate_from_model, numeric_check
from paper_dataflow.research_sft.protocol import CANDIDATE
from paper_dataflow.research_sft.release import publish
from paper_dataflow.research_sft.training import TokenCounter
from .operators import FrameStorage, select_pool
from .selection import approved_pool, coverage


def reselect(run_paths, output_dir, policy):
    roots = sorted({Path(path).expanduser().resolve(strict=True) for path in run_paths})
    target = Path(output_dir).expanduser().resolve()
    require(roots and not target.exists(), "Use a new output directory for global reselection")
    require(not any(target.is_relative_to(root) or root.is_relative_to(target) for root in roots),
            "Reselection output must be separate from source runs")
    candidates, all_papers, sources, pool_ids, policies = {}, {}, {}, {}, []
    for root in roots:
        if (root / "pool_manifest.json").exists():
            for name, expected in read_json(root / "pool_manifest.json").get("files", {}).items():
                require(name in {"approved_pool.jsonl", "verified_candidates.jsonl", "llm_final_reviews.jsonl"}
                        and file_hash(root / name) == expected, "Approved pool snapshot modified")
        config = load_config(root / "runtime-config.json")
        require(config.get("generation_only") and config.get("review_mode") == "llm", "Expected generation-only LLM-reviewed pool")
        policies.append(config)
        require(config["mode"] == policies[0]["mode"], "Cannot mix demo and live pools")
        manifest = read_json(root / "evidence_manifest.json")
        for name, expected in manifest["files"].items():
            require(file_hash(root / name) == expected, "Evidence snapshot modified")
        papers = {p["paper_id"]: p for p in read_json(root / "split_manifest.json")["papers"]}
        for paper in papers.values():
            old = all_papers.get(paper["paper_id"])
            require(old is None or (old["document_id"], old["split"], old["paper_group_id"]) ==
                    (paper["document_id"], paper["split"], paper["paper_group_id"]), "Conflicting paper identity/split")
            all_papers[paper["paper_id"]] = paper
            for kind in ("paper_group_id", "document_id"):
                key = (kind, paper[kind])
                require(key not in pool_ids or pool_ids[key] == paper["split"], "Cross-pool split leakage")
                pool_ids[key] = paper["split"]
        pages = {(p["document_id"], p["page_number"]): p for p in read_jsonl(root / "pages.jsonl")}
        chunks = {c["chunk_id"]: c for c in read_jsonl(root / "chunks.jsonl")}
        tables = {t["table_id"]: t for t in read_jsonl(root / "tables.jsonl")}
        packets = {p["packet_id"]: p for p in read_jsonl(root / "task_packets.jsonl")}
        decisions = read_jsonl(root / "llm_final_reviews.jsonl")
        lookup = {d["sample_id"]: d for d in decisions}
        pool, _ = approved_pool(read_jsonl(root / "verified_candidates.jsonl"), decisions, config["quality_gate"])
        for sample in pool:
            rebuilt = candidate_from_model({key: sample[key] for key in CANDIDATE["properties"]},
                packets[sample["packet_id"]], papers[sample["paper_id"]], chunks, pages)
            require(rebuilt["input"] == sample["input"] and not numeric_check(sample, tables)[0], "Pool provenance/numeric failure")
            old = candidates.get(sample["sample_id"])
            require(old is None or old["sample_hash"] == sample["sample_hash"], "Conflicting sample identity")
            candidates[sample["sample_id"]] = sample
            sources[sample["sample_id"]] = {"run": str(root), "decision": lookup[sample["sample_id"]],
                                             "chunks": [chunks[key] for key in sample["evidence_ids"]]}
    require(candidates, "No approved candidates")
    frame = pd.DataFrame([{**{key: sample[key] for key in ("instruction", "input", "output")},
                           "sample": sample} for sample in sorted(candidates.values(), key=lambda row: row["sample_id"])])
    storage = FrameStorage(frame)
    HashDeduplicateFilter().run(storage, input_keys=["instruction", "input", "output"])
    MinHashDeduplicateFilter(threshold=policies[0]["quality_gate"].get("minhash_threshold", 0.9)).run(
        storage, input_keys=["instruction", "input", "output"])
    pool = storage.frame["sample"].tolist()
    config = {key: value for key, value in policies[0].items() if not key.startswith("_")}
    config["v2_selection"] = policy
    target.mkdir(parents=True)
    write_jsonl(target / "approved_pool.jsonl", pool)
    write_json(target / "coverage_report.json", coverage(pool))
    selected, _ = select_pool(target, config, pool)
    require(selected, "No selected samples")
    used_chunks = {chunk["chunk_id"]: chunk for sample in selected for chunk in sources[sample["sample_id"]]["chunks"]}
    write_jsonl(target / "chunks.jsonl", list(used_chunks.values()))
    write_jsonl(target / "verified_candidates.jsonl", pool)
    write_jsonl(target / "llm_final_reviews.jsonl", [sources[sample["sample_id"]]["decision"] for sample in pool])
    write_json(target / "pool_manifest.json", {"sources": [{"run": str(root),
               "config_sha256": file_hash(root / "runtime-config.json"), "candidate_sha256":
               file_hash(root / "verified_candidates.jsonl"), "review_sha256": file_hash(root / "llm_final_reviews.jsonl")}
               for root in roots], "pool_samples": len(pool), "selection": policy})
    return publish(target, selected, [], read_jsonl(target / "quota_shortfalls.jsonl"), list(all_papers.values()),
                   config, TokenCounter(config), allow_shortfall=True)
