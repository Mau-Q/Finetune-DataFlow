"""Reuse the project's MinerU 4 and structural chunking operators, preserving source spans."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from dataflow.utils.storage import FileStorage
from paper_dataflow.operators.paper.generate.preparation import MinerU4PDFParser, MinerU4PageExtractor
from paper_dataflow.operators.paper.generate.structured_chunking import PaperStructuredChunker
from .common import digest, file_hash, read_json, read_jsonl, require, write_json, write_jsonl

SECTION_ALIASES = {
    "abstract": ("abstract", "摘要"),
    "methods": ("method", "approach", "architecture", "方法"),
    "experimental_setup": ("setup", "dataset", "metric", "implementation", "设置", "数据集"),
    "ablation": ("ablation", "消融"),
    "results": ("result", "evaluation", "结果"),
    "limitations": ("limitation", "局限"),
    "introduction": ("introduction", "引言"),
}


def section_name(title):
    heading = re.sub(r"^[\d.\s]+", "", title.lower()).strip(" :：.")
    if heading in {"references", "bibliography", "参考文献", "acknowledgments", "acknowledgements", "致谢"}:
        return "non_content"
    for section, words in SECTION_ALIASES.items():
        if any(word in title.lower() for word in words):
            return section
    return "unknown"


def validate_chunk(chunk, pages):
    require(chunk["text"].strip() and chunk["split"] == "train", "Ineligible or heldout chunk")
    segments = chunk["source_segments"]
    require(bool(segments), "No provenance segments")
    cursor=0
    for seg in sorted(segments, key=lambda s:s["chunk_char_start"]):
        require(seg["chunk_char_start"]>=cursor and not chunk["text"][cursor:seg["chunk_char_start"]].strip(), "Unmapped evidence text")
        page = pages[(chunk["document_id"], seg["page_number"])]
        a, b, c, d = (seg[k] for k in ("char_start", "char_end", "chunk_char_start", "chunk_char_end"))
        require(all(type(x) is int for x in (a,b,c,d)) and 0 <= a < b <= len(page["text"])
                and 0 <= c < d <= len(chunk["text"]), "Invalid provenance offsets")
        require(page["text"][a:b] == chunk["text"][c:d], "Evidence does not match original page")
        cursor=d
    require(not chunk["text"][cursor:].strip(), "Unmapped evidence text")
    require(sorted({s["page_number"] for s in segments}) == chunk["page_numbers"], "Page list mismatch")
    return True


def extract_tables(chunk):
    """Index simple Markdown tables only; ambiguous/merged/HTML tables remain review-only."""
    tables = []
    lines = chunk["text"].splitlines()
    for index in range(len(lines) - 1):
        if "|" not in lines[index] or not re.fullmatch(r"[\s|:\-]+", lines[index + 1]):
            continue
        header = [x.strip() for x in lines[index].strip().strip("|").split("|")]
        rows = []
        for line in lines[index + 2:]:
            if "|" not in line:
                break
            cells = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(cells) != len(header):
                rows = []
                break
            rows.append(cells)
        if rows and len(header) > 1 and len(set(header)) == len(header):
            tables.append({"table_id": digest([chunk["chunk_id"], index]), "chunk_id": chunk["chunk_id"],
                           "paper_id": chunk["paper_id"], "header": header, "rows": rows,
                           "source_segments": chunk["source_segments"], "status": "TEXT_EXTRACTED"})
    return tables


def adapt_chunks(rows, pages):
    page_map = {(p["document_id"], p["page_number"]): p for p in pages}
    chunks, tables = [], []
    for row in rows:
        meta = row["chunk_metadata"]
        chunk = {k: row[k] for k in ("paper_id", "paper_group_id", "document_id", "split", "title", "research_area")}
        chunk.update(chunk_id=meta["chunk_id"], text=row["raw_chunk"],
                     section=section_name(meta.get("section_title", "")), section_title=meta.get("section_title", ""),
                     page_numbers=meta["page_numbers"], source_segments=meta["source_segments"],
                     token_count=meta["token_count"], flags=meta["flags"], eligible_for_qa=meta["eligible_for_qa"])
        validate_chunk(chunk, page_map)
        chunks.append(chunk)
        tables.extend(extract_tables(chunk))
    return chunks, tables


def prepare_one(paper, config, root):
    directory = root / "parsing" / paper["paper_id"]
    cache = directory / "complete.json"
    key = digest([paper["document_id"], config["tokenizer_path"], config["chunk_tokens"],
                  config["mineru_script"], file_hash(config["mineru_script"]),
                  file_hash(Path(__file__).parent.parent / "operators/paper/generate/preparation.py"),
                  file_hash(Path(__file__).parent.parent / "operators/paper/generate/structured_chunking.py")])
    if cache.exists():
        manifest = read_json(cache)
        require(manifest["key"] == key, "Parser configuration changed; start a new run")
        for name, expected in manifest["files"].items():
            require(file_hash(directory / name) == expected, "Cached evidence was changed")
        return read_jsonl(directory / "pages.jsonl"), read_jsonl(directory / "chunks.jsonl"), read_jsonl(directory / "tables.jsonl")
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "input.jsonl"
    write_jsonl(source, [paper])
    storage = FileStorage(first_entry_file_name=str(source), cache_path=str(directory / "steps"), cache_type="jsonl")
    parser = MinerU4PDFParser(config["mineru_script"], str(directory / "raw"), timeout_seconds=config["parse_timeout"])
    parser.run(storage.step(), input_key="source_path", output_key="parsed_document")
    extractor = MinerU4PageExtractor()
    extractor.run(storage.step(), input_key="parsed_document", output_key="source_page")
    # The next step reads the previous extractor output; persist pages before chunk expansion.
    page_storage = storage.step()
    page_rows = page_storage.read("dataframe").to_dict("records")
    pages = [row["source_page"] for row in page_rows]
    chunker = PaperStructuredChunker(config["tokenizer_path"], chunk_size=config["chunk_tokens"])
    chunker.run(page_storage, input_key="source_page", output_key="raw_chunk", output_meta_key="chunk_metadata")
    chunk_rows = storage.step().read("dataframe").to_dict("records")
    chunks, tables = adapt_chunks(chunk_rows, pages)
    write_jsonl(directory / "pages.jsonl", pages)
    write_jsonl(directory / "chunks.jsonl", chunks)
    write_jsonl(directory / "tables.jsonl", tables)
    parsed = page_rows[0]["parsed_document"]
    # Keep original parser archive/snapshot hashes in the cache manifest as well.
    files = {name: file_hash(directory / name) for name in ("pages.jsonl", "chunks.jsonl", "tables.jsonl")}
    write_json(directory / "parsed.json", parsed)
    write_json(cache, {"key": key, "files": files, "parsed": parsed})
    return pages, chunks, tables


def prepare(papers, config, root, demo_pages=None, demo_chunks=None):
    pages, chunks, tables, failures = [], [], [], []
    previous_pages, previous_chunks, previous_tables = [], [], []
    if config["mode"]=="live" and (root/"evidence_manifest.json").exists():
        integrity=read_json(root/"evidence_manifest.json")
        for name, expected in integrity["files"].items():
            require(file_hash(root/name)==expected,"Existing prepared evidence was modified")
        previous_pages=read_jsonl(root/"pages.jsonl")
        previous_chunks=read_jsonl(root/"chunks.jsonl")
        previous_tables=read_jsonl(root/"tables.jsonl")
    for paper_index, paper in enumerate(papers):
        if paper["split"] != "train":
            continue
        require(file_hash(paper["source_path"]) == paper["document_id"], "PDF changed after manifest freeze")
        try:
            if config["mode"] == "demo":
                p = [x for x in demo_pages if x["document_id"] == paper["document_id"]]
                c = [x for x in demo_chunks if x["paper_id"] == paper["paper_id"]]
                for chunk in c:
                    validate_chunk(chunk, {(x["document_id"], x["page_number"]): x for x in p})
                t = [table for chunk in c for table in extract_tables(chunk)]
            elif any(c["paper_id"]==paper["paper_id"] for c in previous_chunks):
                p=[x for x in previous_pages if x["document_id"]==paper["document_id"]]
                c=[x for x in previous_chunks if x["paper_id"]==paper["paper_id"]]
                t=[x for x in previous_tables if x["paper_id"]==paper["paper_id"]]
                for chunk in c:
                    validate_chunk(chunk,{(x["document_id"],x["page_number"]):x for x in p})
            elif config.get("parser_backend", "mineru4") == "pymupdf":
                from .cpu_parser import prepare_cpu
                p, c, t = prepare_cpu(paper, config, root)
            else:
                p, c, t = prepare_one(paper, config, root)
            require(bool(c), "No usable chunks")
            pages.extend(p)
            chunks.extend(c)
            tables.extend(t)
        except Exception as exc:
            failures.append({"paper_id": paper["paper_id"], "error": str(exc)})
        print(f"Prepared {paper_index + 1}/{len(papers)}: {paper['paper_id']} ({len(failures)} failures)", flush=True)
    write_jsonl(root / "pages.jsonl", pages)
    write_jsonl(root / "chunks.jsonl", chunks)
    write_jsonl(root / "tables.jsonl", tables)
    write_jsonl(root / "parse_failures.jsonl", failures)
    write_jsonl(root / "paper_index.jsonl", [
        {"paper_id": p["paper_id"], "title": p["title"],
         "sections": {s: [c["chunk_id"] for c in chunks if c["paper_id"] == p["paper_id"] and c["section"] == s]
                      for s in sorted({c["section"] for c in chunks if c["paper_id"] == p["paper_id"]})}}
        for p in papers if p["split"] == "train"])
    return pages, chunks, tables, failures
