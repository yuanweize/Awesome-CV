#!/usr/bin/env python3
"""Local multilingual retrieval over the staged career corpus, never granting claim eligibility."""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.metadata
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path

from import_profile import ROOT, connect, digest
from remote_encoder import make_encoder
from remote_reranker import make_reranker

DEFAULT_MODEL = "microsoft/harrier-oss-v1-0.6b"
QUERY_PROMPT = "Instruct: Retrieve verified career evidence relevant to a job requirement or professional capability.\nQuery: "
FORMAT = "claim-text-v1"
ELIGIBLE = ("verified", "self_reported")
TOKEN = re.compile(r"[\u3400-\u9fff]+|[\w][\w+#.\-]*", re.UNICODE)

def claim_text(claim: dict) -> str:
    fields = [claim["subject"], claim["statement"], " ".join(claim.get("tags", []))]
    return "\n".join(fields)

def terms(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    out = []
    for value in TOKEN.findall(normalized):
        if "\u3400" <= value[0] <= "\u9fff":
            out.extend(value)
            out.extend(value[i:i+2] for i in range(len(value)-1))
        else:
            out.append(value.strip(".-"))
    return [v for v in out if v]

def bm25(query: str, docs: dict[str, str]) -> list[tuple[str,float]]:
    counts = {k:collections.Counter(terms(v)) for k,v in docs.items()}
    avg = sum(sum(c.values()) for c in counts.values()) / max(1,len(counts))
    qterms = set(terms(query))
    df = {t:sum(t in c for c in counts.values()) for t in qterms}
    out = []
    for key,c in counts.items():
        score = 0.0
        length = sum(c.values())
        for t in qterms:
            tf = c[t]
            if tf:
                idf = math.log(1 + (len(counts)-df[t]+0.5)/(df[t]+0.5))
                score += idf * tf * 2.2 / (tf + 1.2*(0.25+0.75*length/max(avg,1)))
        if score > 0:
            out.append((key,score))
    return sorted(out, key=lambda x:(-x[1],x[0]))

def fuse(dense: list[tuple[str,float]], lexical: list[tuple[str,float]], k: int=60) -> list[tuple[str,float]]:
    scores = collections.defaultdict(float)
    for branch in (dense,lexical):
        for rank,(key,_) in enumerate(branch,1):
            scores[key] += 1/(k+rank)
    return sorted(scores.items(),key=lambda x:(-x[1],x[0]))

def vec_literal(vec) -> str:
    values = [float(v) for v in vec]
    if not values or not all(math.isfinite(v) for v in values) or not any(values):
        raise ValueError("Invalid embedding")
    return "[" + ",".join(format(v,".9g") for v in values) + "]"

class LocalEncoder:
    def __init__(self, model: str, revision: str, device: str):
        if not re.fullmatch(r"[a-f0-9]{40}",revision):
            raise ValueError("Model revision must be the full pinned Hugging Face commit")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer
        path = snapshot_download(model, revision=revision, local_files_only=True)
        self.model = SentenceTransformer(path, device=device, trust_remote_code=False,
                                         local_files_only=True, model_kwargs={"dtype":"float32"})
        self.identity = {
            "model": model, "revision":revision, "format":FORMAT, "query_prompt":QUERY_PROMPT,
            "sentence_transformers":importlib.metadata.version("sentence-transformers"),
            "transformers":importlib.metadata.version("transformers"),
            "torch":importlib.metadata.version("torch"), "device":device, "dtype":"float32"
        }
        self.fingerprint = digest(json.dumps(self.identity,sort_keys=True).encode())
    def encode(self,texts:list[str],query:bool=False):
        return self.model.encode(texts, prompt=QUERY_PROMPT if query else "",
                                 normalize_embeddings=True, batch_size=8,
                                 show_progress_bar=False)

def load_claims(conn, root:Path):
    from profile_store import require_current
    revision = digest((root/"meta/master_cv.yaml").read_bytes())
    require_current(conn, revision)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM career.revision WHERE revision_id=%s",(revision,))
        if cur.fetchone() is None:
            raise RuntimeError("Source changed; import the new revision first")
        cur.execute("SELECT claim_id,payload FROM career.claim WHERE revision_id=%s AND cv_eligible AND status=ANY(%s) ORDER BY claim_id",
                    (revision,list(ELIGIBLE)))
        return revision,dict(cur.fetchall())

def index(conn,root:Path,encoder:LocalEncoder):
    revision,claims=load_claims(conn,root)
    docs={k:claim_text(v) for k,v in claims.items()}
    with conn.cursor() as cur:
        cur.execute("SELECT claim_id,input_sha256 FROM career.claim_embedding WHERE revision_id=%s AND model_fingerprint=%s",
                    (revision,encoder.fingerprint))
        existing=set(cur.fetchall())
        missing=[(k,v,digest(v.encode())) for k,v in docs.items() if (k,digest(v.encode())) not in existing]
        # Reuse only the same claim, encoder protocol and exact document bytes.
        # Fail closed if previous revisions disagree on the vector space.
        reused=0
        remaining=[]
        for key,text,sha in missing:
            cur.execute("""INSERT INTO career.claim_embedding
                SELECT %s,claim_id,model_fingerprint,input_sha256,dimension,embedding
                FROM career.claim_embedding
                WHERE claim_id=%s AND model_fingerprint=%s AND input_sha256=%s
                AND revision_id<>%s ORDER BY revision_id LIMIT 1 ON CONFLICT DO NOTHING""",
                (revision,key,encoder.fingerprint,sha,revision))
            if cur.rowcount:
                reused+=1
            else:
                remaining.append((key,text,sha))
        missing=remaining
        for offset in range(0,len(missing),16):
            batch=missing[offset:offset+16]
            vectors=encoder.encode([v for _,v,_ in batch])
            for (key,_,sha),vec in zip(batch,vectors,strict=True):
                cur.execute("INSERT INTO career.claim_embedding VALUES (%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING",
                            (revision,key,encoder.fingerprint,sha,len(vec),vec_literal(vec)))
        cur.execute("SELECT claim_id,input_sha256,dimension FROM career.claim_embedding WHERE revision_id=%s AND model_fingerprint=%s",
                    (revision,encoder.fingerprint))
        rows=cur.fetchall()
        ready={(k,h) for k,h,_ in rows}
        expected={(k,digest(v.encode())) for k,v in docs.items()}
        if ready!=expected or len({d for _,_,d in rows})>1:
            raise RuntimeError("Incomplete index")
    return {"revision":revision,"model_fingerprint":encoder.fingerprint,"model":encoder.identity,
            "indexed":len(docs),"new":len(missing),"reused":reused}

def retrieve(conn,root:Path,encoder:LocalEncoder,query:str,limit:int=20,*,dense_ids=None):
    if not query.strip() or limit<1:
        raise ValueError("Nonempty query and positive limit required")
    revision,claims=load_claims(conn,root)
    docs={k:claim_text(v) for k,v in claims.items()}
    v=encoder.encode([query],query=True)[0]
    with conn.cursor() as cur:
        cur.execute("SELECT e.claim_id,e.input_sha256,1-(e.embedding <=> %s::vector) FROM career.claim_embedding e JOIN career.claim c USING(revision_id,claim_id) WHERE e.revision_id=%s AND e.model_fingerprint=%s AND e.dimension=%s AND c.cv_eligible AND c.status=ANY(%s) ORDER BY e.embedding <=> %s::vector,e.claim_id",
                    (vec_literal(v),revision,encoder.fingerprint,len(v),list(ELIGIBLE),vec_literal(v)))
        dense=[(k,float(s)) for k,h,s in cur.fetchall() if k in docs and h==digest(docs[k].encode())]
    if len(dense)!=len(docs) or len({k for k,_ in dense})!=len(docs):
        raise RuntimeError("Incomplete or inconsistent embedding index; run index first")
    if dense_ids is not None:
        dense_ids.extend(k for k,_ in dense)
    lexical=bm25(query,docs)
    ranking=fuse(dense[:min(50,len(dense))],lexical[:50])
    ds,ls=dict(dense),dict(lexical)
    return [{"claim_id":k,"score":s,"cosine":ds[k],"bm25":ls.get(k,0.0),
             "claim":claims[k]} for k,s in ranking[:limit]]

class LocalReranker:
    def __init__(self, model: str, revision: str, device: str):
        if not re.fullmatch(r"[a-f0-9]{40}",revision):
            raise ValueError("Reranker revision must be pinned")
        from huggingface_hub import snapshot_download
        from sentence_transformers import CrossEncoder
        path = snapshot_download(model, revision=revision, local_files_only=True)
        self.model = CrossEncoder(path, device=device, trust_remote_code=False,
                                  local_files_only=True, max_length=2048,
                                  prompts={"career":"Retrieve career evidence that directly supports the job requirement."},
                                  default_prompt_name="career")
        self.identity={"model":model,"revision":revision,"device":device,
                       "sentence_transformers":importlib.metadata.version("sentence-transformers")}

    def rerank(self, query: str, rows: list[dict]) -> list[dict]:
        if not rows:
            return []
        scores=self.model.predict([(query,claim_text(r["claim"])) for r in rows],
                                  batch_size=4,show_progress_bar=False)
        if len(scores)!=len(rows) or not all(math.isfinite(float(s)) for s in scores):
            raise RuntimeError("Invalid reranker output")
        return sorted([dict(r,reranker_score=float(s)) for r,s in zip(rows,scores,strict=True)],
                      key=lambda r:(-r["reranker_score"],-r["score"],r["claim_id"]))

def fuse_reranked(hybrid: list[dict], reranked: list[dict], k: int=20) -> list[dict]:
    """Preserve both retrieval relevance and cross-encoder evidence; no probability claims."""
    by_id={r["claim_id"]:r for r in reranked}
    a=[(r["claim_id"],r["score"]) for r in hybrid]
    b=[(r["claim_id"],r["reranker_score"]) for r in reranked]
    return [dict(by_id[key],final_rank_fusion=score) for key,score in fuse(a,b,k=k)]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--model",default=DEFAULT_MODEL)
    parser.add_argument("--model-revision",required=True)
    parser.add_argument("--device",default="mps",choices=["mps","cpu"])
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("index")
    q=sub.add_parser("search")
    q.add_argument("--query",required=True)
    q.add_argument("--limit",type=int,default=10)
    q.add_argument("--ids-only",action="store_true")
    q.add_argument("--reranker-revision")
    q.add_argument("--reranker-model",default="Qwen/Qwen3-Reranker-0.6B")
    args=parser.parse_args()
    encoder=make_encoder(args.model,args.model_revision,args.device)
    with connect(args.root,os.environ.get("CAREER_DATABASE_URL")) as conn:
        if args.action=="index":
            result=index(conn,args.root,encoder)
        else:
            result=retrieve(conn,args.root,encoder,args.query,max(40,args.limit) if args.reranker_revision else args.limit)
            if args.reranker_revision:
                reranker=make_reranker(args.reranker_model,args.reranker_revision,args.device)
                result=fuse_reranked(result,reranker.rerank(args.query,result))[:args.limit]
        if args.action=="search" and args.ids_only:
            result=[{k:v for k,v in row.items() if k!="claim"} for row in result]
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
