"""CPU text/table preparation using the existing PyMuPDF installation; no OCR or equation reconstruction."""
from __future__ import annotations

import re
from pathlib import Path

from dataflow.core import OperatorABC
from dataflow.utils.storage import FileStorage
from dataflow.utils.registry import OPERATOR_REGISTRY
import pandas as pd

from .common import digest, file_hash, read_json, read_jsonl, require, write_json, write_jsonl
from .evidence import extract_tables, section_name, validate_chunk

HEADING = re.compile(r"^(?:\d+(?:\.\d+)*[.)]?\s+)?(?:abstract|introduction|related work|method\w*|"
                     r"approach|experimental setup|experiments?|results?|evaluation|ablation\w*|"
                     r"limitations?|conclusion\w*|references|摘要|方法|实验|结论)(?:\s|$)", re.I)


@OPERATOR_REGISTRY.register()
class CPUPaperParser(OperatorABC):
    """A DataFlow operator which expands each PDF into pages with exact extraction spans."""
    def __init__(self, include_tables=True):
        super().__init__()
        self.include_tables = include_tables

    @staticmethod
    def get_desc(lang="zh"):
        return "CPU PDF逐页文本及可识别表格提取；无OCR或公式重建，保留物理页码和来源区间。"

    def run(self, storage, input_key="source_path", output_key="source_page"):
        import fitz
        rows = []
        for raw in storage.read("dataframe").to_dict("records"):
            with fitz.open(raw[input_key]) as pdf:
                require(not pdf.is_encrypted, "Encrypted PDF")
                require(len(pdf) > 0, "Empty PDF")
                for number, page in enumerate(pdf, 1):
                    text, blocks = "", []
                    def add(content, kind, bbox):
                        nonlocal text
                        if not content.strip():
                            return
                        if text:
                            text += "\n"
                        start = len(text)
                        text += content
                        blocks.append({"block_id": f"p{number}-b{len(blocks)}", "type": kind,
                                       "content": content, "bbox": list(bbox),
                                       "char_start": start, "char_end": len(text)})
                    for block in page.get_text("blocks", sort=True):
                        if len(block) >= 7 and block[6] == 0:
                            content = block[4].strip()
                            kind = "heading" if len(content) < 140 and "\n" not in content and HEADING.match(content) else "text"
                            add(content, kind, block[:4])
                    # Text-only PDFs: no OCR, no inference about values appearing only in figures.
                    if self.include_tables and hasattr(page, "find_tables"):
                        try:
                            finder = page.find_tables()
                            for table in finder.tables:
                                extracted = table.extract()
                                if len(extracted) < 2 or not extracted[0]:
                                    continue
                                width = len(extracted[0])
                                if any(len(row) != width or any(c is None for c in row) for row in extracted):
                                    continue
                                escaped = [[str(c).replace("|", "\\|").replace("\n", " ").strip() for c in row]
                                           for row in extracted]
                                if any("\\|" in c for row in escaped for c in row):
                                    continue
                                markdown = "\n".join(["| " + " | ".join(escaped[0]) + " |",
                                                      "| " + " | ".join(["---"] * width) + " |",
                                                      *["| " + " | ".join(row) + " |" for row in escaped[1:]]])
                                add(markdown, "table", table.bbox)
                        except Exception:
                            # Table extraction failure is explicit; plain text is not a certified table.
                            blocks.append({"block_id": f"p{number}-table-error", "type": "table_error",
                                           "content": "", "bbox": [], "char_start": len(text), "char_end": len(text)})
                    source_page = {"document_id": raw["document_id"], "page_number": number,
                                   "text": text, "blocks": blocks, "status": "ready" if text else "empty_page",
                                   "offset_unit": "unicode_codepoint", "bbox_coordinate_system": "pymupdf_points",
                                   "parser": f"pymupdf-{fitz.VersionBind}"}
                    rows.append({**raw, output_key: source_page})
        require(rows, "No PDF pages")
        storage.write(pd.DataFrame(rows))
        return [output_key]


