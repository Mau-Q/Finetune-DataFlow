"""Identity normalization, explicit splits and deterministic area-aware selection."""
from __future__ import annotations

import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from .common import digest, file_hash, require


def normalize(value):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value).casefold())


def catalog(rows, seed=42, sizes=None, area_quotas=None):
    require(bool(rows), "Empty catalog")
    papers, seen_ids = [], set()
    aliases = defaultdict(list)
    for raw in rows:
        row = dict(raw)
        require(row.get("paper_id") and row.get("title") and row.get("research_area"), "Missing paper identity/area")
        require(isinstance(row["paper_id"],str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}",row["paper_id"]),
                "paper_id must be a safe filename identifier")
        require(row["paper_id"] not in seen_ids, "Duplicate paper_id")
        seen_ids.add(row["paper_id"])
        path = Path(row["source_path"]).expanduser().resolve(strict=True)
        require(path.suffix.lower() == ".pdf", "Catalog source must be a PDF")
        actual=file_hash(path)
        require(not row.get("document_id") or row["document_id"]==actual,"PDF changed since catalog import")
        row.update(source_path=str(path), document_id=actual)
        arxiv = re.sub(r"v\d+$", "", row.get("arxiv_id", "").removeprefix("https://arxiv.org/abs/"))
        doi = row.get("doi", "").lower().removeprefix("https://doi.org/").strip()
        title = normalize(row["title"])
        authors = tuple(sorted(normalize(a) for a in row.get("authors", [])))
        if not row.get("paper_group_id"):
            require(arxiv or doi or authors, "Provide paper_group_id, arxiv_id, doi, or title+authors")
            row["paper_group_id"] = digest(["arxiv", arxiv] if arxiv else ["doi", doi] if doi else [title, authors])
        for key in (("document", row["document_id"]),):
            aliases[key].append(row["paper_id"])
        if title and authors:
            aliases["title_authors", title, authors].append(row["paper_id"])
        if arxiv:
            aliases["arxiv", arxiv].append(row["paper_id"])
        if doi:
            aliases["doi", doi].append(row["paper_id"])
        aliases["group", row["paper_group_id"]].append(row["paper_id"])
        papers.append(row)

    # Union every known identifier, including a shared file with conflicting user group labels.
    parent = {p["paper_id"]: p["paper_id"] for p in papers}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for values in aliases.values():
        for other in values[1:]:
            parent[find(other)] = find(values[0])
    groups = defaultdict(list)
    for row in papers:
        groups[find(row["paper_id"])].append(row)
    canonical_papers = []
    for group in groups.values():
        splits = {p.get("split") for p in group if p.get("split")}
        require(len(splits) <= 1, "Same paper/version/document occurs across splits")
        require(all(p.get("split") for p in group) or sizes is not None, "Missing split; never defaults to train")
        selected = [p for p in group if p.get("canonical_version")]
        require(len(selected) <= 1, "Multiple canonical versions")
        row = dict(selected[0] if selected else sorted(group, key=lambda x: x["paper_id"])[0])
        row["paper_group_id"] = min(p["paper_group_id"] for p in group)
        row["source_aliases"] = [p["paper_id"] for p in group]
        canonical_papers.append(row)

    if sizes is not None:
        require(not any(p.get("split") for p in papers), "Automatic selection requires an entirely unassigned catalog")
        rng = random.Random(seed)
        pool = sorted(canonical_papers, key=lambda x: x["paper_id"])
        rng.shuffle(pool)
        remaining = list(pool)
        for split in ("validation", "test"):
            count = sizes[split]
            # Round-robin areas yields deterministic coverage in heldout sets.
            buckets = defaultdict(list)
            for p in remaining:
                buckets[p["research_area"]].append(p)
            picked = []
            while len(picked) < count:
                progressed = False
                for area in sorted(buckets):
                    if buckets[area] and len(picked) < count:
                        picked.append(buckets[area].pop())
                        progressed = True
                require(progressed, "Insufficient independent papers for requested splits")
            ids = {p["paper_id"] for p in picked}
            for p in picked:
                p["split"] = split
            remaining = [p for p in remaining if p["paper_id"] not in ids]
        if area_quotas:
            require(sum(area_quotas.values()) == sizes["train"], "Area quotas must sum to train size")
            picked = []
            for area, count in sorted(area_quotas.items()):
                options = [p for p in remaining if p["research_area"] == area]
                require(len(options) >= count, f"Insufficient train papers in {area}")
                picked.extend(options[:count])
        else:
            require(len(remaining) >= sizes["train"], "Insufficient training papers")
            picked = remaining[:sizes["train"]]
        ids = {p["paper_id"] for p in picked}
        for p in remaining:
            p["split"] = "train" if p["paper_id"] in ids else "reserve"
    allowed = {"train", "validation", "test", "reserve", "excluded"}
    require(all(p.get("split") in allowed for p in canonical_papers), "Invalid/missing split")
    if sizes is None and area_quotas:
        counts = Counter(p["research_area"] for p in canonical_papers if p["split"] == "train")
        require(dict(counts) == area_quotas, "Explicit training splits disagree with configured area quotas")
    return sorted(canonical_papers, key=lambda x: x["paper_id"])


def audit_text_overlap(chunks, heldout_chunks=()):
    """Conservative normalized exact-text audit; near-duplicates require corpus review."""
    seen = {}
    for chunk in [*chunks, *heldout_chunks]:
        normalized = normalize(chunk["text"])
        if len(normalized) < 80:
            continue
        key = digest(normalized)
        prior = seen.get(key)
        if prior and prior["split"] != chunk["split"]:
            raise ValueError("Cross-split matching evidence detected")
        seen[key] = chunk
