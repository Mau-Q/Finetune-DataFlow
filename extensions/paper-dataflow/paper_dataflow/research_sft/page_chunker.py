"""Turn parsed pages into provenance-preserving evidence chunks (no PDF parsing here)."""
from __future__ import annotations

from bisect import bisect_right

from .common import digest


def page_chunks(paper, pages, config):
    """Group adjacent blocks into coherent evidence; preserve every discontiguous original span."""
    from .evidence import section_name

    chunks, section, pending = [], "unknown", []
    byte_limit = config.get("chunk_bytes", 1536)

    def emit():
        nonlocal pending
        if not pending:
            return
        text = "\n".join(item["text"] for item in pending)
        segments, cursor = [], 0
        for item in pending:
            segments.append({k: v for k, v in item.items() if k != "text"} |
                            {"chunk_char_start": cursor, "chunk_char_end": cursor + len(item["text"])})
            cursor += len(item["text"]) + 1
        flags = ["oversize_preserved"] if len(text.encode()) > byte_limit else []
        if section == "non_content" or any(x["type"] in {"ref_text", "header", "footer", "page_number", "page_footnote", "image", "chart"} for x in pending):
            flags.append("non_content_section")
        chunk = {k: paper[k] for k in ("paper_id", "paper_group_id", "document_id", "split", "title", "research_area")}
        chunk.update(chunk_id=digest([paper["document_id"], segments, text]), text=text,
                     section="tables" if all(x["type"] == "table" for x in pending) else section,
                     section_title=section, page_numbers=sorted({x["page_number"] for x in pending}),
                     source_segments=segments, token_count=None, budget_unit="utf8_bytes", flags=flags,
                     eligible_for_qa=not flags, parser_quality="PARSED_TEXT_REQUIRES_SOURCE_REVIEW",
                     contains_table=any(x["type"] == "table" for x in pending))
        chunks.append(chunk)
        pending = []

    for page in pages:
        emit()
        for block in page["blocks"]:
            if not block["content"] or block["type"] == "table_error":
                continue
            if block["type"] in {"heading", "title", "paragraph_title", "doc_title"}:
                emit()
                section = section_name(block["content"])
                continue
            text = block["content"]
            pieces = [text]
            if block["type"] == "text":
                prefix = [0]
                for char in text:
                    prefix.append(prefix[-1] + len(char.encode()))
                pieces, start = [], 0
                while start < len(text):
                    end = max(start + 1, bisect_right(prefix, prefix[start] + byte_limit) - 1)
                    if end < len(text):
                        boundary = max(text.rfind("\n", start, end), text.rfind(". ", start, end))
                        if boundary > start + (end - start) // 2:
                            end = boundary + 1
                    pieces.append(text[start:end])
                    start = end
            else:
                emit()
            offset = block["char_start"]
            for piece in pieces:
                if pending and len(("\n".join(x["text"] for x in pending) + "\n" + piece).encode()) > byte_limit:
                    emit()
                pending.append({"text": piece, "page_number": page["page_number"], "block_id": block["block_id"],
                                "type": block["type"], "char_start": offset, "char_end": offset + len(piece),
                                "bbox": block["bbox"]})
                offset += len(piece)
            if block["type"] != "text":
                emit()
    emit()
    return chunks
