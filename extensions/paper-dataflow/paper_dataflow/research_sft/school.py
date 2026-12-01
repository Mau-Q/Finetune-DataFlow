"""Import the supplied school CSV/manifest without changing tentative splits or original PDFs."""
from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

from .common import file_hash, read_json, require, write_json, write_jsonl

SPLITS = {"训练": "train", "验证": "validation", "测试": "test", "待分配": "reserve"}


def import_school(directory, output, verify_hashes=True):
    import fitz
    directory, output = Path(directory).resolve(strict=True), Path(output).resolve()
    rows = list(csv.DictReader((directory / "论文逐篇划分表.csv").open(encoding="utf-8-sig")))
    manifest = read_json(directory / "file-manifest.json")
    expected = {Path(r["archive_path"]).name: r for r in manifest}
    require(len(expected) == len(manifest), "Manifest contains duplicate filenames")
    papers, failures, hashes = [], [], {}
    for raw in rows:
        relative = Path(raw["压缩包内相对路径"])
        source = (directory / relative).resolve(strict=True)
        require(source.is_relative_to(directory), "Source escapes corpus directory")
        require(source.name in expected, "CSV file absent from supplied manifest")
        item = expected[source.name]
        require(source.stat().st_size == int(item["bytes"]) == int(raw["原文件字节数"]), "PDF size mismatch")
        actual_hash = file_hash(source)
        require(not verify_hashes or actual_hash == item["sha256"], f"PDF hash mismatch: {relative}")
        require(raw["暂定用途"] in SPLITS, "Unknown school split label")
        arxiv = source.stem
        group = re.sub(r"v\d+$", "", arxiv)
        title = ""
        page_count = None
        try:
            with fitz.open(source) as pdf:
                require(not pdf.is_encrypted, "Encrypted PDF")
                page_count = len(pdf)
                metadata_title = (pdf.metadata or {}).get("title", "").strip()
                if metadata_title and metadata_title.lower() not in {"untitled", "unknown", "main"}:
                    title = metadata_title
                if not title and page_count:
                    # Title remains provisional, not a certified semantic classification.
                    lines = [x.strip() for x in pdf[0].get_text("text", sort=True).splitlines() if x.strip()]
                    title = next((x for x in lines[:25] if len(x) > 15 and "arxiv" not in x.lower()), "")
        except Exception as exc:
            failures.append({"file": str(relative), "error": str(exc)})
        title = title or f"arXiv:{arxiv}"
        row = {"paper_id": "arxiv_" + arxiv.replace(".", "_"), "paper_group_id": "arxiv:" + group,
               "document_id": actual_hash, "title": title, "arxiv_id": arxiv, "authors": [],
               "year": int(raw["arXiv首次提交年份"]) if raw["arXiv首次提交年份"] else None,
               "research_area": raw["研究方向_机器预分类"], "source_path": str(source),
               "source_url": "https://arxiv.org/abs/" + arxiv,
               "split": SPLITS[raw["暂定用途"]], "source_server_path": raw["服务器源路径"],
               "review_status": raw["复核状态"], "classification_verified": False,
               "title_verified": False, "page_count": page_count, "relative_path": str(relative)}
        if actual_hash in hashes:
            require(hashes[actual_hash]["split"] == row["split"], "Same PDF appears in different splits")
        hashes[actual_hash] = row
        papers.append(row)
    require(len({p["paper_id"] for p in papers}) == len(papers), "Duplicate CSV paper ID")
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / "papers.catalog.jsonl", papers)
    report = {"source": str(directory), "papers": len(papers), "splits": dict(Counter(p["split"] for p in papers)),
              "bytes": sum(int(r["原文件字节数"]) for r in rows), "pdf_open_failures": failures,
              "hashes_verified": verify_hashes, "unique_pdf_hashes": len(hashes),
              "task_sample_targets": {task: sum(p["split"] == "train" for p in papers) * n for task,n in
                                      [("literature_extract",5),("literature_evidence",5),("experiment_design",3),("result_analysis",2)]},
              "full_plan_train_papers": 1200, "additional_train_papers_needed": max(0,1200-sum(p["split"]=="train" for p in papers)),
              "warning": "Titles, area labels and tentative splits still require content/near-duplicate review."}
    write_json(output / "inventory.json", report)
    return report
