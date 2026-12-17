#!/usr/bin/env python3
"""Write data/demand_<today>.json: Google Trends from collector-data/trends/latest.json (when newer),
Google UK SERP observations carried over from the previous demand file with their own check date.
Pass --serp-file path.json to replace SERP observations for some keywords (from a Chrome check)."""
import json, glob, sys, datetime as dt
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
today = dt.date.today().isoformat()
prev_files = sorted(glob.glob(str(ROOT / 'data' / 'demand_*.json')))
prev = json.load(open(prev_files[-1])) if prev_files else {'keywords': {}, 'method': {}}
opps = {o['id']: o for o in json.load(open(ROOT / 'data' / 'opportunities.json'))}
tr_path = ROOT / 'collector-data' / 'trends' / 'latest.json'
tr = json.load(open(tr_path)) if tr_path.exists() else {'keywords': {}}
out = {'checked_on': tr.get('checked_on') or prev.get('checked_on'), 'method': prev.get('method', {}), 'keywords': {}}
serp_new = json.load(open(sys.argv[sys.argv.index('--serp-file') + 1])) if '--serp-file' in sys.argv else {}
for oid in opps:
    old = prev['keywords'].get(oid, {})
    k = {}
    t = tr['keywords'].get(oid)
    if t and t.get('trend_kw', '').lower() == opps[oid]['keyword'].lower():
        k.update({x: t.get(x) for x in ('trend_kw', 'weeks', 'avg12m', 'last4w', 'prior', 'zero_weeks')})
        k['trends_checked_on'] = tr.get('checked_on')
    elif old.get('trend_kw', '').lower() == opps[oid]['keyword'].lower():
        k.update({x: old.get(x) for x in ('trend_kw', 'weeks', 'avg12m', 'last4w', 'prior', 'zero_weeks', 'trends_checked_on')})
    s = serp_new.get(oid) or {x: old.get(x) for x in ('serp_kw', 'aio', 'top', 'paa', 'note', 'portfolio_ranking') if old.get(x) is not None}
    if s.get('serp_kw'):
        k.update(s)
        k['serp_checked_on'] = today if oid in serp_new else old.get('serp_checked_on') or prev.get('checked_on')
    out['keywords'][oid] = k
json.dump(out, open(ROOT / 'data' / f'demand_{today}.json', 'w'), indent=1, ensure_ascii=False)
print('wrote', f'demand_{today}.json', 'trends:', sum(1 for v in out['keywords'].values() if v.get('weeks') is not None), 'serp:', sum(1 for v in out['keywords'].values() if v.get('serp_kw')))
