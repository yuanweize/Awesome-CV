"""Remote inference through an explicitly configured local SSH tunnel or HTTPS.

Model identity, task prefix and runtime are part of the index fingerprint.
No silent fallback to a different embedding space.
"""
from __future__ import annotations
import json
import http.client
import errno
import math
import os
import time
import urllib.parse
import urllib.request
import urllib.error
from import_profile import digest

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Inference endpoint redirected; refusing to send source data")

def request_json(opener, base, path, payload=None, timeout=180, attempts=3):
    """Retry brief tunnel restarts without changing providers or vector identity."""
    data=None if payload is None else json.dumps(payload).encode()
    transient_errnos={errno.ECONNREFUSED,errno.ECONNRESET,errno.EHOSTUNREACH,errno.ENETUNREACH}
    for attempt in range(attempts):
        request=urllib.request.Request(base+path,data=data,headers={"Content-Type":"application/json"})
        try:
            with opener.open(request,timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code not in {502,503,504} or attempt+1==attempts:
                raise
        except (urllib.error.URLError, http.client.RemoteDisconnected, ConnectionResetError) as exc:
            reason=getattr(exc,"reason",exc)
            err=getattr(reason,"errno",None)
            if err not in transient_errnos and not isinstance(exc,(http.client.RemoteDisconnected,ConnectionResetError)):
                raise
            if attempt+1==attempts:
                raise RuntimeError(f"Inference service unavailable after {attempts} connection attempts ({type(reason).__name__})") from exc
        time.sleep(0.2*(attempt+1))

class OllamaEncoder:
    def __init__(self, model: str, revision: str, endpoint: str):
        u=urllib.parse.urlsplit(endpoint)
        if u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
            raise ValueError("Use an explicit inference service origin, not a URL containing credentials or paths")
        if u.scheme!="https" and not (u.scheme=="http" and u.hostname in {"127.0.0.1","localhost","::1"}):
            raise ValueError("Plain HTTP is permitted only on loopback; use an authorized SSH tunnel or HTTPS")
        self.base=endpoint.rstrip("/")
        self.model=model
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        tags=self.request("/api/tags")
        record=next((x for x in tags["models"] if x["name"]==model),None)
        if record is None: raise RuntimeError("Requested model is not installed on inference host")
        actual=record["digest"].removeprefix("sha256:")
        if actual!=revision.removeprefix("sha256:"):
            raise RuntimeError("Ollama digest differs from the pinned model revision")
        self.mode="gemma2" if model.startswith("embeddinggemma-2:") else "qwen3" if model.startswith("qwen3-embedding:") else None
        if not self.mode: raise ValueError("Unknown prompt protocol; add a model-specific adapter and validate it")
        self.identity={"provider":"ollama","model":model,"revision":actual,
                       "runtime":self.request("/api/version")["version"],
                       "prompt_protocol":self.mode+"-v1","normalization":"unit_l2",
                       "format":"claim-text-v1","keep_alive":"30s"}
        self.fingerprint=digest(json.dumps(self.identity,sort_keys=True).encode())
    def request(self,path,payload=None):
        return request_json(self.opener,self.base,path,payload)
    def prompt(self,text,query):
        if self.mode=="gemma2":
            return "task: search result | query: "+text if query else "title: none | text: "+text
        return "Instruct: Retrieve career evidence relevant to a job requirement.\nQuery: "+text if query else text
    def encode_media(self, items):
        """Items follow the Ollama multimodal embedding API: text/image/audio.
        The model digest and dimension remain identical to the text index."""
        if self.mode!="gemma2":
            raise ValueError("Selected model is not a validated multimodal encoder")
        if not items or len(items)>8:
            raise ValueError("Media batch must contain 1..8 inputs")
        result=self.request("/api/embed",{"model":self.model,"input":items,"truncate":False,
                                        "keep_alive":"30s"})["embeddings"]
        if len(result)!=len(items):raise RuntimeError("Embedding response length mismatch")
        out=[]
        for row in result:
            norm=math.sqrt(sum(x*x for x in row))
            if not norm or not math.isfinite(norm):raise RuntimeError("Invalid media embedding")
            out.append([x/norm for x in row])
        return out

    def encode(self,texts,query=False):
        result=[]
        for offset in range(0,len(texts),8):
            batch=texts[offset:offset+8]
            payload={"model":self.model,"input":[self.prompt(x,query) for x in batch],"truncate":False,
                     "keep_alive":"30s"}
            rows=self.request("/api/embed",payload)["embeddings"]
            if len(rows)!=len(batch): raise RuntimeError("Embedding response length mismatch")
            for row in rows:
                norm=math.sqrt(sum(x*x for x in row))
                if not norm or not math.isfinite(norm): raise RuntimeError("Invalid remote embedding")
                result.append([x/norm for x in row])
        return result

def make_encoder(model,revision,device):
    endpoint=os.environ.get("CAREER_EMBEDDING_URL")
    if endpoint:
        if "/" in model:
            from remote_hf_encoder import HFWorkerEncoder
            return HFWorkerEncoder(model,revision,endpoint)
        return OllamaEncoder(model,revision,endpoint)
    if os.environ.get("CAREER_REMOTE_ONLY")=="1":
        raise RuntimeError("Remote embedding endpoint required; local inference is disabled")
    from retrieve import LocalEncoder
    return LocalEncoder(model,revision,device)
