"""Private, curated retrieval smoke benchmark. Not a blinded quality evaluation."""
import argparse
import hashlib
import random
import statistics
import json
import math
import os
import time
from pathlib import Path
from retrieve import ROOT, DEFAULT_MODEL, LocalEncoder, LocalReranker, connect, load_claims, claim_text, bm25, retrieve, fuse_reranked
from remote_encoder import make_encoder
from remote_reranker import make_reranker

def scores(ids, expected, k=5):
    if not expected:
        return None
    hits=[int(x in expected) for x in ids[:k]]
    return {"recall":sum(hits)/len(expected),
            "mrr":next((1/(i+1) for i,x in enumerate(hits) if x),0),
            "ndcg":sum(x/math.log2(i+2) for i,x in enumerate(hits))/sum(1/math.log2(i+2) for i in range(min(k,len(expected))))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model-revision",required=True)
    p.add_argument("--model",default=DEFAULT_MODEL)
    p.add_argument("--reranker-revision")
    p.add_argument("--device",default="mps",choices=["mps","cpu"])
    p.add_argument("--fixture",type=Path,required=True)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    raw=a.fixture.read_bytes()
    fixture=json.loads(raw)
    fingerprint=hashlib.sha256(raw).hexdigest()
    if not fixture["queries"]:
        p.error("Empty evaluation set")
    encoder=make_encoder(a.model,a.model_revision,a.device)
    reranker=make_reranker("Qwen/Qwen3-Reranker-0.6B",a.reranker_revision,a.device) if a.reranker_revision else None
    results=[]
    with connect(ROOT,os.environ.get("CAREER_DATABASE_URL")) as conn:
        revision,claims=load_claims(conn,ROOT)
        if fixture.get("revision",revision)!=revision:
            raise ValueError("Frozen evaluation revision mismatch")
        docs={k:claim_text(v) for k,v in claims.items()}
        for item in fixture["queries"]:
            q=item["query"]; expected=set(item["relevant"])
            if (not expected) != (item.get("negative") is True) or not expected.issubset(claims):
                raise ValueError("Fixture has unknown or ineligible claim")
            start=time.perf_counter()
            lexical=[k for k,_ in bm25(q,docs)]
            dense=[]
            candidates=retrieve(conn,ROOT,encoder,q,40,dense_ids=dense)
            elapsed=time.perf_counter()-start
            hybrid=[x["claim_id"] for x in candidates]
            record={"name":item["name"],"language":item["language"],"negative":not expected,"dense":scores(dense,expected),"dense_top5":dense[:5],"bm25_top5":lexical[:5],"bm25":scores(lexical,expected),
                    "hybrid":scores(hybrid,expected),"hybrid_top5":hybrid[:5],
                    "hybrid_seconds":round(elapsed,3)}
            if reranker:
                start=time.perf_counter()
                reranked=reranker.rerank(q,candidates)
                ids=[x["claim_id"] for x in reranked]
                fused=[x["claim_id"] for x in fuse_reranked(candidates,reranked)]
                record.update({"reranker":scores(ids,expected),"reranker_top5":ids[:5],"fusion":scores(fused,expected),"fusion_top5":fused[:5],
                               "reranker_seconds":round(time.perf_counter()-start,3)})
            results.append(record)
            print(json.dumps(record,ensure_ascii=False),flush=True)
    branches=["bm25","dense","hybrid"]+(["reranker","fusion"] if reranker else [])
    positive=[x for x in results if not x["negative"]]
    negative=[x for x in results if x["negative"]]
    metrics={}
    intervals={}
    for branch in branches:
        if positive:
            metrics[branch]={key:round(statistics.mean(x[branch][key] for x in positive),4)
                             for key in ("recall","mrr","ndcg")}
            rng=random.Random(277)
            values=[x[branch]["recall"] for x in positive]
            means=sorted(statistics.mean(rng.choices(values,k=len(values))) for _ in range(2000))
            intervals[branch]=[round(means[i],4) for i in (49,1949)]
    latency=sorted(x["hybrid_seconds"]+x.get("reranker_seconds",0) for x in results)
    report={"revision":revision,"encoder":encoder.identity,"reranker":reranker.identity if reranker else None,
            "fixture_sha256":fingerprint,"encoder_fingerprint":encoder.fingerprint,
            "queries":len(results),"positives":len(positive),"negatives":len(negative),
            "negative_with_candidates":{b:sum(bool(x[b+"_top5"]) for x in negative) for b in branches},
            "policy":"Negative retrieval is not a factual decision. No adjudication evaluated.",
            "recall_bootstrap_95":intervals,"median_seconds":statistics.median(latency),
            "p95_seconds":latency[math.ceil(0.95*len(latency))-1],
            "k":5,"metrics":metrics,"results":results}
    if a.output:
        a.output.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print("SUMMARY",json.dumps(metrics))

if __name__=="__main__":
    main()
