"""Private, loopback-only reranking service. No profile database or source files on this host."""
from __future__ import annotations
import argparse
import base64
import io
import urllib.parse
import gc
import importlib.metadata
import json
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

MODEL="Qwen/Qwen3-Reranker-0.6B"
REV="e61197ed45024b0ed8a2d74b80b4d909f1255473"
PROMPT="Retrieve career evidence that directly supports the job requirement."
LOCK=threading.Lock()
MODEL_OBJ=None
ACTIVE_KEY=None
EMBED_MODELS={
    "microsoft/harrier-oss-v1-0.6b":("f9b9dc8d367d443f2479d27aa5d8d2850c0774ee","float32","harrier"),
    "Qwen/Qwen3-VL-Embedding-2B":("9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda","bfloat16","qwen-vl"),
}
LAST_USE=0
DEVICE="mps"

def identity():
    return {"provider":"career-rerank-worker","model":MODEL,"revision":REV,"device":DEVICE,
            "sentence_transformers":importlib.metadata.version("sentence-transformers"),
            "transformers":importlib.metadata.version("transformers"),
            "torch":importlib.metadata.version("torch"),"prompt":PROMPT,"max_length":2048}

def clear_model():
    global MODEL_OBJ,ACTIVE_KEY
    MODEL_OBJ=None
    ACTIVE_KEY=None
    gc.collect()
    if DEVICE=="mps":
        import torch
        torch.mps.empty_cache()

def load():
    global MODEL_OBJ,ACTIVE_KEY
    if ACTIVE_KEY!=("rerank",MODEL):
        clear_model()
    if MODEL_OBJ is None:
        os.environ["HF_HUB_OFFLINE"]="1"
        os.environ["TRANSFORMERS_OFFLINE"]="1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"]="1"
        from huggingface_hub import snapshot_download
        from sentence_transformers import CrossEncoder
        path=snapshot_download(MODEL,revision=REV,local_files_only=True)
        MODEL_OBJ=CrossEncoder(path,device=DEVICE,trust_remote_code=False,local_files_only=True,max_length=2048,
                               prompts={"career":PROMPT},default_prompt_name="career")
        ACTIVE_KEY=("rerank",MODEL)
    return MODEL_OBJ

def embed_identity(name):
    rev,dtype,mode=EMBED_MODELS[name]
    return {"provider":"career-hf-worker","model":name,"revision":rev,"device":DEVICE,
            "dtype":dtype,"format":"claim-text-v1","prompt_protocol":mode+"-v1",
            "sentence_transformers":importlib.metadata.version("sentence-transformers"),
            "transformers":importlib.metadata.version("transformers"),"torch":importlib.metadata.version("torch")}

def load_embed(name):
    global MODEL_OBJ,ACTIVE_KEY
    rev,dtype,mode=EMBED_MODELS[name]
    if ACTIVE_KEY!=("embed",name):clear_model()
    if MODEL_OBJ is None:
        os.environ["HF_HUB_OFFLINE"]="1"
        os.environ["TRANSFORMERS_OFFLINE"]="1"
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer
        path=snapshot_download(name,revision=rev,local_files_only=True)
        kwargs={"device":DEVICE,"trust_remote_code":False,"local_files_only":True,
                "model_kwargs":{"dtype":dtype}}
        if mode=="qwen-vl":
            kwargs["model_kwargs"]["attn_implementation"]="sdpa"
        MODEL_OBJ=SentenceTransformer(path,**kwargs)
        ACTIVE_KEY=("embed",name)
    return MODEL_OBJ

