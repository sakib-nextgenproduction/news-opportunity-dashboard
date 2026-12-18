"""Paid marketing opportunities: occasions calendar, trend detection and ad ideas.

Everything here is derived from data the dashboard already verified (news, Google Trends,
crawled course pages) plus data/occasions.json (dates checked on official pages) and
data/ads_*.json (ad copy written by the daily run). Nothing is estimated: when evidence is
missing the item says so instead of filling the gap.
"""
import datetime
import glob
import json
import re
import statistics
from pathlib import Path
from zoneinfo import ZoneInfo

LON = ZoneInfo('Europe/London')
STAGES = ['New Opportunity', 'Idea Selected', 'Copy Generated', 'Design Required', 'Ready for Review',
          'Approved', 'Campaign Launched', 'Completed']

# Which searches and stories belong to which course topic. need_intent: the query must also
# show learning or career intent, so curiosity searches ("AI solving maths problems") are not
# treated as demand for a course.
TOPICS = {
    'cyber-awareness': {'terms': r'cyber|breach|hack|phishing|scam', 'need_intent': False},
    'incident-response': {'terms': r'ransomware|incident response', 'need_intent': False},
    'gdpr-staff': {'terms': r'gdpr|data protection|personal data', 'need_intent': False},
    'ai-course': {'terms': r'artificial intelligence|chatgpt|machine learning|\bai\b', 'need_intent': True},
    'copilot-work': {'terms': r'copilot', 'need_intent': False},
    'essential-digital-skills': {'terms': r'digital skills|computer literacy|computer skills', 'need_intent': False},
    'ai-search-seo': {'terms': r'\bseo\b|search engine optimi', 'need_intent': True},
    'ai-video-tools': {'terms': r'ai video|video editing', 'need_intent': True},
}
INTENT = re.compile(r'course|training|\blearn\b|learner|job|certificat|qualification|skill|teacher|career|analyst|associate|study|degree', re.I)
NOT_OURS = re.compile(r'\bfree\b|near me|stocks?\b|coursera|harvard|yale|nasa|udemy|google career|open university', re.I)

# Words ad copy may not use unless the verified course title itself uses them: they would claim
# a price, offer, accreditation, outcome or feature nobody has verified.
BANNED = [r'\bfree\b', r'discount', r'% ?off', r'\bsale\b', r'£', r'\$', r'guarantee', r'accredit', r'certified',
          r'certificate', r'\bcpd\b', r'ofqual', r'regulated', r'(gain|earn|get|recognised|accredited|nationally) (an? )?qualif', r'\bhired\b', r'land (a|your) job',
          r'cheap', r'limited time', r'lifetime', r'\btutor', r'money.?back', r'best\b', r'#1', r'number one',
          r'endorsed', r'approved by']


def _load(p, default):
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return default


