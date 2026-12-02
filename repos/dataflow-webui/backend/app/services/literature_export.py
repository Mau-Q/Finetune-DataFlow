import json
import re
from pathlib import Path

PATTERN = re.compile(r"\[(E\d+)\s*[|｜]\s*[^|｜\n]+\s*[|｜]\s*(PDF第\d+页)\]")


def target_input(value):
    return PATTERN.sub(r"[\1｜unknown｜\2]", str(value or ""))


def export_literature_train(frame, task_id):
    base = Path(__file__).resolve().parents[2] / "data" / "library" / "exports"
    base.mkdir(parents=True, exist_ok=True)
    records = []
    for _, row in frame.iterrows():
        instruction = str(row.get("instruction") or "").strip()
        input_text = target_input(row.get("input") or row.get("evidence_block"))
        output = str(row.get("output") or "").strip()
        if instruction and input_text and output:
            records.append({
                "instruction": instruction,
                "input": input_text,
                "output": output,
            })
    payload = json.dumps(records, ensure_ascii=False, indent=2)
    task_path = base / f"literature_train_{task_id}.json"
    task_path.write_text(payload, encoding="utf-8")
    latest = base / "literature_train.json"
    latest.write_text(payload, encoding="utf-8")
    return task_path, latest, len(records)
