"""DataFlow serving with explicit physical-request accounting and a local replay backend."""
from __future__ import annotations

import time
from pathlib import Path

import requests
from dataflow.serving import APILLMServing_request
from dataflow.operators.core_text import FormatStrPromptedGenerator
from dataflow.prompts.core_text import FormatStrPrompt
from dataflow.utils.storage import FileStorage

from .common import canonical, digest, positive, read_json, require, write_jsonl


class BudgetServing(APILLMServing_request):
    """Retains DataFlow's API serving interface without its error-swallowing retry pool."""
    def __init__(self, binding, ledger, role, token_counter, retries=2):
        for name in ("model", "api_url", "api_key_env", "max_output_tokens", "max_input_tokens",
                     "input_price_per_million", "output_price_per_million"):
            require(binding.get(name) is not None, f"Missing {role} serving setting: {name}")
        positive(binding["max_input_tokens"], "max_input_tokens")
        positive(binding["max_output_tokens"], "max_output_tokens")
        require(binding["input_price_per_million"] >= 0 and binding["output_price_per_million"] >= 0,
                "Token prices cannot be negative")
        super().__init__(api_url=binding["api_url"], key_name_of_api_key=binding["api_key_env"],
                         model_name=binding["model"], temperature=binding.get("temperature", 0),
                         max_workers=1, max_retries=1, connect_timeout=10, read_timeout=binding.get("timeout", 120))
        self.binding, self.ledger, self.role = binding, ledger, role
        self.token_counter, self.retries = token_counter, retries

    def generate_from_input(self, user_inputs, system_prompt="", json_schema=None):
        results = []
        for text in user_inputs:
            payload = {"model": self.model_name,
                       "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": text}],
                       "max_tokens": self.binding["max_output_tokens"], "temperature": self.binding.get("temperature", 0)}
            if self.binding.get("thinking") is not None:
                payload["thinking"] = self.binding["thinking"]
            if json_schema is not None:
                mode = self.binding.get("response_format_mode", "json_schema")
                require(mode in {"json_schema", "json_object"}, "Unsupported response format mode")
                if mode == "json_object":
                    payload["response_format"] = {"type": "json_object"}
                    payload["messages"][0]["content"] += (
                        "\nReturn only a JSON object conforming to this JSON schema:\n" + canonical(json_schema))
                else:
                    payload["response_format"] = {"type": "json_schema", "json_schema": {
                        "name": "research_sft", "strict": True, "schema": json_schema}}
            # Includes schema text plus a safety margin; request-tokenizer must match this service.
            estimate = self.token_counter(canonical(payload)) + 128
            require(estimate <= self.binding["max_input_tokens"], "Model request too long; split evidence/review packet")
            reserve_limit = self.binding.get("reserve_input_limit", True)
            require(type(reserve_limit) is bool, "reserve_input_limit must be boolean")
            reserved_input = self.binding["max_input_tokens"] if reserve_limit else estimate
            reservation = ((reserved_input * self.binding["input_price_per_million"]
                            + self.binding["max_output_tokens"] * self.binding["output_price_per_million"]) / 1_000_000)
            reservation = max(reservation, 1e-12)
            base = digest([self.role, self.binding, payload])
            response_text = None
            for attempt in range(self.retries + 1):
                key = f"{base}:{attempt}"
                cached = self.ledger.get(key)
                if cached:
                    if cached["state"] == "DONE":
                        response_text = cached["response"]
                        break
                    if cached["state"] == "RETRYABLE":
                        continue
                    raise RuntimeError(f"Ambiguous request {key}; resolve-request before resuming (never auto-rebill)")
                self.ledger.reserve(key, reservation)
                try:
                    response = self.session.post(self.api_url, headers=self.headers, json=payload, timeout=self.timeout)
                    if response.status_code == 429 or 500 <= response.status_code < 600:
                        with self.ledger.db:
                            self.ledger.db.execute("UPDATE requests SET state='RETRYABLE',error=? WHERE id=?",
                                                   (f"HTTP {response.status_code}", key))
                        if attempt < self.retries:
                            time.sleep(min(2 ** attempt, 4))
                        continue
                    if response.status_code != 200:
                        raise RuntimeError(f"Model API rejected request: HTTP {response.status_code}")
                    data = response.json()
                    require(data["choices"][0].get("finish_reason") != "length", "Model response truncated")
                    response_text = data["choices"][0]["message"]["content"]
                    require(isinstance(response_text, str) and response_text.strip(), "Empty/non-text model response")
                    self.ledger.finish(key, response_text, data.get("usage", {}))
                    break
                except Exception as exc:
                    self.ledger.fail(key, type(exc).__name__ + ": " + str(exc))
                    raise
            require(response_text is not None, "Transient model errors exhausted retries; budget remains reserved")
            results.append(response_text)
        return results


class ReplayServing:
    """No network; maps request-role payload hashes to frozen response fixtures."""
    def __init__(self, response_fn):
        self.response_fn = response_fn

    def generate_from_input(self, user_inputs, system_prompt="", json_schema=None):
        return [self.response_fn(system_prompt, text, json_schema) for text in user_inputs]


def call_operator(root, role, payload, serving, system_prompt, schema):
    key = digest([role, payload, system_prompt, schema])
    directory = Path(root) / "model_steps" / role / key
    input_path = directory / "input.jsonl"
    directory.mkdir(parents=True, exist_ok=True)
    write_jsonl(input_path, [{"material": canonical(payload)}])
    storage = FileStorage(first_entry_file_name=str(input_path), cache_path=str(directory), cache_type="jsonl")
    operator = FormatStrPromptedGenerator(
        llm_serving=serving, system_prompt=system_prompt,
        prompt_template=FormatStrPrompt("{material}"), json_schema=schema)
    operator.run(storage.step(), material="material", output_key="response")
    output = storage.step().read("dataframe")
    require(len(output) == 1 and isinstance(output.iloc[0]["response"], str), "Missing DataFlow model output")
    return output.iloc[0]["response"]
