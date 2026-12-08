"""Per-sample review reuse above DataFlow's durable request checkpoints."""
import copy
import json
from contextlib import closing
from pathlib import Path

import jsonschema

from dataflow.serving.request_checkpoints import RequestCheckpoints, request_lock
from paper_dataflow.research_sft.common import canonical, require


class ReviewCachedServing:
    def __init__(self, serving, directory):
        self.delegate = serving
        self.cache = RequestCheckpoints(Path(directory) / "sample-reviews", {"role": "joint_review", "version": 1})

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def generate_from_input(self, user_inputs, system_prompt="", json_schema=None):
        require(json_schema is not None, "V2 review requires a structured schema")
        batches, keys, hits = [], [], {}
        item_schema = copy.deepcopy(json_schema["properties"]["reviews"]["items"])
        for text in user_inputs:
            start = text.index("{")
            packet = json.loads(text[start:])
            batch_keys = []
            require(len({s["s"] for s in packet["samples"]}) == len(packet["samples"]), "Duplicate review label")
            for sample in packet["samples"]:
                identity = {k: v for k, v in sample.items() if k != "s"}
                key = self.cache.key(self.delegate.api_url, self.delegate.model_name, self.delegate.configs,
                                     {"system": system_prompt, "sample": identity}, json_schema)
                batch_keys.append(key)
            batches.append((text[:start], packet))
            keys.append(batch_keys)
        # Cross-task serialization prevents duplicate submissions of the same review set.
        with request_lock(self.cache.directory / "locks" / "review-stage.lock"):
            with closing(self.cache.connect()) as connection:
                for key in {key for batch in keys for key in batch}:
                    row = connection.execute("SELECT response,response_sha256 FROM replies WHERE request_key=?", (key,)).fetchone()
                    if row:
                        import hashlib
                        try:
                            require(hashlib.sha256(row[0].encode()).hexdigest() == row[1], "Corrupt review")
                            item = json.loads(row[0])
                            jsonschema.validate(item, item_schema)
                            hits[key] = item
                        except (ValueError, jsonschema.ValidationError):
                            with connection:
                                connection.execute("DELETE FROM replies WHERE request_key=?", (key,))
            pending, expected = [], []
            for (prefix, packet), batch_keys in zip(batches, keys):
                missing = [sample for sample, key in zip(packet["samples"], batch_keys) if key not in hits]
                if missing:
                    pending.append(prefix + canonical({"samples": missing}))
                    expected.append({sample["s"]: key for sample, key in zip(packet["samples"], batch_keys) if key not in hits})
            replies = self.delegate.generate_from_input(pending, system_prompt=system_prompt, json_schema=json_schema) if pending else []
            require(len(replies) == len(expected), "Missing review responses")
            for raw, labels in zip(replies, expected):
                parsed = json.loads(raw)
                jsonschema.validate(parsed, json_schema)
                ids = [item["s"] for item in parsed["reviews"]]
                if len(ids) != len(set(ids)) or not set(ids) <= set(labels):
                    # The existing gate quarantines missing reviews; never cache ambiguous bindings.
                    continue
                for item in parsed["reviews"]:
                    normalized = {**item, "s": "S1"}
                    value = self.cache.run(labels[item["s"]], lambda: canonical(normalized), item_schema)
                    hits[labels[item["s"]]] = json.loads(value)
            result = []
            for (_, packet), batch_keys in zip(batches, keys):
                result.append(canonical({"reviews": [{**hits[key], "s": sample["s"]}
                              for sample, key in zip(packet["samples"], batch_keys) if key in hits]}))
            print(f"[V2审核缓存] 样本={sum(map(len, keys))} 新批次={len(pending)}", flush=True)
            return result
