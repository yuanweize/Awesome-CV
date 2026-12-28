"""Private source discovery: semantic evidence candidates, never recruiter-authorized claims."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from retrieve import ROOT, DEFAULT_MODEL, LocalEncoder, connect, load_claims, bm25, fuse, digest, vec_literal
from remote_encoder import make_encoder

VERSION="source-discovery-v1"

def current_corpus(conn,root):
    rev,_=load_claims(conn,root)
    with conn.cursor() as cur:
        cur.execute("SELECT corpus_id FROM career.import_run WHERE revision_id=%s ORDER BY imported_at DESC LIMIT 1",(rev,))
        row=cur.fetchone()
    if not row:
        raise RuntimeError("Import source corpus first")
    return row[0]

def split_text(text:str, size:int=1400, overlap:int=120):
    text=text.strip()
    if not text:
        return []
    parts=[]
    pos=0
    while pos<len(text):
        end=min(len(text),pos+size)
        if end<len(text):
            split=text.rfind("\n",pos+size//2,end)
            if split>pos:
                end=split
        value=text[pos:end].strip()
        if value:parts.append(value)
        if end==len(text):break
        pos=max(pos+1,end-overlap)
    return parts

def sources(conn,root):
    corpus=current_corpus(conn,root)
    with conn.cursor() as cur:
        cur.execute("""SELECT a.path,a.sha256,a.raw_content FROM career.import_asset i JOIN career.asset a USING(path,sha256)
                       WHERE i.corpus_id=%s AND a.raw_content IS NOT NULL AND
                       ((a.category='evidence_discovery' AND a.path LIKE '%%.md' AND a.path NOT LIKE 'meta/evidence/legacy-cv/%%')
                        OR a.path LIKE 'meta/inventory/github/%%-project-candidates.json') ORDER BY a.path""",(corpus,))
        result=[]
        for path,sha,blob in cur.fetchall():
            text=bytes(blob).decode("utf-8")
            if path.endswith("-project-candidates.json"):
                parts=[json.dumps(x,ensure_ascii=False,indent=2) for x in json.loads(text)["projects"]]
            else:
                parts=split_text(text)
            for i,part in enumerate(parts):
                result.append((path,sha,VERSION,i,part,digest(part.encode())))
    return corpus,result

def index(conn,root,encoder):
    corpus,rows=sources(conn,root)
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO career.asset_chunk VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",rows)
        cur.execute("SELECT path,sha256,chunk_version,chunk_no FROM career.asset_embedding WHERE model_fingerprint=%s",(encoder.fingerprint,))
        existing=set(cur.fetchall())
        missing=[x for x in rows if x[:4] not in existing]
        for offset in range(0,len(missing),12):
            batch=missing[offset:offset+12]
            vectors=encoder.encode([x[4] for x in batch])
            cur.executemany("INSERT INTO career.asset_embedding VALUES(%s,%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING",
                            [(*x[:4],encoder.fingerprint,len(v),vec_literal(v)) for x,v in zip(batch,vectors,strict=True)])
        cur.execute("SELECT path,sha256,chunk_version,chunk_no FROM career.asset_embedding WHERE model_fingerprint=%s",(encoder.fingerprint,))
        ready=set(cur.fetchall())
        if not {x[:4] for x in rows}.issubset(ready):
            raise RuntimeError("Discovery index incomplete")
    return {"corpus":corpus,"documents":len({x[0] for x in rows}),"chunks":len(rows),"new":len(missing),"policy":"discovery_only"}

def search(conn,root,encoder,query,limit):
    corpus,rows=sources(conn,root)
    if not rows:return []
    docs={str(i):row for i,row in enumerate(rows)}
    by_key={row[:4]:k for k,row in docs.items()}
    v=vec_literal(encoder.encode([query],query=True)[0])
    with conn.cursor() as cur:
        cur.execute("""SELECT e.path,e.sha256,e.chunk_version,e.chunk_no,1-(e.embedding <=> %s::vector)
        FROM career.asset_embedding e JOIN career.import_asset i USING(path,sha256)
        WHERE i.corpus_id=%s AND e.model_fingerprint=%s AND e.chunk_version=%s ORDER BY e.embedding <=> %s::vector""",
        (v,corpus,encoder.fingerprint,VERSION,v))
        dense=[(by_key[x[:4]],float(x[4])) for x in cur.fetchall() if x[:4] in by_key]
    if len(dense)!=len(rows):raise RuntimeError("Discovery index missing or stale; run discovery-index")
    lexical=bm25(query,{k:r[4] for k,r in docs.items()})
    return [{"path":docs[k][0],"sha256":docs[k][1],"chunk":docs[k][3],"text":docs[k][4],
             "rrf":score,"cv_eligible":False,"status":"discovery_only"} for k,score in fuse(dense[:60],lexical[:60])[:limit]]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",default=DEFAULT_MODEL)
    p.add_argument("--model-revision",required=True)
    p.add_argument("--device",default="mps",choices=["mps","cpu"])
    p.add_argument("action",choices=["index","search"])
    p.add_argument("--query")
    p.add_argument("--limit",type=int,default=5)
    a=p.parse_args()
    if a.action=="search" and (not a.query or a.limit<1):p.error("query and positive limit required")
    enc=make_encoder(a.model,a.model_revision,a.device)
    with connect(ROOT,os.environ.get("CAREER_DATABASE_URL")) as conn:
        result=index(conn,ROOT,enc) if a.action=="index" else search(conn,ROOT,enc,a.query,a.limit)
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":main()
