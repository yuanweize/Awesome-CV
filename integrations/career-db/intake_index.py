"""Index source documents and native media in the same private database.

No source is promoted to a career claim. Unsupported conversions are reported, not hidden.
"""
from __future__ import annotations
import argparse
import base64
import collections
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from import_profile import ROOT,HERE,connect,digest
from discovery import split_text
from remote_encoder import make_encoder
from retrieve import vec_literal

VERSION="intake-v1"
MAX_MEDIA=12*1024*1024

def b64(data):return base64.b64encode(data).decode("ascii")

def ffmpeg_executable():
    candidate=shutil.which("ffmpeg")
    if candidate:
        try:
            if subprocess.run([candidate,"-version"],capture_output=True,timeout=5).returncode==0:
                return candidate
        except (OSError,subprocess.TimeoutExpired):pass
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def media_inputs(data,media,relative_path):
    if media=="application/pdf":
        import io
        import pypdfium2 as pdfium
        doc=pdfium.PdfDocument(data)
        out=[]
        try:
            if len(doc)>100:
                raise ValueError("PDF page-image indexing exceeds 100-page batch limit; split into reviewed volumes")
            for i,page in enumerate(doc):
                bitmap=page.render(scale=1.5)
                try:
                    img=bitmap.to_pil().convert("RGB")
                    img.thumbnail((1200,1200))
                    buffer=io.BytesIO();img.save(buffer,format="PNG")
                    raw=buffer.getvalue()
                    out.append(("pdf_page",i,{"image":b64(raw)},None,digest(raw)))
                finally:
                    bitmap.close();page.close()
        finally:doc.close()
        return out
    if media in {"image/png","image/jpeg","image/webp","image/bmp","image/gif"}:
        if len(data)>MAX_MEDIA:raise ValueError("Image too large for native API; resize in a reviewed preprocessing step")
        return [("image",0,{"image":b64(data)},None,digest(data))]
    if media in {"audio/wav","audio/x-wav"} and len(data)<=MAX_MEDIA:
        return [("audio",0,{"audio":b64(data)},None,digest(data))]
    if not (media.startswith("audio/") or media.startswith("video/")):
        return []
    ffmpeg=ffmpeg_executable()
    suffix=Path(relative_path).suffix or ".bin"
    out=[]
    with tempfile.TemporaryDirectory(prefix="career-media-") as tmp:
        base=Path(tmp);source=base/("input"+suffix);source.write_bytes(data)
        # Video is represented as sampled frames, not a native full-video embedding.
        if media.startswith("video/"):
            subprocess.run([ffmpeg,"-nostdin","-hide_banner","-loglevel","error","-i",str(source),
                            "-vf","fps=1/10,scale=768:-2","-frames:v","30",str(base/"frame-%04d.jpg")],
                           check=True,timeout=120,capture_output=True)
            for i,p in enumerate(sorted(base.glob("frame-*.jpg"))):
                raw=p.read_bytes();out.append(("video_frame",i,{"image":b64(raw)},None,digest(raw)))
        audio=subprocess.run([ffmpeg,"-nostdin","-hide_banner","-loglevel","error","-i",str(source),"-vn",
                              "-ac","1","-ar","16000","-t","300","-f","segment","-segment_time","30",
                              str(base/"audio-%04d.wav")],timeout=120,capture_output=True)
        if media.startswith("audio/") and audio.returncode:raise ValueError("Audio decoding failed")
        for i,p in enumerate(sorted(base.glob("audio-*.wav"))):
            raw=p.read_bytes()
            if len(raw)<=MAX_MEDIA:out.append(("audio_segment",i,{"audio":b64(raw)},None,digest(raw)))
    return out

