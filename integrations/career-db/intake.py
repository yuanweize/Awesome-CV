"""One-folder intake. All files remain private and unapproved."""
from __future__ import annotations
import argparse
import io
import json
import mimetypes
import os
import re
import stat
import zipfile
from pathlib import Path
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
from import_profile import ROOT, HERE, connect, digest

TEXT={".txt",".md",".rst",".csv",".tsv",".json",".yaml",".yml",".log",".tex",".rtf",".html",".htm"}
DOC={".pdf",".docx",".xlsx"}
MEDIA={".png",".jpg",".jpeg",".webp",".gif",".tiff",".bmp",".heic",".wav",".mp3",".m4a",".flac",".ogg",".mp4",".mov",".webm"}
ALLOWED=TEXT|DOC|MEDIA
SENSITIVE=re.compile(r"(^|[_. -])(passwords?|credentials?|secrets?|tokens?|private[_. -]?key|id_rsa|id_ed25519)([_. -]|$)",re.I)
IGNORED={"node_modules","__pycache__","vendor","dist","build","target","venv"}
MAX_BYTES=128*1024*1024
MAX_TEXT=8_000_000

class TextHTML(HTMLParser):
    def __init__(self):super().__init__();self.parts=[];self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in {"script","style"}:self.hidden+=1
        if tag in {"p","br","div","li","tr","h1","h2","h3"}:self.parts.append("\n")
    def handle_endtag(self,tag):
        if tag in {"script","style"}:self.hidden=max(0,self.hidden-1)
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)

def checked_zip(data):
    z=zipfile.ZipFile(io.BytesIO(data))
    if sum(x.file_size for x in z.infolist())>256*1024*1024:
        z.close();raise ValueError("archive expansion limit")
    return z

def extract(data:bytes,suffix:str):
    try:
        if suffix in MEDIA:return None,"pending_multimodal","Media preserved; model-specific ingestion required"
        if suffix==".pdf":
            from pypdf import PdfReader
            r=PdfReader(io.BytesIO(data))
            if r.is_encrypted:return None,"needs_password","Encrypted PDF"
            pages=[]
            for i,page in enumerate(r.pages,1):
                pages.append(f"[page {i}]\n"+(page.extract_text() or ""))
            text="\n\n".join(pages)
            if not any(re.sub(r"\[page \d+\]","",p).strip() for p in pages):
                return None,"needs_ocr","PDF contains no extractable text"
        elif suffix==".docx":
            with checked_zip(data) as z:
                tree=ET.fromstring(z.read("word/document.xml"))
                ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                text="\n".join("".join(t.text or "" for t in p.findall(".//w:t",ns)) for p in tree.findall(".//w:p",ns))
        elif suffix==".xlsx":
            import openpyxl
            with checked_zip(data):pass
            w=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=True)
            try:
                lines=[]; total=0
                for sheet in w:
                    lines.append("[sheet: "+sheet.title+"]")
                    for row in sheet.iter_rows(values_only=True):
                        line="\t".join("" if v is None else str(v) for v in row)
                        total+=len(line)+1
                        if total>MAX_TEXT:raise ValueError("extraction limit")
                        lines.append(line)
                text="\n".join(lines)
            finally:w.close()
        else:
            text=data.decode("utf-8-sig")
            if suffix in {".html",".htm"}:
                parser=TextHTML();parser.feed(text);text="".join(parser.parts)
        if len(text)>MAX_TEXT:return None,"needs_review","Extracted text exceeds configured limit; raw file preserved"
        return text,"extracted" if text.strip() else "needs_review",""
    except Exception as e:
        return None,"needs_review",type(e).__name__+": "+str(e)[:200]

def candidate_paths(folder:Path):
    for p in sorted(folder.rglob("*")):
        rel=p.relative_to(folder)
        if any(x.startswith(".") or x in IGNORED or SENSITIVE.search(x) for x in rel.parts):continue
        if p.is_symlink() or not p.is_file():continue
        if p.suffix.lower() not in ALLOWED:continue
        if not p.resolve().is_relative_to(folder):continue
        yield p,rel.as_posix()

def intake(conn,folder:Path,collection:str):
    folder=folder.expanduser().resolve(strict=True)
    if not folder.is_dir():raise ValueError("Choose a folder containing career evidence")
    if folder==Path.home() or folder==Path("/"):raise ValueError("Choose a dedicated evidence folder, not the entire home or filesystem")
    result={"files":0,"new_blobs":0,"statuses":{},"skipped_oversize":0,"collection":collection}
    with conn.cursor() as cur:
        cur.execute((HERE/"schema.sql").read_text())
        for path,rel in candidate_paths(folder):
            if path.stat().st_size>MAX_BYTES:
                result["skipped_oversize"]+=1;continue
            # Open without following a swapped final symlink.
            fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
            with os.fdopen(fd,"rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):continue
                data=f.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:
                result["skipped_oversize"]+=1;continue
            sha=digest(data); source_id=digest(json.dumps([collection,rel,sha],ensure_ascii=False).encode())
            cur.execute("SELECT extraction_status FROM career.intake_blob WHERE sha256=%s",(sha,))
            row=cur.fetchone()
            if row:
                status=row[0]
            else:
                text,status,detail=extract(data,path.suffix.lower())
                cur.execute("INSERT INTO career.intake_blob(sha256,size_bytes,raw_content,media_type,extracted_text,extraction_status,extraction_detail) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",(sha,len(data),data,mimetypes.guess_type(path.name)[0] or "application/octet-stream",text,status,detail))
                result["new_blobs"]+=cur.rowcount
            cur.execute("INSERT INTO career.intake_source(source_id,collection,relative_path,sha256) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",(source_id,collection,rel,sha))
            result["files"]+=1
            result["statuses"][status]=result["statuses"].get(status,0)+1
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path);p.add_argument("--collection",default="career-inbox")
    a=p.parse_args()
    with connect(ROOT,os.environ.get("CAREER_DATABASE_URL")) as conn:
        result=intake(conn,a.folder,a.collection)
    print(json.dumps(result,indent=2))
    print("Next: connect the Career MCP and ask your agent to initialize/update your profile from intake. No source has been promoted into a CV claim.")

if __name__=="__main__":main()