def _dt(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    except Exception:
        return None


def seasonal_ratio(series):
    """January index divided by the previous December's, averaged over the years where both are
    above zero. Comparing neighbouring months cancels out long-run growth in a topic."""
    if not series:
        return None, 0
    months, vals = series.get('months') or [], series.get('monthly') or []
    by = dict(zip(months, vals))
    rs = []
    for m, v in by.items():
        if m.endswith('-01'):
            prev = by.get(f"{int(m[:4]) - 1}-12")
            if prev and v:
                rs.append(v / prev)
    return (round(statistics.mean(rs), 2), len(rs)) if len(rs) >= 3 else (None, len(rs))


def match_topics(text):
    hits = []
    for oid, t in TOPICS.items():
        if re.search(t['terms'], text, re.I) and (not t['need_intent'] or INTENT.search(re.sub(r'machine learning|deep learning', '', text, flags=re.I))):
            hits.append(oid)
    return hits


ALWAYS_BANNED = re.compile(r'\bofqual\b', re.I)  # Ofqual-regulated courses are no longer sold


def texts_of(ad):
    return [ad.get('primary', ''), ad.get('meta_primary', ''), ad.get('meta_headline', ''), ad.get('meta_description', ''),
            ad.get('angle', ''), ad.get('creative', ''), ad.get('visual', '')] + ad.get('headlines', []) + ad.get('descriptions', []) + \
        ad.get('google_headlines', []) + ad.get('google_descriptions', [])


def check_copy(ad, course_title):
    """Length limits and claim checks for one ad. Returns a list of problems (empty = passes)."""
    probs = []
    if not ad:
        return ['No copy written yet']
    allowed = (course_title or '').lower()
    for t in texts_of(ad):
        if ALWAYS_BANNED.search(t):
            probs.append(f'Mentions a discontinued product (Ofqual): {t[:60]}')
            break
    texts = [ad.get('primary', ''), ad.get('meta_primary', ''), ad.get('meta_headline', '')] + \
        ad.get('headlines', []) + ad.get('descriptions', []) + ad.get('google_headlines', []) + ad.get('google_descriptions', [])
    for pat in BANNED:
        for t in texts:
            m = re.search(pat, t, re.I)
            if m and not re.search(pat, allowed, re.I):
                probs.append(f'Unverified claim word "{m.group(0)}" in: {t[:60]}')
                break
    for h in ad.get('google_headlines', []):
        if len(h) > 30:
            probs.append(f'Google headline over 30 characters ({len(h)}): {h}')
    for d in ad.get('google_descriptions', []):
        if len(d) > 90:
            probs.append(f'Google description over 90 characters ({len(d)}): {d[:50]}')
    if len(ad.get('meta_headline', '')) > 40:
        probs.append('Meta headline over 40 characters')
    if len(ad.get('google_headlines', [])) < 3 or len(ad.get('google_descriptions', [])) < 2:
        probs.append('Google needs at least 3 headlines and 2 descriptions')
    return probs


def load_ads(data_dir, today):
    """Merge ads_*.json up to today, newest copy per id wins, so copy written on an earlier day
    carries forward until it is rewritten."""
    out = {}
    for p in sorted(glob.glob(str(Path(data_dir) / 'ads_*.json'))):
        d = Path(p).stem.split('_', 1)[1][:10]
        if d > today:
            continue
        for k, v in (_load(p, {}).get('ads') or {}).items():
            v = dict(v)
            v.setdefault('written_on', d)
            out[k] = v
    return out


def build(data_dir, news, opps, rising, trending, tseries, now):
    today_d = now.astimezone(LON).date()
    today = today_d.isoformat()
    occ = _load(Path(data_dir) / 'occasions.json', {})
    ads = load_ads(data_dir, today)
    O = {o['id']: o for o in opps}
    by_id = {n['id']: n for n in news}

    exl = [re.compile(x['pattern'], re.I) for x in _load(Path(data_dir) / 'catalogue_exclusions.json', {}).get('discontinued', [])]

    def gone(c):
        t = ' '.join([c.get('url', ''), c.get('title', '')]).replace('-', ' ')
        return any(rx.search(t) for rx in exl)

    def course_of(o):
        c = o.get('course') if o else None
        return c if isinstance(c, dict) and c.get('url') and not gone(c) else None

    # ---------------- trends ----------------
    trends = []
    # 1. Google trending searches (daily RSS), UK first; only ones that map to a course topic
    for t in trending.get('items', []):
        text = ' '.join([t['query']] + [n['title'] for n in t.get('news', [])])
        pub = _dt(t.get('published'))
        if not pub or (now - pub).total_seconds() > 48 * 3600:
            continue
        hits = match_topics(text)
        if not hits:
            continue
        trends.append({'id': 'gt-' + re.sub(r'\W+', '-', t['query'].lower()).strip('-')[:40], 'label': t['query'],
                       'class': 'Verified trend', 'geo': t['geo'], 'source': f"Google Trends, trending now ({t['geo']})",
                       'source_url': f"https://trends.google.com/trending?geo={t['geo']}",
                       'published': t['published'], 'evidence': f"{t['traffic']} searches (Google's own band), with {len(t.get('news', []))} linked news stories",
                       'news': t.get('news', [])[:3], 'opps': hits, 'usable': True, 'note': ''})
    # 2. Google Trends rising related queries (past 30 days)
    rcoll = rising.get('collected_at')
    for r in rising.get('items', []):
        for q in r.get('rising', []):
            g = q.get('growth', '')
            num = int(re.sub(r'\D', '', g) or 0)
            if g != 'Breakout' and num < 100:
                continue
            hits = match_topics(q['query'])
            if not hits:
                continue
            nid = 'gr-' + r['geo'].lower()[:2] + '-' + re.sub(r'\W+', '-', q['query'].lower()).strip('-')[:40]
            if any(x['id'] == nid or (x['label'] == q['query'] and x['geo'] == 'GB') for x in trends):
                continue
            if NOT_OURS.search(q['query']) and r['geo'] != 'GB':
                continue
            usable = not NOT_OURS.search(q['query'])
            trends.append({'id': nid, 'label': q['query'], 'class': 'Verified trend', 'geo': r['geo'],
                           'source': f"Google Trends, rising searches related to \"{r['seed']}\" ({r['geo']}, {rising.get('window', 'past 30 days')})",
                           'source_url': 'https://trends.google.com/explore?q=' + re.sub(r'\s+', '+', r['seed']) + ('&geo=GB' if r['geo'] == 'GB' else '') + '&date=today+1-m',
                           'published': rcoll, 'evidence': f"Search growth {g} versus the previous period (Google's own label)",
                           'news': [], 'opps': hits, 'usable': usable,
                           'note': '' if usable else 'Not used for ads: the search is for free or third-party courses, and our verified offers are neither.'})
    # 3. News events linked to opportunities
    for o in opps:
        for ev in o.get('events') or []:
            items = [n for n in news if n.get('event') == ev]
            recent = [n for n in items if _dt(n.get('published')) and (now - _dt(n['published'])).total_seconds() <= 72 * 3600]
            pubs = sorted({n['publisher'] for n in recent})
            if not recent:
                continue
            latest = max(recent, key=lambda n: n['published'])
            cls = 'Verified trend' if len(pubs) >= 3 else ('Emerging topic' if (now - _dt(latest['published'])).total_seconds() <= 48 * 3600 else None)
            if not cls:
                continue
            tid = 'ev-' + ev
            ex = next((x for x in trends if x['id'] == tid), None)
            if ex:
                if o['id'] not in ex['opps']:
                    ex['opps'].append(o['id'])
                continue
            trends.append({'id': tid, 'label': latest['title'], 'class': cls, 'geo': 'GB' if latest.get('uk') == 'high' else 'Global',
                           'source': f"News coverage: {', '.join(pubs[:4])}{' and others' if len(pubs) > 4 else ''}",
                           'source_url': latest['url'], 'published': latest['published'],
                           'evidence': f"{len(pubs)} publisher{'s' if len(pubs) != 1 else ''} in the last 72 hours",
                           'news': [{'title': n['title'], 'url': n['url'], 'source': n['publisher']} for n in sorted(recent, key=lambda n: n['published'], reverse=True)[:3]],
                           'story_ids': [n['id'] for n in recent], 'opps': [o['id']], 'usable': True, 'note': ''})
    # 4. Predicted seasonal, from the calendar
    for oc in occ.get('occasions', []):
        for sid in oc.get('seasonal_opps', []):
            ratio, yrs = seasonal_ratio(tseries.get(sid))
            if ratio and ratio >= 1.2:
                trends.append({'id': f"ps-{oc['id']}-{sid}", 'label': f"{(O.get(sid) or {}).get('keyword', sid)} in January",
                               'class': 'Predicted seasonal', 'geo': 'GB', 'source': 'Google Trends UK, monthly interest over five years',
                               'source_url': 'https://trends.google.com/explore?q=' + re.sub(r'\s+', '+', (O.get(sid) or {}).get('keyword', sid)) + '&geo=GB&date=today+5-y',
                               'published': (tseries.get(sid) or {}).get('checked_on'),
                               'evidence': f"January interest averaged {ratio}x the December before it, across {yrs} years",
                               'news': [], 'opps': [sid], 'usable': True, 'note': 'Prediction from past years, not a live trend.', 'occasion': oc['id']})
    rank = {'Verified trend': 0, 'Emerging topic': 1, 'Predicted seasonal': 2}
    trends.sort(key=lambda t: (rank[t['class']], t['geo'] != 'GB', str(t.get('published') or '')), reverse=False)

    # ---------------- ad opportunities ----------------
    def img_for(story_ids):
        cands = [by_id[s] for s in story_ids or [] if s in by_id and by_id[s].get('img')]
        cands.sort(key=lambda n: n['published'], reverse=True)
        return cands[0]['img'] if cands else ''

    items = []

    def score(kind, o, trs, days_to, uk, ratio):
        pts, why = 0, []
        ver = [t for t in trs if t['class'] == 'Verified trend']
        emg = [t for t in trs if t['class'] == 'Emerging topic']
        if ver:
            pts += 3
            why.append(f"{len(ver)} verified trend{'s' if len(ver) > 1 else ''} today ({ver[0]['source'].split(':')[0]})")
        elif emg:
            pts += 1
            why.append('Emerging story only (1 to 2 publishers)')
        if days_to is not None:
            if days_to <= 7:
                pts += 2
                why.append('Occasion is within 7 days' if days_to > 0 else 'Occasion is today')
            elif days_to <= 30:
                pts += 1
                why.append(f'Occasion in {days_to} days: time to prepare creative')
            else:
                why.append(f'Occasion in {days_to} days: plan only')
        if uk:
            pts += 1
            why.append('UK-specific')
        p = float((o or {}).get('priority') or 0)
        if p >= 13:
            pts += 2
            why.append(f'Strong content opportunity on the dashboard (score {p:g})')
        elif p >= 11:
            pts += 1
            why.append(f'Content opportunity on the dashboard (score {p:g})')
        if ratio and ratio >= 1.3:
            pts += 1
            why.append(f'January interest {ratio}x December in past years')
        lvl = 'High' if pts >= 6 else ('Medium' if pts >= 3 else 'Low')
        return lvl, pts, why

    for o in opps:
        c = course_of(o)
        trs = [t for t in trends if o['id'] in t['opps'] and t['usable'] and t['class'] != 'Predicted seasonal']
        if not c or not trs:
            continue
        # actionable only: a verified trend, or a UK emerging story on a strong opportunity
        if not any(t['class'] == 'Verified trend' for t in trs) and not (any(t['geo'] == 'GB' for t in trs) and float(o.get('priority') or 0) >= 13):
            continue
        aid = 'ad-t-' + o['id']
        uk = any(t['geo'] == 'GB' for t in trs)
        lvl, pts, why = score('trend', o, trs, None, uk, None)
        sids = [s for t in trs for s in t.get('story_ids', [])]
        items.append({'id': aid, 'kind': 'Trend', 'date': today, 'end': today, 'title': o['keyword'][:1].upper() + o['keyword'][1:], 'opp': o['id'],
                      'brand': c['brand'], 'course': {'title': c['title'], 'url': c['url']}, 'audience': o.get('audience', ''),
                      'trend_ids': [t['id'] for t in trs], 'trend_class': trs[0]['class'], 'priority': lvl, 'score': pts, 'why': why,
                      'img': img_for(sids), 'research': o.get('what_changed', ''), 'uk_why': o.get('uk_why', '')})

    for oc in occ.get('occasions', []):
        start = datetime.date.fromisoformat(oc['start'])
        end = datetime.date.fromisoformat(oc['end'])
        if end < today_d:
            continue
        days_to = max((start - today_d).days, 0)
        uk = oc['category'] in ('UK holiday', 'Career and employment') or 'GOV.UK' in oc['source']['title'] or 'UK' in oc['name']
        targets = []
        if oc.get('course') and not gone(oc['course']):
            targets.append((oc['id'], None, oc['course'], oc.get('audience', '')))
        elif oc.get('opp') and course_of(O.get(oc['opp'])):
            o = O[oc['opp']]
            targets.append((oc['id'], o, course_of(o), oc.get('audience') or o.get('audience', '')))
        for sid in oc.get('seasonal_opps', []):
            o = O.get(sid)
            ratio, _ = seasonal_ratio(tseries.get(sid))
            if o and course_of(o) and ratio and ratio >= 1.2:
                targets.append((oc['id'] + '-' + sid, o, course_of(o), o.get('audience', '')))
        if not targets:
            items.append({'id': 'ad-o-' + oc['id'], 'kind': 'Occasion', 'date': oc['start'], 'end': oc['end'], 'title': oc['name'],
                          'occasion': oc['id'], 'brand': '', 'course': None, 'no_ad': oc['relevance'], 'priority': 'Low', 'score': 0,
                          'why': ['No verified matching offer, so no paid ad'], 'img': ''})
            continue
        for key, o, c, aud in targets:
            trs = [t for t in trends if o and o['id'] in t['opps'] and t['usable'] and t['class'] != 'Predicted seasonal']
            ratio = seasonal_ratio(tseries.get(o['id']))[0] if o and oc.get('seasonal_opps') else None
            lvl, pts, why = score('occasion', o, trs, days_to, uk, ratio)
            if oc.get('date_status') == 'confirmed' and 'GOV.UK' in oc['source']['title'] and oc['category'] == 'Career and employment':
                pts += 2
                why.append('Fixed GOV.UK deadline with a penalty for missing it')
                lvl = 'High' if pts >= 6 else ('Medium' if pts >= 3 else 'Low')
            if oc.get('date_status') == 'conflicting':
                lvl, why = 'Low', why + ['Date not confirmed by the organiser']
            items.append({'id': 'ad-o-' + key, 'kind': 'Occasion', 'date': oc['start'], 'end': oc['end'],
                          'title': oc['name'] + (f" · {o['keyword']}" if oc.get('seasonal_opps') and o else ''),
                          'occasion': oc['id'], 'opp': o['id'] if o else None, 'brand': c['brand'],
                          'course': {'title': c['title'], 'url': c['url']}, 'course_check': c.get('verified_by', 'Verified by the daily catalogue crawl'),
                          'audience': aud, 'trend_ids': [t['id'] for t in trs], 'priority': lvl, 'score': pts, 'why': why,
                          'img': '', 'care': oc.get('care', '')})

    for it in items:
        ad = ads.get(it['id'])
        it['copy'] = ad
        it['checks'] = [] if it.get('no_ad') else check_copy(ad, (it.get('course') or {}).get('title'))
    items.sort(key=lambda x: (x['date'], -x['score']))
    return {'generated_for': today, 'stages': STAGES, 'occasions': occ.get('occasions', []), 'occasions_checked_on': occ.get('checked_on'),
            'occasions_method': occ.get('method', ''), 'trends': trends, 'items': items,
            'copy_missing': [i['id'] for i in items if not i.get('no_ad') and not i.get('copy')]}
