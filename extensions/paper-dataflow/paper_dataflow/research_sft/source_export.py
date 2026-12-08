"""Compact question/answer records linked to original paper evidence."""
from .common import require
from .training import training_record

def source_record(sample, paper, chunks):
    require(sample["paper_id"] == paper["paper_id"]
            and sample["document_id"] == paper["document_id"], "Source paper mismatch")
    evidence=[chunks[eid] for eid in sample["evidence_ids"]]
    require(evidence and all(c["paper_id"] == paper["paper_id"]
                            and c["document_id"] == paper["document_id"] for c in evidence),
            "Source evidence mismatch")
    source={"paper_id":paper["paper_id"],"title":paper["title"],
            "document_id":paper["document_id"],
            "pages":sorted({p for c in evidence for p in c["page_numbers"]}),
            "chunk_ids":list(dict.fromkeys(sample["evidence_ids"]))}
    if paper.get("source_url"):
        source["url"]=paper["source_url"]
    return {**training_record(sample),"source":source}
