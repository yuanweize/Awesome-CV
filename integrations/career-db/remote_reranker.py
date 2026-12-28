"""Reuse a local or tunneled cross-encoder without downloading weights on the client."""
import math
import os
import urllib.parse
import urllib.request
from remote_encoder import NoRedirect, request_json

class RemoteReranker:
    def __init__(self,model,revision,endpoint):
        u=urllib.parse.urlsplit(endpoint)
        if u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
            raise ValueError("Invalid reranker endpoint")
        if u.scheme!="https" and not (u.scheme=="http" and u.hostname in {"127.0.0.1","localhost","::1"}):
            raise ValueError("Use loopback SSH tunnel or HTTPS")
        self.base=endpoint.rstrip("/")
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        self.identity=self.request("/health")
        if self.identity["model"]!=model or self.identity["revision"]!=revision:
            raise RuntimeError("Remote reranker identity mismatch")
    def request(self,path,payload=None):
        return request_json(self.opener,self.base,path,payload)
    def rerank(self,query,rows):
        if not rows:return []
        from retrieve import claim_text
        result=self.request("/rerank",{"query":query,"documents":[claim_text(r["claim"]) for r in rows]})
        scores=result["scores"]
        if result["identity"]!=self.identity or len(scores)!=len(rows) or not all(math.isfinite(x) for x in scores):
            raise RuntimeError("Remote reranker response integrity failure")
        return sorted([dict(r,reranker_score=float(s)) for r,s in zip(rows,scores,strict=True)],
                      key=lambda r:(-r["reranker_score"],-r["score"],r["claim_id"]))

def make_reranker(model,revision,device):
    endpoint=os.environ.get("CAREER_RERANKER_URL")
    if endpoint:return RemoteReranker(model,revision,endpoint)
    if os.environ.get("CAREER_REMOTE_ONLY")=="1":
        raise RuntimeError("Remote reranker endpoint required; local inference is disabled")
    from retrieve import LocalReranker
    return LocalReranker(model,revision,device)
