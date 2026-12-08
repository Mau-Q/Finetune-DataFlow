"""Fail-closed protocols, grounded provenance, Decimal calculations and per-ID reviews."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from math import sqrt

import jsonschema

from .common import DIMENSIONS, TASKS, canonical, digest, require, strict_json
from .evidence import validate_chunk
from .protocol import CANDIDATE, REVIEW_SCHEMA


def render_input(paper, chunks, ids, label_map=None):
    labels={v:k for k,v in (label_map or {f"E{i+1}":c for i,c in enumerate(ids)}).items()}
    return "[论文标题]\n" + paper["title"] + "\n\n[论文证据]\n" + "\n\n".join(
        f"[{labels[c]}｜{chunks[c]['section']}｜PDF第{','.join(map(str, chunks[c]['page_numbers']))}页]\n{chunks[c]['text']}"
        for i, c in enumerate(ids))


def candidate_from_model(raw, packet, paper, chunks, pages):
    jsonschema.validate(raw, CANDIDATE)
    require(raw["task_type"] == packet["task_type"], "Task differs from assigned task")
    ids = raw["evidence_ids"]
    require(ids and len(ids) == len(set(ids)) and set(ids) <= set(packet["evidence_ids"]), "Invalid evidence IDs")
    for eid in ids:
        chunk = chunks[eid]
        require(chunk["paper_id"] == paper["paper_id"] and chunk["split"] == "train"
                and chunk["document_id"] == paper["document_id"], "Cross-paper or split reference")
        validate_chunk(chunk, pages)
    labels={e["label"]:e["evidence_id"] for e in packet["evidence"] if e["evidence_id"] in ids}
    require(set(labels.values())==set(ids), "Missing packet evidence labels")
    cited=set(re.findall(r"\[(E\d+)\]",raw["output"]))
    require(cited<=set(labels), "Answer cites a missing evidence label")
    require(raw["claims"], "No auditable claims")
    if packet.get("candidate_policy")=="insufficient_evidence":
        require(all(c["kind"]=="insufficient_evidence" for c in raw["claims"]), "Insufficient-evidence task answered as fact")
    if any(c["kind"] in {"source_fact","derived"} for c in raw["claims"]):
        require(cited, "Factual answer lacks evidence labels")
    for claim in raw["claims"]:
        require(claim["text"] in raw["output"], "Claim is not an output substring")
        if claim["kind"] in {"source_fact", "derived"}:
            require(claim["support"], "Fact or derivation lacks support")
        for support in claim["support"]:
            require(support["evidence_id"] in ids and support["quote"] in chunks[support["evidence_id"]]["text"],
                    "Claim quote does not match evidence")
        if claim["kind"] == "proposal":
            require(any(word in claim["text"].lower() for word in ("建议", "假设", "propos", "suggest", "hypothes")),
                    "Proposal is not labelled")
    return {**raw, "sample_id": digest([packet["packet_id"], raw["local_id"]]), "revision": 0,
            "paper_id": paper["paper_id"], "paper_group_id": paper["paper_group_id"],
            "document_id": paper["document_id"], "research_area": paper["research_area"], "split": "train",
            "input": render_input(paper, chunks, ids, labels), "packet_id": packet["packet_id"], "generation_round": packet.get("round",0), "difficulty": "unrated",
            "source_segments": [s for eid in ids for s in chunks[eid]["source_segments"]],
            "evidence_label_map": labels}


def parse_candidates(text, packet, paper, chunks, pages):
    data = strict_json(text)
    require(isinstance(data, dict) and set(data) == {"candidates", "skipped_slots"}, "Invalid generation envelope")
    require(isinstance(data["candidates"], list) and isinstance(data["skipped_slots"], list), "Invalid candidate arrays")
    require(len(data["candidates"]) <= packet["requested"], "Too many candidates")
    local_ids = [r.get("local_id") for r in data["candidates"] if isinstance(r, dict)]
    require(len(local_ids) == len(data["candidates"]) and len(set(local_ids)) == len(local_ids),
            "Unknown or duplicate candidate ID")
    valid, invalid = [], []
    for raw in data["candidates"]:
        try:
            valid.append(candidate_from_model(raw, packet, paper, chunks, pages))
        except (ValueError, KeyError, TypeError, jsonschema.ValidationError) as exc:
            invalid.append({"paper_id": paper["paper_id"], "packet_id": packet["packet_id"], "generation_round": packet.get("round",0), "difficulty": "unrated",
                            "raw": raw, "status": "REJECT", "reason": str(exc)})
    return valid, invalid, data["skipped_slots"]


def cell_number(value):
    require(bool(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)%?", value.strip())), "Ambiguous numeric cell")
    return Decimal(value.strip().removesuffix("%"))


# Match named entities and references, excluding bare quantities with unit suffixes.
_NUMBERED_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:"
    r"(?:Fig(?:ure)?\.?|Table)\s*\d+[a-z]?|(?:图|表)\s*\d+[a-z]?|"
    r"(?:RTX|GTX|Tesla|NVIDIA)\s+\d+[A-Za-z]*|"
    r"[236]D|[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)*"
    r")(?![A-Za-z0-9_]|[.-][A-Za-z0-9])",
    re.IGNORECASE,
)


def numeric_answer_text(output, source):
    text = re.sub(r"\[E\d+\]", "", output)
    if not source:
        return text
    # MinerU sometimes inserts a space after the hyphen in an identifier.
    # Only join alphabetic suffixes, keeping numeric ranges and values intact.
    joined = re.sub(r"(?<=[A-Za-z0-9])-[ \t]+(?=[A-Za-z]\b)", "-", source)
    source_names = {"".join(m.group().casefold().split())
                    for m in _NUMBERED_IDENTIFIER.finditer(joined) if re.search(r"\d", m.group())}

    def mask(match):
        term = match.group()
        return " " * len(term) if "".join(term.casefold().split()) in source_names else term

    return _NUMBERED_IDENTIFIER.sub(mask, text)


def numeric_check(sample, tables):
    errors, calculations = [], []
    without_labels = numeric_answer_text(sample["output"], sample.get("input", ""))
    if sample["task_type"] == "result_analysis" and re.search(r"\d", without_labels) and not sample["numeric_checks"]:
        errors.append("Numeric result analysis has no cell-level checks")
    for check in sample["numeric_checks"]:
        try:
            refs = check["operands"]
            count = 1 if check["operation"] == "identity" else 2
            require(len(refs) == count, "Wrong operand count")
            resolved, values = [], []
            for ref in refs:
                table = tables[ref["table_id"]]
                require(table["paper_id"] == sample["paper_id"] and table["chunk_id"] in sample["evidence_ids"],
                        "Numeric source belongs to other evidence")
                require(type(ref["row"]) is int and type(ref["column"]) is int
                        and 0 <= ref["row"] < len(table["rows"]) and 0 <= ref["column"] < len(table["header"]),
                        "Numeric row/column out of range")
                value = table["rows"][ref["row"]][ref["column"]]
                values.append(cell_number(value))
                resolved.append({"table_id": table["table_id"], "header": table["header"][ref["column"]],
                                 "row_name": table["rows"][ref["row"]][0], "raw_value": value})
            if count == 2:
                require(resolved[0]["header"] == resolved[1]["header"], "Cannot compare different metrics")
                require(refs[0]["table_id"] == refs[1]["table_id"], "Cross-table comparison requires manual verification")
                if check["operation"] == "percentage_points":
                    require(all(x["raw_value"].strip().endswith("%") for x in resolved),
                            "Percentage points need percentage cells")
                require(check["condition"].strip(), "Missing experimental condition")
            a = values[0]
            b = values[-1]
            result = {"identity": lambda: a, "difference": lambda: b-a,
                      "percentage_points": lambda: b-a, "relative_percent": lambda: (b-a)/a*100,
                      "ratio": lambda: b/a}[check["operation"]]()
            if check["operation"]=="percentage_points":
                require(check["unit"] in {"percentage_points","百分点"}, "Wrong percentage-point unit")
            if check["operation"]=="relative_percent":
                require(check["unit"] in {"%","percent","percentage","百分比"}, "Wrong relative-percent unit")
            if check["operation"]=="ratio":
                require(check["unit"] in {"ratio","x","倍"}, "Wrong ratio unit")
            expected = cell_number(check["result"])
            # Tolerance follows the stated rounded result precision.
            precision = len(check["result"].removesuffix("%").partition(".")[2])
            tolerance = Decimal("0.5") * Decimal(10) ** -precision
            require(abs(expected - result) <= tolerance, "Calculation differs from cited table")
            require(check["answer_span"] in sample["output"] and check["result"] in check["answer_span"],
                    "Calculated result does not appear in answer")
            calculations.append({**check, "resolved_cells": resolved, "computed": str(result),
                                 "improved": (b>a if check["metric_direction"]=="higher" else b<a) if count==2 else None})
        except (ValueError, KeyError, TypeError, InvalidOperation, ZeroDivisionError, IndexError) as exc:
            errors.append(str(exc))
    if sample["task_type"]=="result_analysis" and sample["numeric_checks"]:
        allowed=set()
        for check in sample["numeric_checks"]:
            try:
                allowed.add(cell_number(check["result"]))
            except (ValueError,InvalidOperation):
                pass
            for ref in check["operands"]:
                table=tables.get(ref["table_id"],{})
                if table.get("paper_id")==sample["paper_id"]:
                    for row in table.get("rows",[]):
                        for cell in row:
                            for value in re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)",cell):
                                allowed.add(Decimal(value))
        mentioned={Decimal(v) for v in re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)",without_labels)}
        if not mentioned<=allowed:
            errors.append("Answer contains numbers absent from cited cells or checked calculations")
    return errors, calculations


def merge_reviews(text, samples):
    ids = {s["sample_id"] for s in samples}
    try:
        data = strict_json(text)
        jsonschema.validate(data, REVIEW_SCHEMA)
        seen = [r["sample_id"] for r in data["reviews"]]
        require(len(seen) == len(set(seen)) and set(seen) <= ids, "Unknown or duplicate review ID")
        lookup = {r["sample_id"]: r for r in data["reviews"]}
    except (ValueError, TypeError, jsonschema.ValidationError):
        lookup = {}
    result = []
    for sample in samples:
        review = lookup.get(sample["sample_id"])
        status, reason = "REVIEW", "Missing or invalid review"
        if review:
            states = [review[d] for d in DIMENSIONS]
            reason = review["reason"]
            if all(v == "PASS" for v in states):
                status = "AUTO_PASS"
            elif reason.strip():
                status = "REVIEW" if "UNCERTAIN" in states and "FAIL" not in states else (
                    "REPAIRABLE" if review["repairable"] and review["grounded"] != "FAIL" else "REJECT")
        result.append({**sample, "auto_status": status, "review": review, "review_reason": reason})
    return result


def exact_key(sample):
    return digest({k: re.sub(r"\s+", " ", sample[k]).strip() for k in ("instruction", "input", "output")})


def deduplicate(samples, vectors=None, threshold=None):
    """Batched NumPy similarities avoid a Python loop over every embedding coordinate."""
    import numpy as np
    kept, audit, hashes = [], [], {}
    ordered=sorted(samples,key=lambda x:x["sample_id"])
    matrix=None
    indices={}
    if vectors is not None:
        require(threshold is not None and 0 < threshold <= 1, "Semantic threshold must be calibrated")
        matrix=np.asarray([vectors[s["sample_id"]] for s in ordered],dtype=float)
        require(matrix.ndim==2 and matrix.shape[1]>0 and np.isfinite(matrix).all(),"Invalid/nonfinite embeddings")
        norms=np.linalg.norm(matrix,axis=1)
        require((norms>0).all(),"Zero embedding")
        matrix=matrix/norms[:,None]
    for index,sample in enumerate(ordered):
        key=exact_key(sample)
        duplicate=hashes.get(key)
        similarity=None
        prior=indices.get(sample["task_type"],[])
        if not duplicate and matrix is not None and prior:
            scores=matrix[prior] @ matrix[index]
            best=int(np.argmax(scores))
            if scores[best]>=threshold:
                duplicate=ordered[prior[best]]["sample_id"]
                similarity=float(scores[best])
        if duplicate:
            audit.append({**sample,"status":"DUPLICATE","duplicate_of":duplicate,"similarity":similarity})
        else:
            hashes[key]=sample["sample_id"]
            kept.append(sample)
            indices.setdefault(sample["task_type"],[]).append(index)
    return kept,audit
