#!/usr/bin/env python3
"""Regenerate data/queries.txt (crawler search terms) and data/trends_keywords.json.

Sources: data/opportunities.json (keyword suggestions), data/course_ideas.json (potential new
courses: checks whether a brand already sells something similar, and fetches Google Trends), and
data/news_enrich_*.json (stories from the last 4 days that name course terms: the collector finds
and checks the best matching course page per brand)."""
import datetime
import glob
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
D = ROOT / 'data'
O = json.load(open(D / 'opportunities.json'))
Q = []
for o in O:
    Q.append([o['id'] + ':c', 'c', o['course_terms']])
    Q.append([o['id'] + ':b', 'b', o['blog_terms']])
    for i, s in enumerate(o['cluster']['supporting']):
        Q.append([o['id'] + ':s' + str(i + 1), 'b', s['terms']])
IDEAS = json.load(open(D / 'course_ideas.json')).get('ideas', []) if (D / 'course_ideas.json').exists() else []
for i in IDEAS:
    if i.get('course_terms'):
        Q.append(['idea-' + i['id'] + ':c', 'c', i['course_terms']])
# stories: newest enrichment wins; only stories published in the last 4 days
news = {}
for p in sorted(glob.glob(str(D / 'news_ingest_*.json'))):
    for it in json.load(open(p))['items']:
        import hashlib
        news[hashlib.sha1(it['url'].encode()).hexdigest()[:10]] = it['published']
enr = {}
for p in sorted(glob.glob(str(D / 'news_enrich_*.json'))):
    enr.update(json.load(open(p)).get('stories', {}))
cut = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=4)).isoformat()
for sid, e in sorted(enr.items()):
    if e.get('course_terms') and news.get(sid, '') >= cut[:19]:
        Q.append(['news-' + sid + ':c', 'c', e['course_terms']])
q = ';'.join(x[0] + '|' + x[1] + '|' + ','.join(f'{p}:{w}' for p, w in x[2]) for x in Q)
old = (D / 'queries.txt').read_text() if (D / 'queries.txt').exists() else ''
(D / 'queries.txt').write_text(q)
kw = {o['id']: o['keyword'] for o in O}
kw.update({'idea-' + i['id']: i['trend_kw'] for i in IDEAS if i.get('trend_kw')})
json.dump(kw, open(D / 'trends_keywords.json', 'w'), indent=1)
print('queries changed' if q != old else 'queries unchanged', len(Q))
