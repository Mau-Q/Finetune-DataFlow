import hashlib
import inspect
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Union

from dataflow import get_logger
from dataflow.core import LLMServingABC, OperatorABC
from dataflow.core.prompt import DIYPromptABC, PromptABC, prompt_restrict
from dataflow.prompts.core_text import FormatStrPrompt
from dataflow.utils.registry import OPERATOR_REGISTRY
from dataflow.utils.storage import DataFlowStorage


@prompt_restrict(
    FormatStrPrompt,
)
@OPERATOR_REGISTRY.register()
class FormatStrPromptedGenerator(OperatorABC):
    def __init__(
            self,
            llm_serving: LLMServingABC,
            system_prompt: str =  "You are a helpful agent.",
            prompt_template: Union[FormatStrPrompt, DIYPromptABC] = FormatStrPrompt,
            json_schema: dict = None,
            checkpoint_path: str = None,
            checkpoint_key: str = "chunk_id",
            checkpoint_batch_size: int = 10,
        ):
        self.logger = get_logger()
        self.llm_serving = llm_serving
        self.system_prompt = system_prompt
        self.prompt_template = prompt_template
        self.json_schema = json_schema
        self.checkpoint_path = Path(checkpoint_path).expanduser() if checkpoint_path else None
        self.checkpoint_key = [part.strip() for part in str(checkpoint_key or "chunk_id").split(",") if part.strip()]
        self.checkpoint_batch_size = max(1, int(checkpoint_batch_size or 10))
        if prompt_template is None:
            raise ValueError("prompt_template cannot be None")

    def _row_key(self, row, index):
        values = []
        for key in self.checkpoint_key:
            if key in row.index:
                values.append(str(row[key]))
            else:
                values.append(f"__row_{index}")
        return json.dumps(values, ensure_ascii=False)

    def _load_checkpoint(self):
        if self.checkpoint_path is None or not self.checkpoint_path.is_file():
            return {}
        records = {}
        with self.checkpoint_path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("key"):
                    records[record["key"]] = record
        return records

    def _append_checkpoint(self, records):
        if self.checkpoint_path is None or not records:
            return
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        with self.checkpoint_path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def run(
            self,
            storage: DataFlowStorage,
            output_key: str = "generated_content",
            **input_keys: Any
        ):
        self.storage: DataFlowStorage = storage
        self.output_key = output_key
        self.logger.info("Running PromptTemplatedGenerator...")
        self.input_keys = input_keys
        need_fields = set(input_keys.keys())
        dataframe = storage.read('dataframe')
        self.logger.info(f"Loading, number of rows: {len(dataframe)}")
        cached = self._load_checkpoint()
        cache_hits = 0
        pending = {}
        row_keys = []
        row_prompt_hashes = []

        for idx, row in dataframe.iterrows():
            key_dict = {}
            for key in need_fields:
                key_dict[key] = row[input_keys[key]]
            prompt_text = self.prompt_template.build_prompt(need_fields, **key_dict)
            key = self._row_key(row, idx)
            digest = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
            row_keys.append(key)
            row_prompt_hashes.append(digest)
            record = cached.get(key)
            if record and record.get("prompt_sha256") == digest and record.get("value") is not None:
                cache_hits += 1
            elif key not in pending:
                pending[key] = (prompt_text, digest)

        self.logger.info(f"Checkpoint: {cache_hits} cached, {len(pending)} pending")
        try:
            supports_progress = "progress_total" in inspect.signature(self.llm_serving.generate_from_input).parameters
        except (TypeError, ValueError):
            supports_progress = False
        if pending:
            items = list(pending.items())
            batch_size = self.checkpoint_batch_size
            for start in range(0, len(items), batch_size):
                batch = items[start:start + batch_size]
                llm_inputs = [value[0] for _, value in batch]
                kwargs = dict(user_inputs=llm_inputs, system_prompt=self.system_prompt, json_schema=self.json_schema)
                if supports_progress:
                    kwargs.update(progress_total=len(items), progress_initial=start)
                generated_outputs = self.llm_serving.generate_from_input(**kwargs)
                if not isinstance(generated_outputs, (list, tuple)):
                    generated_outputs = []
                new_records = []
                for (key, (_, digest)), value in zip(batch, generated_outputs):
                    if value is None:
                        continue
                    cached[key] = {"key": key, "prompt_sha256": digest, "value": value}
                    new_records.append({
                        "key": key,
                        "prompt_sha256": digest,
                        "value": value,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    })
                self._append_checkpoint(new_records)
                self.logger.info(f"Checkpoint flushed {len(new_records)} rows ({start + len(batch)}/{len(items)})")

        outputs = []
        for key, digest in zip(row_keys, row_prompt_hashes):
            record = cached.get(key)
            if record and record.get("prompt_sha256") == digest:
                outputs.append(record.get("value"))
            else:
                outputs.append(None)

        dataframe[self.output_key] = outputs
        output_file = self.storage.write(dataframe)
        return output_key

    @staticmethod
    def get_desc(lang: str = "zh"):
        if lang == "zh":
            return (
                "基于模板化提示词（Prompt Template）生成内容的算子。"
                "该算子使用用户定义的提示模板（StrFormatPrompt 或 DIYPrompt），"
                "结合输入数据中的字段自动构造完整提示词并调用大语言模型生成结果。\n\n"
                "输入参数：\n"
                "- llm_serving：LLM服务对象，需实现LLMServingABC接口，用于执行文本生成任务\n"
                "- prompt_template：提示词模板对象（StrFormatPrompt 或 DIYPromptABC），用于定义提示结构\n"
                "- input_keys：输入字段映射字典，用于将DataFrame中的列名映射到模板字段\n"
                "- output_key：输出生成内容字段名，默认为'generated_content'\n"
                "- checkpoint_path：行级检查点 JSONL 路径；相同 key 和 prompt 的成功结果会直接复用\n"
                "- checkpoint_key：检查点键字段，多个字段用逗号分隔，默认 chunk_id\n\n"
                "输出参数：\n"
                "- 包含生成结果的新DataFrame\n"
                "- 返回输出字段名，以便后续算子引用\n\n"
                "使用场景：\n"
                "适用于需要通过模板化提示构建多样输入、批量生成文本内容的场景，例如标题生成、摘要生成、问答模板填充等；"
                "配置 checkpoint_path 后可在模型中断时按行续跑。"
            )
        elif lang == "en":
            return (
                "An operator for content generation based on templated prompts. "
                "This operator uses a user-defined prompt template (StrFormatPrompt or DIYPromptABC) "
                "to automatically construct full prompts from input data fields and generate outputs via an LLM.\n\n"
                "Input Parameters:\n"
                "- llm_serving: LLM serving object implementing LLMServingABC interface, responsible for text generation\n"
                "- prompt_template: Prompt template object (StrFormatPrompt or DIYPromptABC) defining the prompt structure\n"
                "- input_keys: Dictionary mapping DataFrame column names to template fields\n"
                "- output_key: Field name for generated content, default is 'generated_content'\n"
                "- checkpoint_path: Row-level checkpoint JSONL; successful values with the same key/prompt are reused\n"
                "- checkpoint_key: Key columns separated by commas, default chunk_id\n\n"
                "Output Parameters:\n"
                "- DataFrame containing generated outputs\n"
                "- Returns the output field name for downstream operator reference\n\n"
                "Use Case:\n"
                "Ideal for tasks requiring templated prompt-driven generation, such as title generation, summarization, or Q&A filling. "
                "With checkpoint_path, a run can resume by row after a model outage."
            )
        else:
            return (
                "PromptTemplatedGenerator generates text based on a user-defined prompt template."
            )
