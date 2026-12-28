"""Emit a restricted local runtime configuration for the shell wrapper."""
import json
import sys
from pathlib import Path
ALLOWED={"CAREER_EMBEDDING_URL","CAREER_EMBEDDING_MODEL","CAREER_EMBEDDING_REVISION",
         "CAREER_DISCOVERY_EMBEDDING_MODEL","CAREER_DISCOVERY_EMBEDDING_REVISION",
         "CAREER_RERANKER_URL","CAREER_RERANKER_MODEL","CAREER_RERANKER_REVISION","CAREER_MODEL_DEVICE",
         "CAREER_DISABLE_RERANK","CAREER_REMOTE_ONLY"}
p=Path(sys.argv[1])
if p.exists():
    d=json.loads(p.read_text())
    for k,v in d.items():
        if k not in ALLOWED or not isinstance(v,str) or "\n" in v or "\r" in v:raise ValueError("Invalid runtime configuration")
        print(k+"="+v)
