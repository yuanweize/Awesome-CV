"""Reproducible, profile-isolated ranking benchmark with fictional documents and frozen labels."""
from __future__ import annotations
import argparse
import json
import math
import os
import statistics
import time
from pathlib import Path
from retrieve import bm25, fuse
from remote_encoder import make_encoder
from remote_reranker import make_reranker
from benchmark import scores
from import_profile import digest

def cosine(a,b):
    if len(a)!=len(b):raise ValueError("dimension mismatch")
    return sum(float(x)*float(y) for x,y in zip(a,b))/(math.sqrt(sum(float(x)**2 for x in a))*math.sqrt(sum(float(y)**2 for y in b)))

def evaluate(fixture, encoder, reranker=None):
    rows=[];negative=[]
    for profile in fixture["profiles"]:
        docs=profile["claims"]
        keys=list(docs)
        enc=encoder.encode(list(docs.values()))
        vectors=dict(zip(keys,enc,strict=True))
        for q in profile["queries"]:
            text=q["text"]; expected=set(q["relevant"])
            start=time.perf_counter()
            qv=encoder.encode([text],query=True)[0]
            dense=sorted([(k,cosine(qv,v)) for k,v in vectors.items()],key=lambda x:(-x[1],x[0]))
            lexical=bm25(text,docs)
            hybrid=fuse(dense,lexical)
            rank={"bm25":[x[0] for x in lexical],"dense":[x[0] for x in dense],"hybrid":[x[0] for x in hybrid]}
            if reranker:
                from retrieve import fuse_reranked
                pool=[{"claim_id":k,"score":s,"claim":{"subject":"","statement":docs[k],"tags":[]}} for k,s in hybrid]
                reranked=reranker.rerank(text,pool)
                rank["reranker"]=[r["claim_id"] for r in reranked]
                rank["fusion"]=[r["claim_id"] for r in fuse_reranked(pool,reranked)]
            item={"id":q["id"],"profile":profile["id"],"seconds":round(time.perf_counter()-start,4),
                  "top5":{k:v[:5] for k,v in rank.items()}}
            if expected:
                item["metrics"]={k:scores(v,expected) for k,v in rank.items()};rows.append(item)
            else:
                item["hard_negative_in_top5"]={k:bool(set(q.get("hard_negative",[]))&set(v[:5])) for k,v in rank.items()}
                item["assessment"]="unassessed_candidates_only";negative.append(item)
    metrics={branch:{metric:round(statistics.mean(x["metrics"][branch][metric] for x in rows),4) for metric in ("recall","mrr","ndcg")} for branch in rows[0]["metrics"]}
    return {"encoder":encoder.identity,"reranker":reranker.identity if reranker else None,
            "profiles":len(fixture["profiles"]),"documents":sum(len(p["claims"]) for p in fixture["profiles"]),
            "positive_queries":len(rows),"gap_queries":len(negative),"metrics":metrics,
            "median_seconds":round(statistics.median(x["seconds"] for x in rows+negative),4),
            "positive_results":rows,"gap_results":negative,
            "limitations":"Fictional, author-labeled, small profiles; not independent ground truth. Gaps are reported separately because ranking is not factual adjudication. This compares ranking, not full CV or hiring outcomes."}
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--fixture",type=Path,required=True)
    p.add_argument("--model",required=True);p.add_argument("--model-revision",required=True)
    p.add_argument("--device",default="mps");p.add_argument("--reranker-revision")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    raw=a.fixture.read_bytes();fixture=json.loads(raw)
    enc=make_encoder(a.model,a.model_revision,a.device)
    reranker=make_reranker("Qwen/Qwen3-Reranker-0.6B",a.reranker_revision,a.device) if a.reranker_revision else None
    d=evaluate(fixture,enc,reranker);d["fixture_sha256"]=digest(raw)
    a.output.write_text(json.dumps(d,indent=2)+"\n")
    print("SUMMARY",json.dumps({k:d[k] for k in ("profiles","documents","positive_queries","gap_queries","metrics","median_seconds")}))
