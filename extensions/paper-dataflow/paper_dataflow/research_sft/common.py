"""Strict serialization, immutable run inputs and recoverable request accounting."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

TASKS = {
    "literature_extract": ("literature", 5, 7),
    "literature_evidence": ("literature", 5, 7),
    "experiment_design": ("experiment", 3, 4),
    "result_analysis": ("experiment", 2, 3),
}
DIMENSIONS = ("grounded", "task_fit", "complete", "scientific_validity", "uncertainty_handling")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def strict_json(value):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def read_json(path):
    return strict_json(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    return [strict_json(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(canonical(row) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive(value, name):
    require(isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0, f"{name} must be positive and finite")
    return value


def load_config(path):
    config = read_json(path)
    require(config.get("kind") == "research_sft_runtime", "Use a runtime config, not the design specification")
    require(config.get("mode") in {"demo", "live"}, "mode must be demo or live")
    require(config.get("template") == "qwen", "Only the explicit qwen training contract is supported")
    for key in ("cutoff_len", "chunk_tokens", "packet_tokens", "max_model_requests"):
        positive(config.get(key), key)
    require(config["chunk_tokens"] <= config["packet_tokens"], "chunk_tokens exceeds packet_tokens")
    require(0 <= config.get("max_replenishment_rounds", 2) <= 2, "At most two replenishment rounds")
    require(1 <= config.get("review_batch_size", 5) <= 5, "review_batch_size must be 1..5")
    for task in TASKS:
        require(task in config["tasks"], f"Missing task {task}")
        settings = config["tasks"][task]
        positive(settings["target"], "task target")
        require(settings["initial"] >= settings["target"], "initial candidates below target")
    for rate in ("pilot_review_rate", "formal_review_rate"):
        require(0 <= config[rate] <= 1, f"Invalid {rate}")
    if config["mode"] == "live" and config.get("max_cost") is not None:
        positive(config["max_cost"], "max_cost")
    for key in ("cutoff_len", "chunk_tokens", "packet_tokens", "max_model_requests"):
        require(type(config[key]) is int, f"{key} must be an integer")
    for settings in config["tasks"].values():
        require(type(settings["target"]) is int and type(settings["initial"]) is int, "Task counts must be integers")
    require(config.get("parser_backend", "mineru4") in {"mineru4", "pymupdf"}, "Unknown parser backend")
    config["_config_path"] = str(Path(path).resolve())
    return config


@contextmanager
def run_lock(root):
    """OS lock releases on process exit, including crashes; no stale-lock deletion."""
    import fcntl
    path = Path(root) / ".run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another process is operating on this run") from exc
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


class Ledger:
    """Reserve budget before each physical attempt; never silently replay an ambiguous attempt."""
    def __init__(self, path, max_requests, max_cost):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.max_requests = max_requests
        self.max_cost = max_cost
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests(
            id TEXT PRIMARY KEY, state TEXT NOT NULL, reserved REAL NOT NULL,
            response TEXT, usage TEXT, error TEXT)""")
        self.db.commit()

    def get(self, key):
        row = self.db.execute("SELECT * FROM requests WHERE id=?", (key,)).fetchone()
        return dict(row) if row else None

    def reserve(self, key, cost):
        positive(cost, "reservation")
        with self.db:
            row = self.get(key)
            if row:
                raise RuntimeError(f"Request already exists: {key} ({row['state']}); resolve it explicitly")
            count, reserved = self.db.execute("SELECT COUNT(*), COALESCE(SUM(reserved),0) FROM requests").fetchone()
            if count >= self.max_requests or reserved + cost > self.max_cost + 1e-12:
                raise RuntimeError("Model request or conservative cost budget exhausted")
            self.db.execute("INSERT INTO requests(id,state,reserved) VALUES(?,?,?)",
                            (key, "IN_FLIGHT", cost))

    def finish(self, key, response, usage=None):
        require(isinstance(response, str) and bool(response.strip()), "Empty model response")
        with self.db:
            self.db.execute("UPDATE requests SET state='DONE',response=?,usage=?,error=NULL WHERE id=?",
                            (response, canonical(usage or {}), key))

    def authorize_retry(self,key,reason):
        require(isinstance(reason,str) and reason.strip(),"Explicit retry needs a reason")
        row=self.get(key)
        require(row and row["state"] in {"IN_FLIGHT","AMBIGUOUS"},"Request is not unresolved")
        with self.db:
            self.db.execute("UPDATE requests SET state='RETRYABLE',error=? WHERE id=?",
                            ("Explicit retry: "+reason,key))

    def fail(self, key, error):
        with self.db:
            self.db.execute("UPDATE requests SET state='AMBIGUOUS',error=? WHERE id=?",
                            (str(error), key))

    def report(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM requests ORDER BY rowid")]

    def close(self):
        self.db.close()
