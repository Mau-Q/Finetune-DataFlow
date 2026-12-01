"""Local tokenizers and optional verification against the actual LLaMA-Factory preprocessor."""
from __future__ import annotations

from pathlib import Path

from .common import digest, file_hash, require


def training_record(sample):
    return {k: sample[k] for k in ("instruction", "input", "output")}


def sample_hash(sample):
    return digest({**training_record(sample), "revision": sample["revision"],
                   "evidence_ids": sample["evidence_ids"], "claims": sample["claims"],
                   "numeric_checks": sample["numeric_checks"]})


def tokenizer_fingerprint(directory):
    path = Path(directory).expanduser().resolve(strict=True)
    files = {p.name: file_hash(p) for p in path.iterdir()
             if p.is_file() and (p.suffix in {".json", ".txt", ".model", ".jinja"})}
    require(files, "No local tokenizer assets")
    return digest(files)


class TokenCounter:
    def __init__(self, config):
        self.demo = config["mode"] == "demo"
        self.tokenizer = None
        if self.demo:
            self.fingerprint = "demo-character-counter-not-a-training-tokenizer"
        else:
            from transformers import AutoTokenizer
            self.tokenizer = AutoTokenizer.from_pretrained(config["tokenizer_path"], local_files_only=True,
                                                          trust_remote_code=False)
            require(self.tokenizer.chat_template, "Tokenizer has no chat template")
            self.fingerprint = tokenizer_fingerprint(config["tokenizer_path"])

    def text(self, text):
        return len(text) if self.demo else len(self.tokenizer.encode(text, add_special_tokens=False))

    def sample(self, sample):
        if self.demo:
            return sum(len(sample[k]) for k in ("instruction", "input", "output")) + 32
        user = sample["instruction"] + "\n" + sample["input"]
        ids = self.tokenizer.apply_chat_template(
            [{"role": "user", "content": user}, {"role": "assistant", "content": sample["output"]}],
            tokenize=True, add_generation_prompt=False)
        return len(ids)


def local_embeddings(samples, config):
    require(config.get("embedding_model_path"), "Bind a local embedding model; no automatic download")
    require(config.get("semantic_threshold") is not None and config.get("semantic_calibration_id"),
            "Freeze a calibrated semantic threshold and calibration ID")
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(config["embedding_model_path"], local_files_only=True, trust_remote_code=False)
    vectors = model.encode([s["instruction"] + "\n" + s["output"] for s in samples],
                          normalize_embeddings=True, show_progress_bar=False)
    return {s["sample_id"]: list(map(float, vector)) for s, vector in zip(samples, vectors)}


def validate_factory(samples, config):
    """Use the configured training Python without installing training dependencies in DataFlow."""
    if config["mode"] == "demo":
        return {"status": "DEMO_ONLY", "actual_training_loader_verified": False}
    import subprocess
    import sys
    import tempfile
    from .common import canonical, read_json
    python = config.get("training_python") or sys.executable
    with tempfile.TemporaryDirectory(prefix="research-sft-loader-") as directory:
        output = Path(directory) / "result.json"
        result = subprocess.run(
            [python, str(Path(__file__).with_name("factory_probe.py")), str(output)],
            input=canonical({"config": config, "samples": samples}),
            text=True, capture_output=True, timeout=600)
        if result.returncode != 0:
            raise RuntimeError("Actual training loader verification failed: " + result.stderr[-2000:])
        return read_json(output)
