"""Small fixed synthetic visual-document retrieval test; not an OCR accuracy benchmark."""
import argparse,base64,io,json,math,statistics,time
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
from remote_encoder import make_encoder
from public_benchmark import cosine
from benchmark import scores
from import_profile import digest

def page(doc):
    im=Image.new("RGB",(1100,760),"#ffffff");d=ImageDraw.Draw(im)
    try:
        regular=ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf",28)
        title=ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf",42)
        small=ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf",22)
    except OSError:
        regular=ImageFont.load_default(size=28);title=ImageFont.load_default(size=42);small=ImageFont.load_default(size=22)
    d.rectangle((0,0,1100,146),fill="#21364b");d.text((45,30),doc["title"],font=title,fill="white")
    d.text((48,96),doc["subtitle"],font=small,fill="#dbeafe")
    for i,line in enumerate(doc["lines"]):
        y=190+i*64;d.ellipse((48,y+8,60,y+20),fill="#0f766e");d.text((76,y),line,font=regular,fill="#172433")
    d.rectangle((45,470,1055,690),outline="#9aabbb",width=3)
    s=doc["shape"];color="#166779"
    if s=="robot":
        d.line([(350,650),(350,580),(480,520),(590,600),(710,550)],fill=color,width=24,joint="curve")
        for x,y in [(350,580),(480,520),(590,600)]:d.ellipse((x-17,y-17,x+17,y+17),fill="#e1a45a")
        d.rectangle((300,650,430,672),fill="#526477")
    elif s=="logic":
        for y in (515,570,625):
            d.line((300,y,800,y),fill=color,width=4);d.rectangle((425,y-16,465,y+16),fill="white",outline=color,width=4);d.ellipse((690,y-19,728,y+19),outline=color,width=4)
    elif s=="pcb":
        d.rectangle((365,500,745,666),fill="#166b54",outline="#d5aa60",width=4)
        d.rectangle((495,535,620,630),fill="#27313a")
        for y in range(510,655,20):d.line((380,y,490,y),fill="#d9b477",width=3);d.line((625,y,730,y),fill="#d9b477",width=3)
    elif s=="wave":
        pts=[(x,580+int(60*math.sin(x/22))) for x in range(250,850)];d.line(pts,fill=color,width=6)
    elif s=="chart":
        for i,v in enumerate([20,75,60,130,45,38]):d.rectangle((310+i*78,660-v,365+i*78,660),fill=color)
    elif s=="blocks":
        for x in (350,490,630):d.rectangle((x,530,x+110,625),outline=color,width=5)
        d.line((460,578,490,578),fill=color,width=5);d.line((600,578,630,578),fill=color,width=5)
    elif s=="table":
        for x in (300,470,640,810):d.line((x,520,x,655),fill=color,width=3)
        for y in (520,565,610,655):d.line((300,y,810,y),fill=color,width=3)
    else:
        d.rectangle((360,520,550,650),outline=color,width=4);d.rectangle((550,520,740,650),outline=color,width=4)
        for y in (550,580,610):d.line((380,y,530,y),fill=color,width=3);d.line((570,y,720,y),fill=color,width=3)
    b=io.BytesIO();im.save(b,format="PNG");return b.getvalue()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--model",required=True);p.add_argument("--model-revision",required=True);p.add_argument("--fixture",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    a=p.parse_args();raw=a.fixture.read_bytes();data=json.loads(raw);enc=make_encoder(a.model,a.model_revision,"mps")
    images={x["id"]:page(x) for x in data["documents"]};vectors={}
    for k,img in images.items():vectors[k]=enc.encode_media([{"image":base64.b64encode(img).decode()}])[0]
    rows=[]
    for q in data["queries"]:
        start=time.perf_counter();v=enc.encode([q["text"]],query=True)[0]
        ranked=sorted(vectors,key=lambda k:(-cosine(v,vectors[k]),k));expected=set(q["relevant"])
        m=scores(ranked,expected,3);m["recall_at_1"]=float(ranked[0] in expected)
        rows.append({"query":q["text"],"relevant":q["relevant"],"top3":ranked[:3],"metrics":m,"seconds":time.perf_counter()-start})
    result={"model":enc.identity,"fixture_sha256":digest(raw),"page_hashes":{k:digest(v) for k,v in images.items()},"documents":len(images),"queries":len(rows),"metrics":{k:round(statistics.mean(r["metrics"][k] for r in rows),4) for k in rows[0]["metrics"]},"median_query_seconds":statistics.median(r["seconds"] for r in rows),"results":rows,"limitations":"Synthetic eight-page author-labeled visual retrieval test, not independent OCR or factual extraction accuracy. All input is rendered images, without text metadata."}
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print("VISUAL",json.dumps({k:result[k] for k in ("documents","queries","metrics","median_query_seconds")}))
if __name__=="__main__":main()
