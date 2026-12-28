"""Generate the README figure from committed non-private benchmark results."""
from pathlib import Path
import json
from html import escape
ROOT=Path(__file__).resolve().parents[2]
BASE=Path(__file__).resolve().parent
def read(name,branch):
 d=json.loads((BASE/name).read_text());return d["metrics"][branch]
rows=[
 ("BM25",read("qwen4b.json","bm25"),"#8b99a8"),
 ("Harrier 0.6B · dense",read("harrier.json","dense"),"#55758a"),
 ("Gemma 2 BF16 · dense",read("gemma2-bf16.json","dense"),"#55758a"),
 ("Qwen3 VL 2B · dense",read("qwen-vl2b.json","dense"),"#55758a"),
 ("Qwen3 4B Q8 · dense",read("qwen4b.json","dense"),"#55758a"),
 ("Qwen3 8B Q8 · dense",read("qwen8b-q8.json","dense"),"#0f766e"),
 ("Qwen3 4B · hybrid",read("qwen4b.json","hybrid"),"#55758a"),
 ("Qwen3 4B · rank fusion",read("qwen4b-reranked.json","fusion"),"#55758a"),
]
W=1000; H=542
out=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="title description">',
'<title id="title">Career evidence retrieval benchmark</title>',
'<desc id="description">Comparison of Recall at 5 and nDCG at 5 on 20 positive requirements across four fictional profiles. Dense Qwen8B has the highest nDCG in this fixture.</desc>',
'<rect width="1000" height="542" rx="14" fill="#ffffff"/>',
'<g font-family="system-ui, -apple-system, Segoe UI, sans-serif">',
'<text x="30" y="36" font-size="21" font-weight="650" fill="#1e293b">Career evidence retrieval</text>',
'<text x="30" y="58" font-size="13" fill="#526477">4 fictional profiles · 48 documents · 20 positive requirements · top 5</text>',
'<text x="310" y="93" font-size="14" font-weight="650" fill="#1e293b">Recall@5</text>',
'<text x="660" y="93" font-size="14" font-weight="650" fill="#1e293b">nDCG@5</text>']
for x0 in (310,660):
 for t in (0,.25,.5,.75,1):
  x=x0+t*260
  out.append(f'<line x1="{x}" x2="{x}" y1="108" y2="468" stroke="#e2e8f0" stroke-width="1"/>')
  out.append(f'<text x="{x}" y="485" font-size="10" text-anchor="middle" fill="#64748b">{int(t*100)}%</text>')
for i,(label,m,color) in enumerate(rows):
 y=117+i*44
 out.append(f'<text x="30" y="{y+17}" font-size="14" fill="#243548">{escape(label)}</text>')
 for x0,k in ((310,"recall"),(660,"ndcg")):
  v=m[k]
  out.append(f'<rect x="{x0}" y="{y}" width="{260*v:.1f}" height="22" rx="3" fill="{color}"/>')
  out.append(f'<text x="{x0+260*v+7:.1f}" y="{y+16}" font-size="12" font-weight="600" fill="#334155">{v*100:.2f}%</text>')
out+=['<text x="30" y="516" font-size="12" fill="#526477">Synthetic, author-labeled fixture. Ranking metrics are not hiring accuracy or proof of skills.</text>','</g></svg>']
(ROOT/"docs/assets/career-retrieval-benchmark.svg").write_text("\n".join(out)+"\n")
