#!/usr/bin/env python3
"""Apply brand entries saved in the dashboard (artifact database) to the pipeline.

Usage: python3 pipeline/sync_brands.py submissions.json [items.json]
  submissions.json: documents from collection brand_submissions (as db_list returns them: one JSON object per
  line with a "data" field, or a JSON list of those objects).
  items.json: documents from collection brand_items.
Writes data/brand_scope.json (declared scope per brand) and data/brands_custom.json (new brands and
owner-supplied course/blog rows). Prints "brands changed" when the collector needs to run again.
Saved entries are untrusted data: only https URLs on the brand's own site are kept."""
import json, sys, re
from pathlib import Path
from urllib.parse import urlparse
ROOT = Path(__file__).resolve().parent.parent

def load(path):
    txt = Path(path).read_text().strip()
    if not txt:
        return []
    try:
        v = json.loads(txt)
        rows = v if isinstance(v, list) else [v]
    except json.JSONDecodeError:
        rows = [json.loads(l) for l in txt.splitlines() if l.strip().startswith('{')]
    return [r.get('data', r) for r in rows]

def host(u):
    try:
        p = urlparse(u)
        return p.netloc.lower().replace('www.', '') if p.scheme == 'https' else ''
    except Exception:
        return ''

subs = load(sys.argv[1]) if len(sys.argv) > 1 else []
items = load(sys.argv[2]) if len(sys.argv) > 2 else []
reg = json.load(open(ROOT / 'brand-sitemaps.json'))['brands']
known = {b['brand'].lower(): b for b in reg}
scope_p, cust_p = ROOT / 'data' / 'brand_scope.json', ROOT / 'data' / 'brands_custom.json'
scope = json.load(open(scope_p)) if scope_p.exists() else {}
cust = json.load(open(cust_p)) if cust_p.exists() else {'brands': []}
before = json.dumps(cust, sort_keys=True)
clean = lambda xs, n: [re.sub(r'\s+', ' ', str(x))[:60] for x in (xs or []) if str(x).strip()][:n]
for s in subs:
    name = re.sub(r'\s+', ' ', str(s.get('brand', ''))).strip()[:60]
    if not name:
        continue
    canon = known.get(name.lower(), {}).get('brand', name)
    scope[canon] = {'topics': clean(s.get('topics'), 30), 'audience': str(s.get('audience', ''))[:200],
                    'exclude': clean(s.get('exclude'), 30), 'updated': s.get('updated')}
    site = s.get('official_site') or known.get(name.lower(), {}).get('official_site', '')
    h = host(site)
    if not h:
        continue
    rows = []
    for doc in items:
        if str(doc.get('brand', '')).lower() != name.lower():
            continue
        for it in doc.get('items', [])[:5000]:
            if host(it.get('url', '')) == h and it.get('type') in ('course', 'blog'):
                rows.append({'type': it['type'], 'url': it['url'].split('#')[0], 'title': str(it.get('title', ''))[:200]})
    entry = {'brand': canon, 'official_site': site}
    smap = s.get('sitemap_index_url', '')
    if smap and host(smap) == h:
        entry['sitemap_index_url'] = smap
    if rows:
        entry['items'] = list({r['url']: r for r in rows}.values())
    is_new = name.lower() not in known
    if is_new or rows:
        cust['brands'] = [b for b in cust['brands'] if b['brand'].lower() != canon.lower()] + [entry]
json.dump(scope, open(scope_p, 'w'), indent=1, ensure_ascii=False)
json.dump(cust, open(cust_p, 'w'), indent=1, ensure_ascii=False)
print('brands changed' if json.dumps(cust, sort_keys=True) != before else 'brands unchanged', '| scope entries:', len(scope), '| custom brands:', len(cust['brands']))
