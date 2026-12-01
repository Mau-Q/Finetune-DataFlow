"""Explicitly synthetic, no-network fixtures exercising the actual DataFlow model operators."""
from pathlib import Path

from .common import DIMENSIONS,TASKS,canonical,digest,file_hash,strict_json,write_json,write_jsonl
from .evidence import extract_tables
from .model import ReplayServing


def create_demo(root):
    root=Path(root).resolve()
    root.mkdir(parents=True,exist_ok=True)
    papers,pages,chunks=[],[],[]
    for index,split in enumerate(("train","train","validation","test")):
        pdf=root/f"synthetic_{index}.pdf"
        pdf.write_bytes(f"%PDF-1.4\nsynthetic-not-real-pdf-{index}\n".encode())
        paper={"paper_id":f"demo_{index}","paper_group_id":f"demo_group_{index}","document_id":file_hash(pdf),
               "source_path":str(pdf),"title":f"Synthetic fixture {index}","authors":["Fixture"],
               "research_area":"synthetic","split":split}
        papers.append(paper)
        if split!="train":
            continue
        text=f"Synthetic method {index} tests a controlled module. It uses a fixed dataset and accuracy metric.\n| Method | Accuracy |\n| --- | --- |\n| Baseline | 70.0% |\n| Proposed | 72.0% |"
        page={"document_id":paper["document_id"],"page_number":1,"text":text,"blocks":[]}
        pages.append(page)
        chunk={k:paper[k] for k in ("paper_id","paper_group_id","document_id","title","research_area","split")}
        chunk.update(chunk_id=digest([index,text]),text=text,section="results",section_title="Results",page_numbers=[1],
                     source_segments=[{"page_number":1,"block_id":"p1-b0","char_start":0,"char_end":len(text),
                                       "chunk_char_start":0,"chunk_char_end":len(text),"bbox":[0,0,100,100]}],
                     flags=[],eligible_for_qa=True,token_count=len(text),contains_table=True)
        chunks.append(chunk)
    write_jsonl(root/"papers.catalog.jsonl",papers)
    write_jsonl(root/"demo_pages.jsonl",pages)
    write_jsonl(root/"demo_chunks.jsonl",chunks)
    config=default_config()
    config.update(mode="demo",catalog_path=str(root/"papers.catalog.jsonl"),demo_pages=str(root/"demo_pages.jsonl"),
                  demo_chunks=str(root/"demo_chunks.jsonl"),expected_splits={"train":2,"validation":1,"test":1},
                  train_area_quotas=None,pilot_papers=2,cutoff_len=4096)
    for t in config["tasks"]:
        config["tasks"][t]={"target":1,"initial":2}
    write_json(root/"config.json",config)
    return root/"config.json"


def default_config():
    return {"kind":"research_sft_runtime","version":1,"mode":"live","catalog_path":"outputs/school-papers-552/catalog/papers.catalog.jsonl",
        "seed":20261103,"expected_splits":{"train":400,"validation":50,"test":50,"reserve":52},
        "train_area_quotas":None,"template":"qwen","cutoff_len":1024,"tokenizer_path":None,
        "chunk_tokens":384,"packet_tokens":512,"cpu_chunk_bytes":1536,"cpu_tables":True,
        "parser_backend":"pymupdf","mineru_script":"scripts/mineru.sh","parse_timeout":900,
        "pilot_papers":200,"pilot_review_rate":0.3,"formal_review_rate":0.2,
        "review_batch_size":5,"max_candidates_per_packet":3,"evidence_per_packet":3,
        "max_replenishment_rounds":2,"max_model_requests":10000,"max_cost":None,"network_retries":2,
        "generator":None,"reviewer":None,"repair":None,"embedding_model_path":None,"semantic_threshold":None,
        "semantic_calibration_id":None,"training_python":None,
        "corpus_text_audit_path":"outputs/school-papers-552/catalog/text_audit.json",
        "tasks":{t:{"target":target,"initial":initial} for t,(_,target,initial) in TASKS.items()}}


def demo_serving():
    def respond(system,text,schema):
        p=strict_json(text)
        if "samples" in p:
            return canonical({"reviews":[{"sample_id":s["sample_id"],**{d:"PASS" for d in DIMENSIONS},
                                          "reason":"","repairable":False} for s in p["samples"]]})
        evidence=p["evidence"][0]
        results=[]
        for i in range(p["requested"]):
            instruction=f"Synthetic {p['task_type']} fixture question {p['slot_start']+i+1} for {p['paper_id']}."
            output=f"Synthetic fixture answer for {p['task_type']} slot {p['slot_start']+i+1}: {evidence['text'].splitlines()[0]} [E1]"
            checks=[]
            negative=p.get("candidate_policy")=="insufficient_evidence"
            if negative:
                output="The provided evidence is insufficient to answer the requested question."
            if p["task_type"]=="result_analysis":
                output="Accuracy increases by 2.0 percentage points [E1]."
                checks=[{"operation":"percentage_points","operands":[{"table_id":p["tables"][0]["table_id"],"row":0,"column":1},
                         {"table_id":p["tables"][0]["table_id"],"row":1,"column":1}],
                         "result":"2.0","answer_span":"2.0 percentage points","unit":"percentage_points",
                         "metric_direction":"higher","condition":"Same synthetic dataset"}]
            results.append({"local_id":f"c{i+1}","task_type":p["task_type"],"instruction":instruction,"output":output,
                "evidence_ids":[evidence["evidence_id"]],
                "claims":[{"kind":"insufficient_evidence" if negative else "derived" if checks else "source_fact","text":output,"support":[
                    {"evidence_id":evidence["evidence_id"],"quote":evidence["text"]}]}],"numeric_checks":checks})
        return canonical({"candidates":results,"skipped_slots":[]})
    return ReplayServing(respond)
