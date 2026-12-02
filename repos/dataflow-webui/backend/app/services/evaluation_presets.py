"""Install repository-shipped evaluation pipeline presets on first startup."""
import copy
import json
from pathlib import Path

from app.core.config import settings
from app.core.logger_setup import get_logger

logger = get_logger(__name__)
PRESET_DIR = Path(__file__).resolve().parents[1] / "pipeline_presets"


def _resolve_dataset(container, names):
    records = container.dataset_registry.list()
    by_name = {record.get("name"): record for record in records}
    for name in names:
        record = by_name.get(name)
        if record:
            return record.get("id")
    for name in names:
        for record in records:
            if name and name in str(record.get("name") or ""):
                return record.get("id")
    required = {"paper_id", "title", "text", "page_number"}
    for record in records:
        try:
            columns = set(container.dataset_registry.get_columns(record.get("id")) or [])
        except Exception:
            continue
        if required.issubset(columns):
            return record.get("id")
    return None


def _resolve_serving(container, names):
    records = container.serving_registry._get_all()
    for name in names:
        for serving_id, item in records.items():
            if item.get("name") == name:
                return serving_id
    for serving_id, item in records.items():
        if "ollama" in str(item.get("name") or "").lower():
            return serving_id
    return None


def install(container):
    if not PRESET_DIR.is_dir():
        return
    presets = []
    for path in sorted(PRESET_DIR.glob("*.json")):
        try:
            presets.extend(json.loads(path.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning(f"Failed to read pipeline presets {path}: {exc}")
    existing = {item.get("name"): item for item in container.pipeline_registry.list_pipelines()}
    for preset in presets:
        name = preset.get("name")
        if not name:
            continue
        current = existing.get(name)
        if current and not current.get("draft"):
            continue
        dataset_id = _resolve_dataset(container, preset.get("input_dataset_names", []))
        serving_id = _resolve_serving(container, preset.get("serving_names", []))
        missing = []
        if not dataset_id:
            missing.append("输入数据集")
        if not serving_id:
            missing.append("LLM Serving")
        if current and missing:
            continue
        config = copy.deepcopy(preset["config"])
        for operator in config.get("operators", []):
            if operator.get("name") != "FormatStrPromptedGenerator":
                continue
            for param in operator.get("params", {}).get("init", []):
                if param.get("name") == "llm_serving":
                    param["value"] = serving_id or ""
                elif param.get("name") == "checkpoint_path" and isinstance(param.get("value"), str):
                    path = Path(param["value"])
                    if not path.is_absolute():
                        param["value"] = str((Path(settings.BASE_DIR) / path).resolve())
        config["input_dataset"]["id"] = dataset_id or ""
        try:
            if current and current.get("draft"):
                container.pipeline_registry.delete_pipeline(current["id"])
            if missing:
                created = container.pipeline_registry.create_pipeline({
                    "name": name,
                    "tags": list(preset.get("tags", [])) + ["draft"],
                    "missing_resources": missing,
                    "config": config,
                }, draft=True)
                logger.info(f"Installed draft pipeline preset: {name} (missing {', '.join(missing)})")
            else:
                created = container.pipeline_registry.create_pipeline({
                    "name": name,
                    "tags": preset.get("tags", []),
                    "config": config,
                })
                logger.info(f"Installed pipeline preset: {name}")
            existing[name] = created
        except Exception as exc:
            logger.warning(f"Failed to install pipeline preset {name}: {exc}")
