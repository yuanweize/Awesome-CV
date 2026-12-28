"""Generate a private stratified test set from historical application decisions."""
from __future__ import annotations
import argparse
import collections
import hashlib
import json
from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parents[2]

def build(root:Path,per_bucket:int=1):
    master=yaml.safe_load((root/"meta/master_cv.yaml").read_text())
    ids={c["id"] for c in master["claim_registry"] if c.get("cv_eligible") and c.get("status") in {"verified","self_reported"}}
    buckets=collections.defaultdict(list)
    totals=collections.Counter()
    for path in sorted((root/"meta/applications").glob("*/application.yaml")):
        d=yaml.safe_load(path.read_text())
        if not isinstance(d,dict):
            continue
        role=d.get("target",{}).get("role_family")
        for r in d.get("requirements",[]):
            match=r.get("match")
            expected=set(r.get("claim_ids") or [])
            text=r.get("text")
            if match in {"direct","adjacent"} and expected and expected<=ids and isinstance(text,str) and text.strip():
                totals[match]+=1
                if len(expected)<=5 and d.get("stage") in {"validated","approved","sent","closed"}:
                    key=hashlib.sha256((role+"\n"+match+"\n"+text).encode()).hexdigest()
                    buckets[(role,match)].append((key,{"name":path.parent.name+":"+str(r.get("id","")),
                       "query":text,"language":"historical","role":role,"match":match,"relevant":sorted(expected)}))
    result=[];seen=set()
    for key,rows in sorted(buckets.items()):
        n=0
        for _,r in sorted(rows,key=lambda x:x[0]):
            if r["query"].casefold() in seen:
                continue
            seen.add(r["query"].casefold());result.append(r);n+=1
            if n>=per_bucket:
                break
    return {"policy":"Retrospective application mappings; historically generated/reviewed labels, not independent ground truth. Gaps excluded from recall and must be assessed separately.",
            "eligible_historical_labels":dict(totals),"queries":result}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--per-bucket",type=int,default=1)
    a=p.parse_args()
    if a.per_bucket<1:p.error("per-bucket must be positive")
    d=build(a.root,a.per_bucket)
    a.output.write_text(json.dumps(d,ensure_ascii=False,indent=2)+"\n")
    print("Selected",len(d["queries"]),"historical requirement queries; labels",d["eligible_historical_labels"])
