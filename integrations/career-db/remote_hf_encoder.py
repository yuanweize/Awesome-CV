"""Client for the allowlisted, loopback-only Sentence Transformers worker."""
import json, math, urllib.parse
from import_profile import digest
from remote_encoder import NoRedirect, request_json

class HFWorkerEncoder:
    def __init__(self,model,revision,endpoint):
        u=urllib.parse.urlsplit(endpoint)
        if u.username or u.password or u.query or u.fragment or u.path not in ("","/"):
            raise ValueError("Invalid inference origin")
        if u.scheme!="https" and not (u.scheme=="http" and u.hostname in {"127.0.0.1","localhost","::1"}):
            raise ValueError("Use a trusted loopback tunnel or HTTPS")
        self.base=endpoint.rstrip("/")
        self.model=model;self.revision=revision
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        self.identity=self.request("/embed/health?"+urllib.parse.urlencode({"model":model}))
        if self.identity["model"]!=model or self.identity["revision"]!=revision:
            raise RuntimeError("Remote HF model identity mismatch")
        self.fingerprint=digest(json.dumps(self.identity,sort_keys=True).encode())
    def request(self,path,payload=None):
        return request_json(self.opener,self.base,path,payload)
    def encode(self,texts,query=False):
        result=[]
        for i in range(0,len(texts),8):
            batch=texts[i:i+8]
            r=self.request("/embed",{"model":self.model,"revision":self.revision,"input":batch,"query":query})
            if r["identity"]!=self.identity or len(r["embeddings"])!=len(batch):raise RuntimeError("Remote embedding integrity failure")
            for row in r["embeddings"]:
                norm=math.sqrt(sum(v*v for v in row))
                if not norm or not math.isfinite(norm):raise RuntimeError("Invalid vector")
                result.append([v/norm for v in row])
        return result
    def encode_media(self,items):return self.encode(items,query=False)
