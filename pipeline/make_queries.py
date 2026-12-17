#!/usr/bin/env python3
"""Regenerate data/queries.txt (crawler search terms) and data/trends_keywords.json from data/opportunities.json."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
O = json.load(open(ROOT / 'data' / 'opportunities.json'))
Q = []
for o in O:
    Q.append([o['id'] + ':c', 'c', o['course_terms']])
    Q.append([o['id'] + ':b', 'b', o['blog_terms']])
    for i, s in enumerate(o['cluster']['supporting']):
        Q.append([o['id'] + ':s' + str(i + 1), 'b', s['terms']])
q = ';'.join(x[0] + '|' + x[1] + '|' + ','.join(f'{p}:{w}' for p, w in x[2]) for x in Q)
old = (ROOT / 'data' / 'queries.txt').read_text() if (ROOT / 'data' / 'queries.txt').exists() else ''
(ROOT / 'data' / 'queries.txt').write_text(q)
json.dump({o['id']: o['keyword'] for o in O}, open(ROOT / 'data' / 'trends_keywords.json', 'w'), indent=1)
print('queries changed' if q != old else 'queries unchanged', len(Q))
