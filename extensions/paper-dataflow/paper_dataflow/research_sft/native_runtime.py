"""Preflight and lazy budget guard for real, independently editable WebUI LLM nodes."""
from pathlib import Path
import math

from .common import Ledger, digest, load_config, read_json, require, write_json, write_jsonl
from .model import BudgetServing


def job_root(work_dir, cache_path):
    return Path(work_dir).resolve() / digest({"execution_cache": str(Path(cache_path).resolve())})[:20]


def native_options(config):
    return config.get("execution_options", {}).get("research_sft_native")


def preflight(config):
    options = native_options(config)
    if not options:
        return
    model_nodes = [(i, op) for i, op in enumerate(config.get("operators", []))
                   if str(i) in options.get("model_roles", {})]
    if not model_nodes:
        return
    for index, op in model_nodes:
        values = {p["name"]: p.get("value") for p in op["params"]["init"]}
        require(values.get("llm_serving"), f"请显式绑定第{index+1}个节点的模型服务；不会自动使用默认模型。")
    cfg = load_config(options["config_path"])
    require(cfg.get("max_cost") is not None, "请在原生运行配置中设置模型费用上限。")
    # The training tokenizer may be configured at the first loader node, before freezing its run.
    first = {p["name"]: p.get("value") for p in config["operators"][0]["params"]["init"]}
    require(first.get("training_tokenizer_path") or cfg.get("tokenizer_path"),
            "请在论文/证据加载节点设置训练tokenizer路径。")
    for index, op in model_nodes:
        role = options["model_roles"][str(index)]
        budget = cfg.get("native_servings", {}).get(role, {})
        require(budget.get("pricing_confirmed") is True, f"请确认{role}模型的token单价和请求预算。")
        require(budget.get("tokenizer_path"), f"请配置{role}模型对应的本地tokenizer。")
        from .common import positive
        positive(budget.get("max_input_tokens"),role+".max_input_tokens")
        positive(budget.get("max_output_tokens"),role+".max_output_tokens")
        for price in ("input_price_per_million","output_price_per_million"):
            value=budget.get(price)
            require(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0, f"请填写{role}的{price}。")


class NativeBudgetServing:
    """Bind a UI-selected API object to the existing bounded request ledger; no hidden model."""
    def __init__(self, serving, config, index, cache_path):
        self.serving, self.options = serving, native_options(config)
        self.role = self.options["model_roles"][str(index)]
        self.root = job_root(self.options["work_dir"], cache_path)

    def generate_from_input(self, user_inputs, system_prompt="", json_schema=None):
        cfg = load_config(self.root / "runtime-config.json")
        if cfg["mode"] == "demo":
            return self.serving.generate_from_input(user_inputs, system_prompt=system_prompt, json_schema=json_schema)
        budget = cfg["native_servings"][self.role]
        require(budget.get("pricing_confirmed") is True, "Model prices have not been confirmed")
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(budget["tokenizer_path"], local_files_only=True, trust_remote_code=False)
        ledger = Ledger(self.root / "requests.sqlite3", cfg["max_model_requests"], cfg["max_cost"])
        guarded = BudgetServing.__new__(BudgetServing)
        guarded.__dict__ = dict(self.serving.__dict__)
        guarded.binding = {**budget, "model": self.serving.model_name, "api_url": self.serving.api_url,
                           "temperature":self.serving.configs.get("temperature",0)}
        models=read_json(self.root/"model_roles.json") if (self.root/"model_roles.json").exists() else {}
        models[self.role]={"model":self.serving.model_name,"binding_source":"webui","review_source":"llm"}
        write_json(self.root/"model_roles.json",models)
        guarded.role, guarded.ledger = self.role, ledger
        guarded.token_counter = lambda text: len(tokenizer.encode(text, add_special_tokens=False))
        guarded.retries = cfg.get("network_retries", 2)
        try:
            return guarded.generate_from_input(user_inputs, system_prompt, json_schema)
        finally:
            write_jsonl(self.root / "request_ledger.jsonl", ledger.report())
            ledger.close()


def wrap_serving(serving, config, index, cache_path):
    if not native_options(config):
        return serving
    # Preserve the WebUI raw-response recorder around the guarded API call.
    if hasattr(serving, "_serving") and hasattr(serving, "_directory"):
        return type(serving)(NativeBudgetServing(serving._serving, config, index, cache_path), serving._directory)
    return NativeBudgetServing(serving, config, index, cache_path)
