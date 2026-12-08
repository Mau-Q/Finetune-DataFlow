"""Bounded-memory full-text overlap screening across the frozen corpus (not semantic certification)."""
import hashlib
import heapq
import re
from itertools import combinations

from .common import file_hash, read_jsonl, require, write_json


def text_audit(catalog_path, output):
    import fitz
    papers=read_jsonl(catalog_path)
    signatures,failures=[],[]
    for index,paper in enumerate(papers):
        try:
            require(file_hash(paper["source_path"])==paper["document_id"],"PDF changed")
            with fitz.open(paper["source_path"]) as pdf:
                words=[]
                for page in pdf:
                    words.extend(re.findall(r"\w+",page.get_text("text",sort=True).casefold()))
            require(len(words)>=40,"Too little extracted text for overlap audit")
            hashes={int.from_bytes(hashlib.blake2b(" ".join(words[i:i+5]).encode(),digest_size=8).digest(),"big")
                    for i in range(len(words)-4)}
            signature=set(heapq.nsmallest(256,hashes))
            signatures.append({"paper_id":paper["paper_id"],"split":paper["split"],"signature":signature,
                               "text_hash":hashlib.sha256(" ".join(words).encode()).hexdigest()})
        except Exception as exc:
            failures.append({"paper_id":paper["paper_id"],"error":str(exc)})
        if (index+1)%50==0:
            print(f"Text audit: {index+1}/{len(papers)}",flush=True)
    duplicates=[]
    for a,b in combinations(signatures,2):
        common=len(a["signature"] & b["signature"])
        denominator=max(1,min(len(a["signature"]),len(b["signature"])))
        estimate=common/denominator
        if a["text_hash"]==b["text_hash"] or estimate>=0.85:
            duplicates.append({"paper_a":a["paper_id"],"paper_b":b["paper_id"],"split_a":a["split"],"split_b":b["split"],
                               "bottom_k_overlap":estimate,"exact_full_text":a["text_hash"]==b["text_hash"]})
    report={"catalog_sha256":file_hash(catalog_path),"papers_scanned":len(signatures),"failures":failures,
            "suspected_duplicates":duplicates,
            "cross_split_duplicates":[r for r in duplicates if r["split_a"]!=r["split_b"]],
            "scope":"All extracted text, normalized exact hash plus bottom-256 five-word-shingle overlap screening; not semantic proof."}
    write_json(output,report)
    return report
