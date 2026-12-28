"""Report database and configured inference readiness without loading model weights."""
from __future__ import annotations
import json
import os
import sys
from import_profile import ROOT, connect, digest
from remote_encoder import make_encoder
from retrieve import claim_text
from remote_reranker import make_reranker

def provider_probe(name, factory, endpoint_configured):
    if not endpoint_configured:
        if os.environ.get("CAREER_REMOTE_ONLY")=="1":
            return {"state":"unavailable","error":"RemoteInferenceRequired","detail":"Remote-only mode has no configured endpoint"}
        return {"state":"local_provider_configured","detail":"Local model availability was not probed; status does not load local weights"}
    try:
        instance=factory()
        info={"state":"reachable_identity_verified", "identity":instance.identity}
        if getattr(instance,"fingerprint",None):
            info["fingerprint"]=instance.fingerprint
        return info
    except Exception as exc:
        # Avoid leaking endpoint configuration or request contents into status output.
        message=str(exc)
        for key,label in (("CAREER_EMBEDDING_URL","[embedding endpoint]"),
                          ("CAREER_RERANKER_URL","[reranker endpoint]")):
            endpoint=os.environ.get(key)
            if endpoint:
                message=message.replace(endpoint,label)
        return {"state":"unavailable", "error":type(exc).__name__, "detail":message[:240]}

def database_readiness(extension, claims, eligible, indexes):
    issues=[]
    if not extension:
        issues.append("pgvector extension is unavailable")
    if not claims or not eligible:
        issues.append("current revision has no eligible claims")
    if eligible and not any(row["count"] >= eligible for row in indexes):
        issues.append("no complete vector index exists for eligible claims")
    return {"state":"ready" if not issues else "degraded", "issues":issues}

def verified_indexes(expected, rows):
    """Count eligible documents once, with the exact input used by retrieval."""
    groups = {}
    for fingerprint, dimension, key, input_hash in rows:
        keys = groups.setdefault((fingerprint, dimension), set())
        if key in expected and expected[key] == input_hash:
            keys.add(key)
    return [{"fingerprint": f, "dimension": d, "count": len(keys)}
            for (f, d), keys in sorted(groups.items())]


def check_active_index(database, embedding):
    fingerprint = embedding.get("fingerprint")
    if database["state"] != "ready" or not fingerprint:
        return
    if not any(row["fingerprint"] == fingerprint and row["count"] == database["eligible"]
               for row in database["indexes"]):
        database["state"] = "degraded"
        database["issues"].append("active embedding model has no matching complete index")


def collect_status():
    result={"database":{"state":"unavailable"},"inference":{}}
    try:
        rev=digest((ROOT/"meta/master_cv.yaml").read_bytes())
        with connect(ROOT,os.environ.get("CAREER_DATABASE_URL")) as conn:
            from profile_store import require_current
            require_current(conn,rev)
            with conn.cursor() as cur:
                cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
                extension=cur.fetchone()
                cur.execute("SELECT count(*),count(*) FILTER (WHERE cv_eligible AND status IN ('verified','self_reported')) FROM career.claim WHERE revision_id=%s",(rev,))
                claims,eligible=cur.fetchone()
                cur.execute("SELECT claim_id,payload FROM career.claim WHERE revision_id=%s AND cv_eligible AND status IN ('verified','self_reported')",(rev,))
                expected={key:digest(claim_text(payload).encode()) for key,payload in cur.fetchall()}
                cur.execute("SELECT model_fingerprint,dimension,claim_id,input_sha256 FROM career.claim_embedding WHERE revision_id=%s",(rev,))
                indexes=verified_indexes(expected,cur.fetchall())
                cur.execute("SELECT corpus_id FROM career.import_run WHERE revision_id=%s ORDER BY imported_at DESC LIMIT 1",(rev,))
                corpus=cur.fetchone()
                assets=0
                if corpus:
                    cur.execute("SELECT count(*) FROM career.import_asset WHERE corpus_id=%s",corpus)
                    assets=cur.fetchone()[0]
        readiness=database_readiness(extension,claims,eligible,indexes)
        result["database"]={**readiness,"engine":"PostgreSQL","pgvector":extension[0] if extension else None,
                             "source_revision":rev,"current_revision_imported":bool(claims),"claims":claims,
                             "eligible":eligible,"asset_count":assets,"indexes":indexes}
    except Exception as exc:
        result["database"]={"state":"unavailable","error":type(exc).__name__,"detail":str(exc)[:240]}

    embedding_model=os.environ.get("CAREER_EMBEDDING_MODEL","microsoft/harrier-oss-v1-0.6b")
    embedding_revision=os.environ.get("CAREER_EMBEDDING_REVISION","f9b9dc8d367d443f2479d27aa5d8d2850c0774ee")
    result["inference"]["embedding"]=provider_probe("embedding",lambda:make_encoder(
        embedding_model,embedding_revision,os.environ.get("CAREER_MODEL_DEVICE","mps")),
        bool(os.environ.get("CAREER_EMBEDDING_URL")))
    if os.environ.get("CAREER_DISABLE_RERANK")=="1":
        result["inference"]["reranker"]={"state":"disabled_by_configuration"}
    else:
        rerank_model=os.environ.get("CAREER_RERANKER_MODEL","Qwen/Qwen3-Reranker-0.6B")
        rerank_revision=os.environ.get("CAREER_RERANKER_REVISION","e61197ed45024b0ed8a2d74b80b4d909f1255473")
        result["inference"]["reranker"]=provider_probe("reranker",lambda:make_reranker(
            rerank_model,rerank_revision,os.environ.get("CAREER_MODEL_DEVICE","mps")),
            bool(os.environ.get("CAREER_RERANKER_URL")))
    check_active_index(result["database"],result["inference"]["embedding"])
    states=[x["state"] for x in result["inference"].values()]
    result["overall"]="ready" if result["database"]["state"]=="ready" and all(
        state in {"reachable_identity_verified","disabled_by_configuration"} for state in states) else "degraded"
    return result

def main():
    result=collect_status()
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 0 if result["overall"]=="ready" else 1

if __name__=="__main__":
    sys.exit(main())
