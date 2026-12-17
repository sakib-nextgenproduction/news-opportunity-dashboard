#!/usr/bin/env python3
"""Make the self-contained public page (data + workbooks inlined, browser downloads, per-browser statuses).
Input: site/index.html, site/data/bundle.json, site/workbooks/*.json. Output: public/index.html"""
import json, glob, os, re
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
s = (ROOT / 'site/index.html').read_text()
b = json.loads((ROOT / 'site/data/bundle.json').read_text())
wbs = {'workbooks/' + os.path.basename(p): json.load(open(p)) for p in glob.glob(str(ROOT / 'site/workbooks/*.json'))}
payload = json.dumps({'bundle': b, 'wb': wbs}, ensure_ascii=False).replace('<', '\\u003c')
R = [
 ("<script>\n{\nconst $=", "<script id=\"data\" type=\"application/json\">" + payload + "</script>\n<script>\n{\nconst EMB=JSON.parse(document.getElementById('data').textContent);\nconst $="),
 ("""    const r=await fetch('data/bundle.json',{cache:'no-cache'});if(!r.ok)throw new Error('HTTP '+r.status);
    D=await r.json();""", "    D=EMB.bundle;"),
 ("""    const r=await fetch(o.workbook.file,{cache:'no-cache'});if(!r.ok)throw {code:'fetch',message:'HTTP '+r.status};
    const j=await r.json();""", "    const j=EMB.wb[o.workbook.file];if(!j)throw {message:'workbook missing'};"),
 ("let D=null,status={},db=null,dl=null,", "const dl={save:async({filename,data})=>{const blob=data instanceof Blob?data:new Blob([data],{type:'text/csv'});const u=URL.createObjectURL(blob);const a=document.createElement('a');a.href=u;a.download=filename;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),2000);return {status:'saved'}}};\nlet D=null,status={},db=null,"),
 ("""  dl=await window.claude?.use?.('downloads').catch(()=>null)||null;
  db=await window.claude?.use?.('db').catch(()=>null)||null;""", ""),
 ("""  else rm.textContent='Sign in to request a refresh. Daily refresh runs at 07:00 UK.';""", """  else rm.textContent='This page is republished automatically after the daily 07:00 UK refresh.';"""),
 ("Status changes are saved for the whole team.", "Status changes are saved in this browser."),
 ("Preview only: saving imports needs editor access.", "Preview only: imports are saved in the internal dashboard."),
]
for a, c in R:
    assert a in s, a[:60]
    s = s.replace(a, c, 1)
s = re.sub(r'<meta name="claude:search"[^>]*>\n?', '', s)
assert 'claude.use' not in s
out = ROOT / 'public'; out.mkdir(exist_ok=True)
(out / 'index.html').write_text(s)
(out / '.nojekyll').write_text('')
import sys
if '--root' in sys.argv:
    (ROOT / 'index.html').write_text(s)
print('public/index.html', len(s) // 1024, 'KB')
