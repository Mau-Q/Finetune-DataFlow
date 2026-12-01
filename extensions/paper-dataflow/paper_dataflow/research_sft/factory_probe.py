"""Standalone training-environment probe; invoked as a script, no DataFlow imports required."""
import hashlib
import importlib.metadata
import inspect
import json
import sys
from pathlib import Path


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


def run(payload):
    from transformers import AutoTokenizer
    from llamafactory.hparams import DataArguments
    from llamafactory.data import get_template_and_fix_tokenizer
    from llamafactory.data.processor.supervised import SupervisedDatasetProcessor
    config,samples=payload["config"],payload["samples"]
    tokenizer=AutoTokenizer.from_pretrained(config["tokenizer_path"],local_files_only=True,trust_remote_code=False)
    args=DataArguments(template="qwen",cutoff_len=config["cutoff_len"],packing=False)
    template=get_template_and_fix_tokenizer(tokenizer,args)
    processor=SupervisedDatasetProcessor(template=template,tokenizer=tokenizer,processor=None,data_args=args)
    signature=inspect.signature(processor._encode_data_example)
    counts={}
    for sample in samples:
        prompt=[{"role":"user","content":sample["instruction"]+"\n"+sample["input"]}]
        response=[{"role":"assistant","content":sample["output"]}]
        source,target=template.encode_oneturn(tokenizer,prompt+response,system=None,tools=None)
        full=len(source)+len(target)+int(template.efficient_eos)
        if full>config["cutoff_len"]:
            raise ValueError("Actual training template exceeds cutoff: "+sample["sample_id"])
        kwargs={"prompt":prompt,"response":response,"system":None,"tools":None,"images":[],"videos":[],"audios":[]}
        encoded,labels=processor._encode_data_example(**{k:v for k,v in kwargs.items() if k in signature.parameters})
        if len(encoded)!=full or not any(x!=-100 for x in labels):
            raise ValueError("Truncated/masked actual training record: "+sample["sample_id"])
        counts[sample["sample_id"]]=full
    path=Path(config["tokenizer_path"]).resolve()
    assets={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()
            if p.is_file() and p.suffix in {".json",".txt",".model",".jinja"}}
    records=[{k:s[k] for k in ("instruction","input","output")} for s in samples]
    return {"status":"PASS","actual_training_loader_verified":True,"counts":counts,
            "version":importlib.metadata.version("llamafactory"),
            "tokenizer_fingerprint":hashlib.sha256(canonical(assets).encode()).hexdigest(),
            "records_hash":hashlib.sha256(canonical(records).encode()).hexdigest(),
            "cutoff_len":config["cutoff_len"],"template":"qwen"}


if __name__=="__main__":
    try:
        result=run(json.load(sys.stdin))
        Path(sys.argv[1]).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    except Exception as exc:
        print(f"Training loader check failed: {type(exc).__name__}: {exc}",file=sys.stderr)
        raise SystemExit(2)