def cpu_chunks(paper, pages, config):
    """Group adjacent blocks into coherent evidence; preserve every discontiguous original span."""
    from bisect import bisect_right
    chunks, section, pending = [], "unknown", []
    byte_limit = config.get("cpu_chunk_bytes", 2400)
    def emit():
        nonlocal pending
        if not pending:
            return
        text="\n".join(item["text"] for item in pending)
        segments,cursor=[],0
        for item in pending:
            segments.append({k:v for k,v in item.items() if k!="text"} |
                            {"chunk_char_start":cursor,"chunk_char_end":cursor+len(item["text"])})
            cursor+=len(item["text"])+1
        flags=["oversize_preserved"] if len(text.encode())>byte_limit else []
        chunk={k:paper[k] for k in ("paper_id","paper_group_id","document_id","split","title","research_area")}
        chunk.update(chunk_id=digest([paper["document_id"],segments,text]),text=text,
            section="tables" if all(x["type"]=="table" for x in pending) else section,
            section_title=section,page_numbers=sorted({x["page_number"] for x in pending}),
            source_segments=segments,token_count=None,budget_unit="utf8_bytes",flags=flags,
            eligible_for_qa=not flags,parser_quality="CPU_TEXT_REQUIRES_SOURCE_REVIEW",
            contains_table=any(x["type"]=="table" for x in pending))
        chunks.append(chunk)
        pending=[]
    for page in pages:
        emit()
        for block in page["blocks"]:
            if not block["content"] or block["type"]=="table_error":
                continue
            if block["type"]=="heading":
                emit()
                section=section_name(block["content"])
                continue
            text=block["content"]
            pieces=[text]
            if block["type"]=="text":
                prefix=[0]
                for char in text:
                    prefix.append(prefix[-1]+len(char.encode()))
                pieces,start=[],0
                while start<len(text):
                    end=max(start+1,bisect_right(prefix,prefix[start]+byte_limit)-1)
                    if end<len(text):
                        boundary=max(text.rfind("\n",start,end),text.rfind(". ",start,end))
                        if boundary>start+(end-start)//2:
                            end=boundary+1
                    pieces.append(text[start:end])
                    start=end
            else:
                emit()
            offset=block["char_start"]
            for piece in pieces:
                if pending and len(("\n".join(x["text"] for x in pending)+"\n"+piece).encode())>byte_limit:
                    emit()
                pending.append({"text":piece,"page_number":page["page_number"],"block_id":block["block_id"],
                                "type":block["type"],"char_start":offset,"char_end":offset+len(piece),"bbox":block["bbox"]})
                offset+=len(piece)
            if block["type"]!="text":
                emit()
    emit()
    return chunks


def prepare_cpu(paper, config, root):
    import fitz
    directory = root / "parsing" / paper["paper_id"]
    key = digest([paper["document_id"], "pymupdf", fitz.VersionBind, config.get("cpu_chunk_bytes",2400),
                  config.get("cpu_tables",True), file_hash(__file__)])
    complete = directory / "complete.json"
    if complete.exists():
        manifest = read_json(complete)
        require(manifest["key"] == key, "CPU parser config changed; use a new run")
        for name, expected in manifest["files"].items():
            require(file_hash(directory / name)==expected, "Cached CPU evidence changed")
        return tuple(read_jsonl(directory/name) for name in ("pages.jsonl","chunks.jsonl","tables.jsonl"))
    directory.mkdir(parents=True,exist_ok=True)
    input_path = directory/"input.jsonl"
    write_jsonl(input_path,[paper])
    storage=FileStorage(first_entry_file_name=str(input_path),cache_path=str(directory/"steps"),cache_type="jsonl")
    CPUPaperParser(config.get("cpu_tables",True)).run(storage.step())
    pages=[r["source_page"] for r in storage.step().read("dataframe").to_dict("records")]
    require(sum(len(p["text"].strip()) for p in pages)>100, "PDF has no usable text; OCR/MinerU required")
    chunks=cpu_chunks(paper,pages,config)
    page_map={(p["document_id"],p["page_number"]):p for p in pages}
    for chunk in chunks:
        validate_chunk(chunk,page_map)
    tables=[t for c in chunks for t in extract_tables(c)]
    for name, rows in zip(("pages.jsonl","chunks.jsonl","tables.jsonl"),(pages,chunks,tables)):
        write_jsonl(directory/name,rows)
    write_json(complete,{"key":key,"files":{name:file_hash(directory/name) for name in ("pages.jsonl","chunks.jsonl","tables.jsonl")}})
    return pages,chunks,tables