def embed_payload(name,inputs,query):
    mode=EMBED_MODELS[name][2]
    items=[]
    for value in inputs:
        if isinstance(value,str):
            if not value.strip() or len(value)>20000:raise ValueError("invalid text")
            items.append({"text":value} if mode=="qwen-vl" else value)
        elif isinstance(value,dict) and mode=="qwen-vl":
            if set(value)-{"text","image"} or "image" not in value:raise ValueError("unsupported modality")
            from PIL import Image
            raw=base64.b64decode(value["image"],validate=True)
            if len(raw)>12*1024*1024:raise ValueError("image too large")
            with Image.open(io.BytesIO(raw)) as im:
                if im.width*im.height>16_000_000:raise ValueError("image too large")
                image=im.convert("RGB")
            item={"image":image}
            if "text" in value:
                if not isinstance(value["text"],str) or len(value["text"])>20000:raise ValueError("invalid text")
                item["text"]=value["text"]
            items.append(item)
        else:raise ValueError("unsupported input")
    model=load_embed(name)
    if mode=="harrier":
        result=model.encode(items,prompt="Instruct: Retrieve verified career evidence relevant to a job requirement or professional capability.\nQuery: " if query else "",normalize_embeddings=True,batch_size=4,show_progress_bar=False)
    else:
        fn=model.encode_query if query else model.encode_document
        result=fn(items,normalize_embeddings=True,batch_size=2,show_progress_bar=False)
    rows=[[float(x) for x in v] for v in result]
    if len(rows)!=len(items) or any(not row or not all(math.isfinite(x) for x in row) for row in rows):
        raise RuntimeError("invalid embedding")
    return rows

def idle():
    global MODEL_OBJ
    while True:
        time.sleep(20)
        with LOCK:
            if MODEL_OBJ is not None and time.monotonic()-LAST_USE>90:
                clear_model()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,status,data):
        body=json.dumps(data).encode()
        self.send_response(status);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        path=urllib.parse.urlsplit(self.path)
        if path.path=="/health":return self.reply(200,identity())
        if path.path=="/embed/health":
            name=urllib.parse.parse_qs(path.query).get("model",[""])[0]
            if name not in EMBED_MODELS:return self.reply(404,{"error":"unknown model"})
            from huggingface_hub import snapshot_download
            try:snapshot_download(name,revision=EMBED_MODELS[name][0],local_files_only=True)
            except Exception:return self.reply(404,{"error":"pinned snapshot not installed"})
            return self.reply(200,embed_identity(name))
        return self.reply(404,{"error":"unknown path"})
    def do_POST(self):
        global LAST_USE
        if self.path not in {"/rerank","/embed"}:return self.reply(404,{"error":"unknown path"})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=(24_000_000 if self.path=="/embed" else 2_000_000):raise ValueError("invalid request size")
            body=json.loads(self.rfile.read(n))
            if self.path=="/embed":
                name=body["model"]
                if name not in EMBED_MODELS or body["revision"]!=EMBED_MODELS[name][0]:raise ValueError("unapproved model")
                inputs=body["input"];query=body.get("query",False)
                if not isinstance(query,bool) or not isinstance(inputs,list) or not 1<=len(inputs)<=8:raise ValueError("invalid batch")
                with LOCK:
                    rows=embed_payload(name,inputs,query)
                    LAST_USE=time.monotonic()
                return self.reply(200,{"embeddings":rows,"identity":embed_identity(name)})
            query,docs=body["query"],body["documents"]
            if not isinstance(query,str) or not query.strip() or len(query)>16000:raise ValueError("invalid query")
            if not isinstance(docs,list) or not 1<=len(docs)<=120 or any(not isinstance(x,str) or len(x)>20000 for x in docs):
                raise ValueError("invalid documents")
            with LOCK:
                scores=[float(s) for s in load().predict([(query,x) for x in docs],batch_size=4,show_progress_bar=False)]
                LAST_USE=time.monotonic()
            if len(scores)!=len(docs) or not all(math.isfinite(s) for s in scores):raise RuntimeError("invalid scores")
            return self.reply(200,{"scores":scores,"identity":identity()})
        except (ValueError,KeyError,TypeError):
            return self.reply(400,{"error":"invalid input"})
        except Exception as e:
            return self.reply(503,{"error":type(e).__name__})

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=18471)
    p.add_argument("--device",default="mps",choices=["mps","cpu"])
    p.add_argument("--download",action="store_true")
    a=p.parse_args();DEVICE=a.device
    if a.download:
        from huggingface_hub import snapshot_download
        snapshot_download(MODEL,revision=REV)
        print("Pinned reranker snapshot ready")
    else:
        threading.Thread(target=idle,daemon=True).start()
        ThreadingHTTPServer(("127.0.0.1",a.port),Handler).serve_forever()