def index(conn,encoder,collection=None):
    counts=collections.Counter();errors=[]
    with conn.cursor() as cur:
        cur.execute((HERE/"schema.sql").read_text())
        cur.execute("""SELECT DISTINCT ON(b.sha256) b.sha256,b.raw_content,b.media_type,b.extracted_text,s.relative_path
                       FROM career.intake_source s JOIN career.intake_blob b USING(sha256)
                       WHERE (%s::text IS NULL OR s.collection=%s)
                       AND (%s::text IS NOT NULL OR s.collection NOT LIKE 'synthetic-%%')
                       AND s.review_status<>'excluded' ORDER BY b.sha256,s.source_id""",(collection,collection,collection))
        records=cur.fetchall()
        for sha,blob,media,text,path in records:
            counts["sources"]+=1
            rows=[]
            if text:
                for i,chunk in enumerate(split_text(text)):
                    rows.append(("text",i,chunk,chunk,digest(chunk.encode())))
            try:
                rows.extend(media_inputs(bytes(blob),media,path))
            except Exception as e:
                errors.append({"source_sha256":sha,"status":"media_pending","reason":type(e).__name__+": "+str(e)[:160]})
            if not rows:
                counts["pending"]+=1;continue
            for modality,i,payload,excerpt,input_hash in rows:
                representation=VERSION+":"+modality
                cur.execute("SELECT input_sha256 FROM career.intake_embedding WHERE sha256=%s AND representation=%s AND chunk_no=%s AND model_fingerprint=%s",
                            (sha,representation,i,encoder.fingerprint))
                found=cur.fetchone()
                if found:
                    if found[0]!=input_hash:raise RuntimeError("Input changed without representation version bump")
                    counts["cached"]+=1;continue
                try:
                    v=encoder.encode([payload])[0] if modality=="text" else encoder.encode_media([payload])[0]
                    cur.execute("INSERT INTO career.intake_embedding VALUES(%s,%s,%s,%s,%s,%s,%s::vector,%s)",
                                (sha,representation,i,encoder.fingerprint,input_hash,len(v),vec_literal(v),excerpt))
                    counts[modality]+=1
                except Exception as e:
                    # Inference failures are explicit; DB errors must abort the transaction.
                    if getattr(e,"sqlstate",None):raise
                    errors.append({"source_sha256":sha,"representation":representation,"chunk":i,"reason":type(e).__name__})
    return {"counts":dict(counts),"errors":errors,"model":encoder.identity,"assessment":"discovery_only","coverage_policy":"PDF: up to 100 pages per source; video: at most 30 frames sampled every 10 seconds; audio/video audio: first 300 seconds, 30-second segments; native WAV up to API limits. Source bytes always retained."}

def search(conn,encoder,query,limit=8,collection=None):
    v=vec_literal(encoder.encode([query],query=True)[0])
    with conn.cursor() as cur:
        cur.execute("""SELECT s.source_id,s.relative_path,e.sha256,e.representation,e.chunk_no,e.excerpt,1-(e.embedding <=> %s::vector)
        FROM career.intake_embedding e JOIN LATERAL
          (SELECT source_id,relative_path FROM career.intake_source s WHERE s.sha256=e.sha256 AND s.review_status<>'excluded'
           AND (%s::text IS NULL OR s.collection=%s) AND (%s::text IS NOT NULL OR s.collection NOT LIKE 'synthetic-%%')
           ORDER BY source_id LIMIT 1) s ON true
        WHERE e.model_fingerprint=%s AND e.dimension=%s
        ORDER BY e.embedding <=> %s::vector,e.sha256,e.representation,e.chunk_no LIMIT %s""",
        (v,collection,collection,collection,encoder.fingerprint,len(v.split(",")),v,limit))
        return [{"source_id":r[0],"relative_path":r[1],"sha256":r[2],"representation":r[3],"chunk":r[4],"excerpt":r[5],"cosine":float(r[6]),"assessment":"discovery_only","cv_eligible":False} for r in cur.fetchall()]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",required=True);p.add_argument("--model-revision",required=True);p.add_argument("--device",default="mps")
    p.add_argument("action",choices=["index","search"]);p.add_argument("--collection");p.add_argument("--query");p.add_argument("--limit",type=int,default=5)
    a=p.parse_args()
    enc=make_encoder(a.model,a.model_revision,a.device)
    with connect(ROOT,os.environ.get("CAREER_DATABASE_URL")) as c:
        if a.action=="index":result=index(c,enc,a.collection)
        else:
            if not a.query or not 1<=a.limit<=50:p.error("search requires a query and limit 1..50")
            result=search(c,enc,a.query,a.limit,a.collection)
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":main()
