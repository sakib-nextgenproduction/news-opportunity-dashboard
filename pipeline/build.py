#!/usr/bin/env python3
"""Build the News & Opportunity Dashboard data bundle and per-suggestion workbooks.

Inputs (data/):
  sources.json, news_ingest_*.json, opportunities.json, crawl/*.txt|tsv, ../brand-sitemaps.json
Outputs (site/):
  data/bundle.json, workbooks/blog-cluster-{brand}-{kw}.xlsx
Idempotent: stable IDs from URLs and suggestion IDs; plan version = hash of plan content.
"""
import json, re, glob, hashlib, os, datetime, sys, base64
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
SITE = ROOT / 'site'
NOW = datetime.datetime.now(datetime.timezone.utc)
TODAY = NOW.date().isoformat()

def sid(s, n=10):
    return hashlib.sha1(s.encode()).hexdigest()[:n]

def slug(s):
    return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', s.lower())).strip('-')

# ---------------- registry ----------------
REG = json.load(open(ROOT / 'brand-sitemaps.json'))
BRANDS = REG['brands']
_cust = json.load(open(DATA / 'brands_custom.json')) if (DATA / 'brands_custom.json').exists() else {'brands': []}
for _cb in _cust.get('brands', []):
    if _cb.get('official_site') and not any(b['brand'].lower() == _cb['brand'].lower() for b in BRANDS):
        BRANDS.append({'brand': _cb['brand'], 'official_site': _cb['official_site'], 'sitemap_index_url': _cb.get('sitemap_index_url', ''),
                       'course_sitemaps': [], 'blog_sitemaps': [], 'custom': True})
SCOPE = json.load(open(DATA / 'brand_scope.json')) if (DATA / 'brand_scope.json').exists() else {}
HOST2BRAND = {}
for b in BRANDS:
    h = re.sub(r'^https?://', '', b['official_site']).strip('/')
    HOST2BRAND[h] = b

# ---------------- crawl parsing ----------------
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

def parse_crawl(path):
    out = {'host': None, 'index': None, 'courses': 0, 'posts': 0, 'files': [], 'q': [], 'depth': {}}
    for line in open(path, encoding='utf-8'):
        line = line.rstrip('\n')
        if not line.strip():
            continue
        if '\t' in line:
            parts = line.split('\t')
        else:
            parts = line.split(' ')
        tag = parts[0]
        if tag == 'BRAND':
            if '\t' not in line:
                parts = line.split()
            out['host'] = parts[1]
            for p in parts[2:]:
                k, v = p.split(':')
                out[{'index': 'index', 'courses': 'courses', 'posts': 'posts'}[k]] = int(v)
        elif tag == 'N':
            p = line.split()
            out['depth'][p[1]] = int(p[2])
        elif tag == 'H':
            p = line.split()
            out['files'].append({'file': p[1], 'status': int(p[2]), 'entries': int(p[3])})
        elif tag == 'Q':
            if '\t' in line:
                f = parts[1:]
                qid, path_, score, st, fin, can, ty, ni, pd, title, ogf = (f + [''] * 11)[:11]
            else:
                f = line.split(' ')[1:]
                qid, path_, score, st, fin, can, ty, ni = f[:8]
                rest = f[8:]
                pd = ''
                if rest and DATE.match(rest[0]):
                    pd, rest = rest[0], rest[1:]
                title = ' '.join(rest)
                ogf = ''
            out['q'].append({'qid': qid, 'path': path_, 'score': float(score), 'status': int(st or 0),
                             'final_ok': fin == '1', 'canonical': {'1': 'self', '0': 'other', '2': 'missing'}.get(can, '?'),
                             'type': ty, 'noindex': ni == '1', 'published': pd, 'title': title.strip(),
                             'og_title_differs': ogf == 'og-differs'})
    return out

CRAWL = {}
CRAWL_DIR = ROOT / 'collector-data' / 'crawl' if (ROOT / 'collector-data' / 'crawl').exists() else DATA / 'crawl'
for p in sorted(glob.glob(str(CRAWL_DIR / '*'))):
    c = parse_crawl(p)
    if c['host']:
        CRAWL[c['host']] = c

# ---------------- verification ----------------
STOP = set('the a an and or of for in to with your you how what is are uk online course training level diploma certificate complete guide program programme job ready career at on by from this that'.split())

def norm_tok(t):
    t = t.lower()
    return t[:-1] if len(t) > 3 and t.endswith('s') and not t.endswith('ss') else t

def toks(s):
    return {norm_tok(t) for t in re.findall(r'[a-z0-9]+', s.lower())} - STOP

def substantiated(slug_path, title, phrases):
    """The page title must contain the tokens of at least one matched query phrase, and share
    most of the slug's distinctive words. Catches slugs that resolve to unrelated pages."""
    tt = toks(title)
    if not tt:
        return False, 'No title on page'
    st = toks(slug_path.strip('/').split('/')[-1].replace('-', ' '))
    phrase_hit = any(set(norm_tok(x) for x in p.split('-')) - STOP <= tt for p, _ in phrases if set(norm_tok(x) for x in p.split('-')) - STOP)
    overlap = len(st & tt) / max(1, len(st))
    if overlap < 0.4:
        return False, 'Title does not match the URL slug'
    if not phrase_hit:
        return False, 'Title does not mention the matched topic'
    return True, ''

OPPS = json.load(open(DATA / 'opportunities.json'))
OPP_BY = {o['id']: o for o in OPPS}
# Story enrichment (industry, confirmed/prediction/opinion, opportunity, course terms, blog idea) and
# potential new course ideas, both written by the daily run in our own words.
ENR = {}
for _p in sorted(glob.glob(str(DATA / 'news_enrich_*.json'))):
    ENR.update(json.load(open(_p)).get('stories', {}))
IDEAS = json.load(open(DATA / 'course_ideas.json')).get('ideas', []) if (DATA / 'course_ideas.json').exists() else []
IDEA_BY = {i['id']: i for i in IDEAS}

def phrases_for(qid):
    oid, part = qid.split(':')
    if oid.startswith('news-'):
        return (ENR.get(oid[5:]) or {}).get('course_terms', [])
    if oid.startswith('idea-'):
        return (IDEA_BY.get(oid[5:]) or {}).get('course_terms', [])
    o = OPP_BY.get(oid)
    if not o:
        return []
    if part == 'c':
        return o['course_terms']
    if part == 'b':
        return o['blog_terms']
    i = int(part[1:]) - 1
    sup = o['cluster']['supporting']
    return sup[i]['terms'] if 0 <= i < len(sup) else []

# Manual relevance exclusions recorded during review (page verified but wrong audience/topic).
REVIEW_REJECT = {
    # Java programming courses that mention generative AI are not an AI-at-work or agentic AI match.
    '/course/java-programming-with-chatgpt-learn-using-generative-ai/': 'Programming course, wrong audience for this intent',
    '/course/generative-ai-for-dynamic-java-web-applications-with-chatgpt/': 'Programming course, wrong audience for this intent',
    '/course/artificial-intelligence-in-digital-marketing/': 'Marketing-specific AI course',
    '/course/digital-marketing-advanced-skills/': 'Marketing course, not basic digital skills',
    '/course/digital-skills-digital-marketing/': 'Marketing course, not basic digital skills',
    '/course/level-3-diploma-in-digital-photography-skills/': 'Photography course',
    '/course/personal-development-quantum-leap-strategy/': 'Personal development, unrelated to quantum computing',
    '/online-chainsaw-safety-course/': 'Unrelated safety topic',
    '/reasons-to-become-a-nursery-teacher/': 'Nursery career post, not ECT induction',
    '/8-principles-of-data-protection/': 'Covers the repealed Data Protection Act 1998 principles; partial overlap only',
    '/early-years-practitioner-job-ready-programme-with-career-guidance/': 'Early years, not school teaching',
    '/course/early-years-practitioner-job-ready-programme-with-career-guidance/': 'Early years, not school teaching',
    '/turn-ai-skills-into-income-23-freelance-work-ideas/': 'Freelancing angle, different intent',
    '/how-ai-and-technology-are-reshaping-health-and-social-care-education/': 'Health and social care education, different audience',
    '/digital-skills-assistive-technology-how-the-updated-care-certificate-prepares-you-for-future-care/': 'Care Certificate angle, different intent',
    '/mastering-new-skills-with-ai-how-writing-tools-aid-online-education/': 'AI writing tools for learners, not teachers',
    '/revolutionising-e-learning-the-best-ai-tools-to-enhance-online-education/': 'Online learners, not classroom teachers',
    '/adapting-to-the-digital-era-how-ai-can-support-online-education/': 'Online learners, not classroom teachers',
    '/the-leading-10-ai-tutors-and-homework-helpers-revolutionizing-education/': 'Pupil homework tools, partial overlap',
    '/how-chat-gpt-ai-is-useful-for-education-on-daily-life/': 'General audience, partial overlap',
    '/how-to-become-a-teacher-assistant/': 'Teaching assistant route, not ECT induction',
    '/eyfs-phonics-assessment-methods/': 'Phonics assessment, narrower intent',
    '/how-to-become-an-eyfs-teaching-assistant-in-the-uk/': 'Career route, different intent',
    '/course/computer-security-basics-training-certificate/': 'Security course, not general digital skills',
    '/course/digital-skills-for-teachers/': 'Teacher audience only',
    '/course/teaching-assistant-level-3-early-years-teaching-child-care-with-complete-career-guide/': 'Matched "early" and "career" from separate words (early years, career guide)',
    '/course/teaching-assistant-level-3-early-years-and-child-care-with-complete-career-guide/': 'Matched "early" and "career" from separate words (early years, career guide)',
    '/course/level-3-diploma-for-early-years-care-and-education-with-complete-career-guide/': 'Early years course, not school teaching',
    '/course/python-tensorflow-deep-dive-into-machine-learning-ai/': 'Programming-heavy; wrong level for career changers',
    '/course/python-tensorflow-deep-dive-into-machine-learning/': 'Programming-heavy; wrong level for career changers',
    '/essential-digital-tools-international-students-uk/': 'International-student tools, different intent',
    'essential-digital-skills:s2|/online-safety-for-kids/': "Children's online safety, different audience",
    'essential-digital-skills:s2|/online-safety-for-children/': "Children's online safety, different audience",
    'stroke-signs:c|/course/emergency-paediatric-first-aid/': 'Paediatric first aid, wrong audience for adult stroke',
    'stroke-signs:c|/course/sports-emergency-first-aid/': 'Sports first aid, narrower audience',
    'stroke-signs:b|/heat-exhaustion-vs-heat-stroke-symptoms-treatment-and-prevention/': 'Heat stroke, a different condition from a stroke',
    'ai-chatbots-children:c|/course/e-safety-for-it-support-admins-digital-infrastructure-roles/': 'E-safety for IT support staff, wrong audience',
    'ai-marketing:c|/course/sales-marketing-business-development-mastery-bundle-with-digital-strategies-and-ai-tools/': 'Broad sales bundle, weaker fit than a digital marketing with AI course',
    '/health-safety-online-training-to-reduce-workplace-accidents/': 'Health and safety, unrelated',
    '/the-essentials-of-digital-marketing-strategies-channels-and-core-principles/': 'Digital marketing, different intent',
    'essential-digital-skills:s1|/the-basics-of-computer-networking-understanding-how-networks-communicate/': 'Networking, not basic computer skills',
    '/course/digital-marketing-manager-job-ready-skills-with-career-guide/': 'Marketing course, not basic digital skills',
    '/course/retail-apprenticeship-program-for-sales-associates-cpd-certified/': 'Retail course, not end-point assessment',
    '/course/electrician-apprenticeships-training/': 'Trade course, not end-point assessment',
    '/how-to-become-a-pe-teacher/': 'PE-specific career route',
    '/course/java-certification-cryptography-architecture/': 'Java developer course, wrong audience',
    '/course/java-cryptography-architecture-messagedigest-mac-pbkdf2/': 'Java developer course, wrong audience',
    '/course/tech-skills-mastery-bundle-machine-learning-web-design-chatgpt-keyword-research/': 'Mixed bundle, weak fit',
    '/course/kyc-aml-gdpr-training/': 'Financial compliance bundle, weaker fit for staff GDPR',
    '/course/gdpr-training-for-data-protection-officers/': 'DPO-level course, too advanced for general staff',
    '/course/advanced-diploma-in-uk-employment-law-gdpr-training/': 'Employment law bundle, weaker fit',
    '/course/gdpr-certificate-classroom-training-course/': 'Classroom delivery, not online staff training',
    '/course/chatgpt-artificial-intelligence-open-ai/': None,
    'ai-video-tools:b|/how-to-use-pollo-ais-ai-hug-generator-to-create-hugging-videos/': 'Single-app how-to, different intent',
    'ai-search-seo:b|/can-ai-generated-content-hurt-your-search-ranking/': 'About AI-written content and rankings, a different question',
}
import re as _re
def _review(qid, path):
    if qid.startswith('ai-governance:c') and 'project-management' in path:
        return 'Project management course, not AI governance'
    if qid.startswith('stroke-signs:c') and ('paediatric' in path or 'pediatric' in path):
        return 'Paediatric first aid, wrong audience for adult stroke'
    return None

DISCONTINUED = [re.compile(x['pattern'], re.I) for x in json.load(open(DATA / 'catalogue_exclusions.json')).get('discontinued', [])] \
    if (DATA / 'catalogue_exclusions.json').exists() else []


def discontinued(*texts):
    """True for pages about products the group no longer sells (data/catalogue_exclusions.json)."""
    t = ' '.join(x or '' for x in texts).replace('-', ' ')
    return any(rx.search(t) for rx in DISCONTINUED)


def candidates():
    """Flatten crawl results into candidate records with verification verdicts."""
    rows = []
    live_ids = {o['id'] for o in OPPS} | {'news-' + k for k in ENR} | {'idea-' + k for k in IDEA_BY}
    for host, c in CRAWL.items():
        b = HOST2BRAND.get(host)
        if not b:
            continue
        for q in c['q']:
            if q['qid'].split(':')[0] not in live_ids or discontinued(q['path'], q['title']):
                continue  # retired suggestion, or a discontinued product: never listed or matched
            ok = q['status'] == 200 and q['final_ok'] and not q['noindex']
            reason = ''
            if q['status'] != 200:
                reason = f"HTTP {q['status']}"
            elif not q['final_ok']:
                reason = 'Redirects elsewhere'
            elif q['noindex']:
                reason = 'Page is noindex'
            if ok and q['canonical'] == 'other':
                ok, reason = False, 'Canonical points to a different URL'
            if ok:
                ok2, r2 = substantiated(q['path'], q['title'], phrases_for(q['qid']))
                if not ok2:
                    ok, reason = False, r2
            rv = REVIEW_REJECT.get(q['qid'] + '|' + q['path'], REVIEW_REJECT.get(q['path'])) or _review(q['qid'], q['path'])
            if ok and rv:  # None means reviewed and kept
                ok, reason = False, 'Reviewed: ' + rv
            kind = 'course' if q['qid'].endswith(':c') else 'blog'
            if kind == 'course' and '/course/' not in q['path'] and '/bundle' not in q['path']:
                ok, reason = False, 'Not a course URL'
            title = re.split(r'\s+[|~•]\s+', q['title'])[0]
            title = re.sub(r'\s+[–-]\s+(Training Express|Cambridge Open Academy|The Teachers Train.*|Course Ga.*)$', '', title).strip()
            rows.append({'qid': q['qid'], 'brand': b['brand'], 'host': host, 'url': 'https://' + host + q['path'],
                         'path': q['path'], 'score': q['score'], 'title': title, 'raw_title': q['title'], 'kind': kind,
                         'published': q['published'], 'verified': ok, 'reject_reason': reason,
                         'canonical': q['canonical'], 'og_title_differs': q.get('og_title_differs', False)})
    return rows

CANDS = candidates()

# ---------------- news ----------------
SRC = {s['id']: s for s in json.load(open(DATA / 'sources.json'))['news_sources']}
runs = sorted(glob.glob(str(DATA / 'news_ingest_*.json')))
NEWS, SRC_RUNS, seen = [], {}, {}
for rp in runs:
    run = json.load(open(rp))
    for sr in run['source_runs']:
        prev = SRC_RUNS.get(sr['source'])
        rec = dict(sr, run_id=run['run_id'], at=run['discovered_at'])
        if sr['status'] == 'ok':
            rec['last_success'] = run['discovered_at']
        elif prev and prev.get('last_success'):
            rec['last_success'] = prev['last_success']
        SRC_RUNS[sr['source']] = rec
    for it in run['items']:
        nid = sid(it['url'])
        if nid in seen:
            continue  # idempotent: same URL never duplicates
        seen[nid] = True
        s = SRC[it['src']]
        NEWS.append(dict(it, id=nid, publisher=s['publisher'], region=s.get('region', 'uk'), discovered=run['discovered_at']))
NEWS.sort(key=lambda x: x['published'], reverse=True)
EVENTS = {}
for n in NEWS:
    EVENTS.setdefault(n['event'], []).append(n['id'])

# ---------------- opportunities ----------------
BRAND_ORDER = [b['brand'] for b in BRANDS]
COVERAGE = {}
for b in BRANDS:
    h = re.sub(r'^https?://', '', b['official_site']).strip('/')
    c = CRAWL.get(h)
    if not c:
        COVERAGE[b['brand']] = {'status': 'not_crawled', 'note': 'No crawl result this run; last successful data retained if any.'}
    else:
        bad = [f for f in c['files'] if f['status'] != 200]
        st = 'partial' if bad or c['index'] != 200 else 'complete'
        note = ''
        if b.get('coverage_status') == 'partial':
            note = b.get('coverage_note', '')
        if bad:
            note = (note + ' ' if note else '') + 'Failed: ' + ', '.join(f"{f['file']} (HTTP {f['status']})" for f in bad)
        COVERAGE[b['brand']] = {'status': st, 'note': note.strip()}


def kw_toks(s):
    return toks(s) - {'what', 'why', 'which', 'explained', 'guide', 'staff'}

def title_rank(r, oid, extra_kw):
    """Relevance from the page title, not the slug: phrase weights found in the title,
    plus a boost when the title carries every core word of the suggestion keyword."""
    tt = toks(r['title'])
    sc = 0
    for p_, w in phrases_for(r['qid']):
        need = set(norm_tok(x) for x in p_.split('-')) - STOP
        if need and need <= tt:
            sc += w
    core = kw_toks(extra_kw)
    if core and core <= tt:
        sc += 6
    return sc

def overlap(title, kw):
    k = kw_toks(kw)
    return len(k & toks(title)) / max(1, len(k))

def pick(oid, part, kw):
    qid = f'{oid}:{part}'
    rows = [r for r in CANDS if r['qid'] == qid]
    for r in rows:
        r['rank'] = title_rank(r, oid, kw) if r['verified'] else 0
    ver = sorted([r for r in rows if r['verified']], key=lambda r: (r['rank'], r['score']), reverse=True)
    rej = [r for r in rows if not r['verified']]
    return ver, rej

def plan_version(o):
    return sid(json.dumps(o, sort_keys=True), 8)

def choose_course(course_ver, publish, pref):
    if not course_ver:
        return None
    best = course_ver[0]['rank']
    same = [r for r in course_ver if r['brand'] == publish and r['rank'] >= 0.4 * best]
    if same:
        return same[0]
    near = [r for r in course_ver if r['rank'] >= 0.85 * best]
    for b in pref:
        for r in near:
            if r['brand'] == b:
                return r
    return course_ver[0]

def brief(r, keys=('brand', 'url', 'title', 'published')):
    return {k: r.get(k) for k in keys}

COMPLETE = [b for b, v in COVERAGE.items() if v['status'] == 'complete']

def host_of(b):
    return re.sub(r'^https?://', '', b['official_site']).strip('/')

def scope_match(brand, o):
    sc = SCOPE.get(brand) or {}
    topics = [t.strip().lower() for t in sc.get('topics', []) if t.strip()]
    excl = [t.strip().lower() for t in sc.get('exclude', []) if t.strip()]
    text = ' '.join([o['keyword'], ' '.join(o['related']), o['cluster']['angle'], ' '.join(p for p, _ in o['course_terms']).replace('-', ' ')]).lower()
    tt = toks(text)
    if any(toks(x) and toks(x) <= tt for x in excl):
        return 'excluded', [x for x in excl if toks(x) <= tt]
    if not topics:
        return None, []
    hits = [x for x in topics if toks(x) and (toks(x) <= tt or len(toks(x) & tt) / len(toks(x)) >= 0.5)]
    return (1.0 if hits else 0.0), hits

def brand_fit(o, course_ver, blog_ver, ranked):
    rows = []
    maxrank = max([r['rank'] for r in course_ver] or [1]) or 1
    depths = {b['brand']: (CRAWL.get(host_of(b)) or {}).get('depth', {}).get(o['id'] + ':c', 0) for b in BRANDS}
    maxd = max(depths.values() or [1]) or 1
    import math
    for b in BRANDS:
        name = b['brand']
        if COVERAGE.get(name, {}).get('status') == 'not_crawled':
            continue
        cv = [r for r in course_ver if r['brand'] == name]
        cq = (cv[0]['rank'] / maxrank) if cv else 0
        dp = math.log1p(depths[name]) / math.log1p(maxd) if maxd else 0
        sm, hits = scope_match(name, o)
        if sm == 'excluded':
            continue
        art = [r for r in blog_ver if r['brand'] == name]
        ct = 1.0 if (ranked and ranked['brand'] == name) else (0.7 if art else 0)
        score = 0.4 * cq + 0.25 * dp + 0.2 * (0.5 if sm is None else sm) + 0.15 * ct  # undeclared scope counts as neutral
        why = []
        if cv:
            why.append(f"verified course: {cv[0]['title']}")
        if depths[name]:
            why.append(f"{depths[name]} matching course page{'s' if depths[name] != 1 else ''} in its catalogue")
        if sm == 1.0:
            why.append('declared scope covers ' + ', '.join(hits[:3]))
        elif sm == 0.0:
            why.append('outside its declared scope')
        if ranked and ranked['brand'] == name:
            why.append(f"already ranks #{ranked['serp_position']} on Google UK")
        elif art:
            why.append(f"has a related article: {art[0]['title']}")
        if score > 0.05:
            rows.append({'brand': name, 'score': round(score * 100), 'reasons': why, 'scope_declared': sm is not None,
                         'course': cv[0]['url'] if cv else None, 'depth': depths[name]})
    rows.sort(key=lambda x: x['score'], reverse=True)
    return rows[:5]
_sem = sorted(glob.glob(str(DATA / 'semrush_*.json')))
SEMRUSH = json.load(open(_sem[-1])) if _sem else {'available': False, 'keywords': {}, 'checked_on': None, 'database': 'uk'}
if os.environ.get('SEMRUSH_FIXTURE'):  # test only: never committed
    SEMRUSH = json.load(open(os.environ['SEMRUSH_FIXTURE']))
SEM_KW = {k.lower(): v for k, v in SEMRUSH.get('keywords', {}).items()}
PENDING = 'Pending Semrush verification'

def kw_status(kw):
    m = SEM_KW.get(kw.lower())
    if not m or m.get('volume') is None:
        return {'status': PENDING}
    vol, kd = m.get('volume'), m.get('kd')
    ok = vol is not None and vol >= 90 and kd is not None and kd < 50
    return {'status': 'Verified' if ok else 'Below threshold', 'volume': vol, 'kd': kd, 'cpc': m.get('cpc'),
            'intent': m.get('intent'), 'serp_features': m.get('serp_features'), 'checked_on': SEMRUSH.get('checked_on')}
_dem = sorted(glob.glob(str(DATA / 'demand_*.json')))
DEMAND = json.load(open(_dem[-1])) if _dem else {'keywords': {}, 'checked_on': None, 'method': {}}

def trend_label(k):
    if not k:
        return None
    if k.get('weeks') is None and not k.get('trend_kw'):
        return None
    if not k.get('weeks'):
        return {'cls': 'nodata', 'label': 'No UK Trends data', 'detail': 'Google Trends returned no UK data for this phrase: likely very low search interest.'}
    if k['zero_weeks'] >= 26:
        return {'cls': 'sparse', 'label': 'Sparse UK interest', 'detail': f"Zero relative interest in {k['zero_weeks']} of {k['weeks']} weeks; the recent figure ({k['last4w']}) is not a reliable trend."}
    r = (k['last4w'] or 0) / max(1, k['prior'] or 0)
    cls = 'rising' if r >= 1.25 else 'falling' if r <= 0.8 else 'stable'
    return {'cls': cls, 'label': {'rising': 'Rising UK interest', 'falling': 'Falling UK interest', 'stable': 'Steady UK interest'}[cls],
            'detail': f"Google Trends UK, last 4 weeks averaged {k['last4w']} against {k['prior']} for the prior 48 weeks (relative 0-100, not volume)."}
OUT_OPPS = []
for o in OPPS:
    pref = o['brand_pref']
    pk = o['cluster']['pillar']['kw']
    course_ver, course_rej = pick(o['id'], 'c', o['keyword'])
    blog_ver, blog_rej = pick(o['id'], 'b', pk)
    # same-intent articles: title must carry most of the pillar or suggestion keyword
    same_intent = [r for r in blog_ver if max(overlap(r['title'], pk), overlap(r['title'], o['keyword'])) >= 0.66]
    pa = o['preferred_action']
    action, existing = None, None
    dm = DEMAND['keywords'].get(o['id'])
    ranked = None
    for pr in (dm or {}).get('portfolio_ranking', []):
        ranked = next((r for r in blog_ver if r['brand'] == pr['brand'] and overlap(r['title'], pr['title']) >= 0.5), None)
        if ranked:
            ranked = dict(ranked, serp_position=pr['position'])
            break
    if ranked and pa != 'improve_course':
        publish, action, existing = ranked['brand'], 'update_article', ranked
    elif pa == 'improve_course' and course_ver:
        fitc = [f for f in brand_fit(o, course_ver, blog_ver, ranked) if f['course']]
        c0 = next((r for r in course_ver if fitc and r['brand'] == fitc[0]['brand']), None) or choose_course(course_ver, None, pref)
        publish, action = c0['brand'], 'improve_course'
    else:
        upd = None
        for b in pref:
            upd = next((r for r in same_intent if r['brand'] == b), None)
            if upd:
                break
        if not upd and same_intent and pa in ('update_or_new',):
            upd = same_intent[0]
        if upd and pa != 'validate_course':
            publish, action, existing = upd['brand'], 'update_article', upd
        else:
            fit0 = brand_fit(o, course_ver, blog_ver, ranked)
            publish = fit0[0]['brand'] if fit0 else pref[0]
            if pa == 'validate_course' or (pa == 'new_or_validate' and not course_ver):
                action = 'validate_course'
            else:
                action = 'new_article'
    course = choose_course(course_ver, publish, pref)
    match_type = None if not course else ('internal' if course['brand'] == publish else 'cross-brand')
    incomplete = [b for b, v in COVERAGE.items() if v['status'] != 'complete']
    if course:
        course_status = 'Verified'
    elif incomplete:
        course_status = f"No relevant course found in {len(COMPLETE)} fully crawled catalogues; catalogue coverage incomplete for {', '.join(incomplete)}"
    else:
        course_status = 'No relevant course found'
    # competing same-intent pages on the publishing brand
    competing = [r for r in blog_ver if r['brand'] == publish and (not existing or r['url'] != existing['url'])
                 and (r in same_intent or r['score'] >= 20)]
    related = [r for r in blog_ver if (not existing or r['url'] != existing['url']) and r not in competing][:5]
    sup = []
    for i, s_ in enumerate(o['cluster']['supporting']):
        v, rj = pick(o['id'], f's{i+1}', s_['kw'])
        upd = next((r for r in v if r['brand'] == publish and overlap(r['title'], s_['kw']) >= 0.66), None)
        sup.append({'title': s_['title'], 'kw': s_['kw'], 'q': s_['q'], 'action': 'update' if upd else 'new',
                    'update_url': upd['url'] if upd else None, 'update_title': upd['title'] if upd else None,
                    'overlap': [brief(r) for r in v[:3]],
                    'rejected': [dict(brief(r, ('brand', 'url')), title=r['raw_title'], reason=r['reject_reason']) for r in rj[:3]]})
    # pages to fix first: strong slug matches whose page metadata contradicts them
    issues = []
    for r in course_rej + blog_rej:
        if r['reject_reason'] in ('Title does not match the URL slug', 'Canonical points to a different URL') and r['score'] >= 5:
            issues.append({'brand': r['brand'], 'url': r['url'], 'served_title': r['raw_title'], 'issue': r['reject_reason']})
    for i, s_ in enumerate(o['cluster']['supporting']):
        for r in [c for c in CANDS if c['qid'] == f"{o['id']}:s{i+1}" and not c['verified']]:
            if r['reject_reason'] == 'Title does not match the URL slug' and r['score'] >= 9 and r['url'] not in [x['url'] for x in issues]:
                issues.append({'brand': r['brand'], 'url': r['url'], 'served_title': r['raw_title'], 'issue': r['reject_reason']})
    stories = [n for n in NEWS if n['event'] in o['events']]
    imp = {'high': 3, 'medium': 2, 'low': 1}[o['impact']]
    conf = {'high': 3, 'medium': 2, 'low': 1}[o['topical_confidence']]
    eff = {'S': 3, 'M': 2, 'L': 1}[o['effort']]
    uk_hi = sum(1 for n in stories if n['uk'] == 'high')
    tl = trend_label(dm)
    tadj = {'rising': 1.5, 'stable': 1, 'falling': 0, 'sparse': -0.5, 'nodata': -1}.get(tl['cls'], 0) if tl else 0
    priority = round(imp * 2 + conf * 1.5 + eff + min(uk_hi, 4) * 0.5 + (1 if course else 0) + tadj + (1.5 if ranked else 0), 1)
    fit = brand_fit(o, course_ver, blog_ver, ranked)
    pk_intent = 'Informational' if 'Transactional' not in o['intent'] else 'Informational (cluster angle)'
    def mk(kw, role, intent):
        st = kw_status(kw)
        st['intent'] = st.get('intent') or intent  # Semrush's measured intent wins when present
        return dict(keyword=kw, role=role, **st)
    kws = [mk(o['cluster']['pillar']['kw'], 'Primary (pillar)', pk_intent)]
    if o['keyword'].lower() != o['cluster']['pillar']['kw'].lower():
        kws.append(mk(o['keyword'], 'Suggestion keyword', o['intent']))
    for s_ in o['cluster']['supporting']:
        kws.append(mk(s_['kw'], 'Supporting', 'Informational'))
    for r_ in o.get('related', []):
        if r_.lower() not in {k['keyword'].lower() for k in kws}:
            kws.append(mk(r_, 'Related query', 'Mixed'))
    sem_verified = kws[0]['status'] == 'Verified'
    ctype = {'new_article': 'Blog (new)', 'update_article': 'Blog (update existing)', 'improve_course': 'Course page (improve)', 'validate_course': 'New course (validate first)'}[action]
    rec = {
        'brand_fit': fit, 'content_type': ctype, 'origin': o.get('origin', 'uk'), 'uk_why': o.get('uk_why'),
        'keywords': kws, 'semrush_verified': sem_verified, 'semrush_available': bool(SEMRUSH.get('available')), 'semrush_checked_on': SEMRUSH.get('checked_on'),
        'id': o['id'], 'keyword': o['keyword'], 'related': o['related'], 'intent': o['intent'], 'audience': o['audience'],
        'what_changed': o['what_changed'], 'why_work': o['why_work'], 'metric': o['metric'],
        'action': action, 'publish_brand': publish, 'effort': o['effort'], 'impact': o['impact'],
        'topical_confidence': o['topical_confidence'],
        'demand': {'status': 'verified' if sem_verified else 'pending', 'note': ('Semrush UK: primary keyword passes the gate (volume 90+/month, KD below 50).' if sem_verified else PENDING + ': ' + ('the primary keyword has no Semrush UK data or misses the gate.' if SEMRUSH.get('available') else 'Semrush is not connected, so no UK volume or difficulty has been checked.')) + ' Google Trends shows relative interest only.',
                   'trend': tl, 'checked_on': DEMAND.get('checked_on'),
                   'serp': dm and dm.get('serp_kw') and {k: dm.get(k) for k in ('serp_kw', 'aio', 'top', 'paa', 'note', 'portfolio_ranking', 'serp_checked_on')}},
        'ranking_page': ranked and {**brief(ranked), 'position': ranked['serp_position']},
        'priority': priority, 'events': o['events'], 'story_ids': [n['id'] for n in stories],
        'course': course and brief(course, ('brand', 'url', 'title')),
        'course_alternatives': [brief(r, ('brand', 'url', 'title')) for r in course_ver if not course or r['url'] != course['url']][:5],
        'course_rejected': [dict(brief(r, ('brand', 'url')), title=r['raw_title'], reason=r['reject_reason']) for r in course_rej][:8],
        'course_status': course_status, 'match_type': match_type,
        'existing_article': existing and brief(existing),
        'competing_pages': [brief(r) for r in competing][:3],
        'other_articles': [brief(r) for r in related],
        'article_rejected': [dict(brief(r, ('brand', 'url')), title=r['raw_title'], reason=r['reject_reason']) for r in blog_rej][:5],
        'overlap_brands': sorted({r['brand'] for r in blog_ver + course_ver}),
        'cluster': o['cluster'], 'supporting': sup, 'concept': o.get('concept'), 'site_issues': issues[:5],
        'plan_version': plan_version(o), 'unchecked_brands': incomplete,
    }
    OUT_OPPS.append(rec)

def course_fit_text(r):
    c = r['course']
    if not c:
        return None
    if r['match_type'] == 'cross-brand':
        lead = f"Cross-brand: {r['publish_brand']} has no verified course that fits as well, so the link goes to {c['brand']}. "
    else:
        lead = f"Same brand ({c['brand']}), so the link stays internal. "
    return lead + f"Its page title, '{c['title']}', confirms it teaches what a reader searching '{r['keyword']}' would want to do next."

for r in OUT_OPPS:
    r['course_fit'] = course_fit_text(r)
    a, ea = r['action'], r['existing_article']
    if a == 'update_article':
        extra = f" Consolidate {r['competing_pages'][0]['url']} into it so the brand has one primary URL for this intent." if r['competing_pages'] else ''
        rk = f" It already ranks #{r['ranking_page']['position']} on Google UK, so protect what works while refreshing it." if r.get('ranking_page') else ''
        r['next_step'] = f"Update {ea['url']} with the new angle and add the course link.{rk}{extra}"
    elif a == 'improve_course':
        r['next_step'] = f"Improve the course page {r['course']['url']}: answer the search intent above the fold, add FAQs, and point the informational cluster at it."
    elif a == 'validate_course':
        r['next_step'] = 'Run the low-cost validation before building: publish the pillar with a waitlist CTA and measure sign-ups for four weeks.'
    else:
        r['next_step'] = f"Write the new pillar on {r['publish_brand']} and link it to the matched course." if r['course'] else f"Write the new pillar on {r['publish_brand']}. There is no verified course to link, so use a newsletter or guide CTA."
OUT_OPPS.sort(key=lambda r: r['priority'], reverse=True)

# ---------------- workbooks ----------------
HDR = Font(bold=True, color='FFFFFF')
HFILL = PatternFill('solid', fgColor='111111')
WARN = PatternFill('solid', fgColor='FFF1C2')
WRAP = Alignment(wrap_text=True, vertical='top')

def lit(v):
    """Store external text as a literal value (never a formula)."""
    if isinstance(v, str) and v[:1] in ('=', '+', '-', '@'):
        return "'" + v
    return v

def sheet(ws, header, rows, widths):
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill, c.alignment = HDR, HFILL, Alignment(wrap_text=True, vertical='center')
    for r in rows:
        ws.append([lit(x) for x in r])
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
            if isinstance(c.value, str) and c.value.startswith('https://'):
                c.hyperlink = c.value
                c.font = Font(color='0B57D0', underline='single')
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = 'A2'

def workbook(r):
    wb = Workbook()
    s = wb.active
    s.title = 'Summary'
    c = r['course']
    ea = r['existing_article']
    stories = [n for n in NEWS if n['id'] in r['story_ids']]
    lead = stories[0] if stories else None
    sup = r['supporting']
    n_posts = 1 + len(sup)
    dm = r['demand'].get('serp')
    tl = r['demand'].get('trend')
    missing = [
        'Semrush UK volume and keyword difficulty for every primary keyword (gate: 90+/month and KD below 50). Status: ' + PENDING if not r['semrush_verified'] else 'Semrush UK figures for any supporting keywords still marked ' + PENDING,
        'Google UK SERP review for the supporting-post keywords' if dm else 'Google UK SERP review and People Also Ask capture',
    ]
    if not c:
        missing.append(f"Course match: {r['course_status']}")
    if r['unchecked_brands']:
        missing.append('Catalogue coverage incomplete for: ' + ', '.join(r['unchecked_brands']))
    action_label = {'new_article': 'Publish a new article', 'update_article': 'Update an existing article', 'improve_course': 'Improve an existing course page', 'validate_course': 'Validate a new course concept'}[r['action']]
    rows = [
        ('Status', 'PROVISIONAL: demand evidence missing. Do not publish as verified.'),
        ('Primary article action', action_label),
        ('Original suggestion keyword', r['keyword']),
        ('Suggestion intent', r['intent']),
        ('Cluster angle', r['cluster']['angle'] + (' (informational angle; the original keyword is transactional and is served by the course page)' if 'Transactional' in r['intent'] else '')),
        ('Publishing brand', r['publish_brand']),
        ('Linked news source', lead['title'] if lead else ''),
        ('News publisher and date', f"{lead['publisher']}, {lead['published'][:10]}" if lead else ''),
        ('News URL', lead['url'] if lead else ''),
        ('What changed', r['what_changed']),
        ('Audience', r['audience']),
        ('Why it could work', r['why_work']),
        ('Google Trends (UK, relative)', (tl['label'] + ': ' + tl['detail']) if tl else 'Not checked'),
        ('Google UK SERP', (dm['note'] + (' AI Overview shown.' if dm.get('aio') else '')) if dm else 'Not checked'),
        ('Portfolio page already ranking', f"{r['ranking_page']['url']} (#{r['ranking_page']['position']} on Google UK)" if r.get('ranking_page') else 'None in the top results checked'),
        ('Existing article (same intent)', ea['url'] if ea else 'None found in 16-brand blog indexes'),
        ('Competing page to consolidate', r['competing_pages'][0]['url'] if r['competing_pages'] else 'None'),
        ('Matched course', c['title'] if c else r['course_status']),
        ('Course brand', c['brand'] if c else ''),
        ('Course URL', c['url'] if c else ''),
        ('Match type', (r['match_type'] or '').replace('-', ' ').capitalize() if c else ''),
        ('Why the course fits', r['course_fit'] or ''),
        ('Verified rows', '0'),
        ('Provisional rows', str(n_posts)),
        ('Missing evidence', '\n'.join('• ' + m for m in missing)),
        ('Next action', r['next_step']),
        ('Suggestion ID / plan version', f"{r['id']} / {r['plan_version']}"),
        ('Generated', NOW.strftime('%Y-%m-%d %H:%M UTC')),
    ]
    sheet(s, ['Field', 'Value'], rows, [30, 100])
    s['B2'].fill = WARN
    s['B2'].font = Font(bold=True)
    s['B3'].font = Font(bold=True)
    # Blog Cluster
    bc = wb.create_sheet('Blog Cluster')
    hdr = ['Role', 'Action', 'Title', 'Primary keyword', 'Intent', 'Proposed slug or existing URL', 'Supporting keywords / FAQs',
           'UK volume', 'Difficulty', 'Data source and date', 'Evidence status', 'Related course URL', 'Internal-link target', 'Anchor / CTA']
    p = r['cluster']['pillar']
    pill_act = 'update' if r['action'] == 'update_article' else 'new'
    pill_slug = ea['url'] if (ea and pill_act == 'update') else '/' + slug(p['kw']) + '/'
    course_url = c['url'] if c else r['course_status']
    faqs = ('People Also Ask, Google UK ' + str(r['demand'].get('checked_on')) + ':\n' + '\n'.join(dm['paa'])) if dm and dm.get('paa') else 'Editorial FAQs (not yet checked against PAA):\n' + '\n'.join(p['faqs'])
    src = (f"Google Trends UK, {r['demand'].get('checked_on')}: {tl['label'].lower()} (relative interest, not volume). Google UK SERP reviewed for '{dm['serp_kw']}'. No volume or KD source." if tl and dm else 'Not checked: no keyword provider connected')
    ks = {x['keyword'].lower(): x for x in r['keywords']}
    pkx = ks.get(p['kw'].lower(), {})
    rows = [['Pillar', pill_act, p['title'], p['kw'], 'Informational', pill_slug, faqs, pkx.get('volume'), pkx.get('kd'),
             (f"Semrush UK, {pkx.get('checked_on')}. " if pkx.get('volume') is not None else '') + src, {'Verified': 'Verified', 'Below threshold': 'Ineligible (below gate)'}.get(pkx.get('status'), PENDING), course_url, course_url,
             (f"CTA: '{c['title']}' ({c['brand']})" if c else 'No course CTA until a verified match exists')]]
    for s_ in sup:
        u = next((x['url'] for x in s_['overlap'] if x['brand'] == r['publish_brand']), None)
        act = 'update' if s_['action'] == 'update' and u else 'new'
        sx = ks.get(s_['kw'].lower(), {})
        rows.append(['Supporting', act, s_['title'], s_['kw'], 'Informational', u if act == 'update' else '/' + slug(s_['kw']) + '/', 'FAQ: ' + s_['q'],
                     sx.get('volume'), sx.get('kd'), (f"Semrush UK, {sx.get('checked_on')}" if sx.get('volume') is not None else 'Semrush: not checked'), {'Verified': 'Verified', 'Below threshold': 'Ineligible (below gate)'}.get(sx.get('status'), PENDING), course_url, 'Pillar: ' + p['title'],
                     f"Anchor to pillar: '{p['kw']}'"])
    sheet(bc, hdr, rows, [11, 9, 42, 26, 14, 40, 44, 11, 11, 26, 13, 40, 34, 34])
    for row in bc.iter_rows(min_row=2):
        row[10].fill = WARN
    # Evidence
    ev = wb.create_sheet('Evidence')
    rows = []
    for n in stories[:6]:
        rows.append([r['keyword'], f"News: {n['publisher']} - {n['title']}", n['published'][:10], 'n/a', n['url'], 'Timeliness evidence for the topic, not demand evidence'])
    if r['semrush_available']:
        rows.append([r['keyword'], 'Semrush UK keyword metrics', str(r['semrush_checked_on']), 'Checked: see UK volume and difficulty columns in Blog Cluster', '', 'Rows without data are marked ' + PENDING + '.'])
    else:
        rows.append([r['keyword'], 'Semrush UK keyword metrics', TODAY, 'Semrush is not connected in this workspace', '', PENDING + '. Volume and difficulty left blank; rows cannot pass the evidence gate.'])
    if tl:
        rows.append([r['keyword'], 'Google Trends, UK, web search, past 12 months', r['demand'].get('checked_on'), tl['detail'], 'https://trends.google.com/explore?geo=GB&date=today%2012-m&q=' + r['keyword'].replace(' ', '%20'), tl['label'] + '. Relative interest only; not a volume figure and cannot pass the gate.'])
    if dm:
        rows.append([dm['serp_kw'], 'Google UK SERP (google.co.uk, gl=uk)', r['demand'].get('checked_on'), 'Top results: ' + ', '.join(dm['top']) + ('. AI Overview present.' if dm.get('aio') else '.'), '', dm['note']])
        rows.append([dm['serp_kw'], 'People Also Ask (Google UK)', r['demand'].get('checked_on'), ' | '.join(dm.get('paa') or []), '', 'Used as pillar FAQs / headings.'])
    else:
        rows.append([r['keyword'], 'Google UK SERP and People Also Ask', TODAY, 'Unavailable in this run', '', 'FAQs listed are editorial proposals to be checked against live PAA.'])
    if ea:
        rows.append([p['kw'], f"Overlap: {ea['brand']} article", ea.get('published') or '', 'Page fetched and title checked', ea['url'], 'Same intent; recommend updating this URL rather than publishing a competing post.' if r['action'] == 'update_article' else 'Related article on another brand; keep angles distinct.'])
    for a in r['competing_pages']:
        rows.append([p['kw'], f"Competing page on {a['brand']}", a.get('published') or '', 'Page fetched and title checked', a['url'], 'Same brand, same intent: consolidate into the primary URL and redirect.'])
    for a in r['other_articles']:
        rows.append([p['kw'], f"Related article: {a['brand']}", a.get('published') or '', 'Page fetched and title checked', a['url'], 'Cross-brand overlap to monitor.'])
    for s_ in sup:
        for x in s_['overlap']:
            rows.append([s_['kw'], f"Overlap: {x['brand']}", '', 'Page fetched and title checked', x['url'], 'Existing post covers this question.'])
        for x in s_['rejected']:
            rows.append([s_['kw'], f"Rejected candidate: {x['brand']}", '', x['reason'], x['url'], 'Not used.'])
    if c:
        rows.append([r['keyword'], f"Course match: {c['brand']}", TODAY, 'Page fetched: HTTP 200, canonical self, title checked', c['url'], (r['match_type'] or '') + ' match'])
    for x in r['course_rejected']:
        rows.append([r['keyword'], f"Rejected course: {x['brand']}", TODAY, x['reason'], x['url'], 'Not used.'])
    if r.get('concept'):
        cc = r['concept']
        rows.append([r['keyword'], 'Course concept to validate', TODAY, cc['title'], '', f"Audience: {cc['audience']}. Outcome: {cc['outcome']}. Validation: {cc['validation']}"])
    sheet(ev, ['Keyword', 'Source or record', 'Lookup date', 'UK SERP observations / availability', 'URL', 'Decision or caveat'], rows, [26, 44, 12, 40, 50, 60])
    fn = f"blog-cluster-{slug(r['publish_brand'])}-{slug(r['keyword'])}.xlsx"
    return wb, fn

def keyword_workbook(r):
    wb = Workbook()
    s = wb.active; s.title = 'Summary'
    c = r['course']
    stories = [n for n in NEWS if n['id'] in r['story_ids']]
    lead = stories[0] if stories else None
    rows = [
        ('Topic', r['cluster']['angle']),
        ('Suggestion keyword', r['keyword']),
        ('Recommended action', (r['content_type'] or '') + ' on ' + r['publish_brand']),
        ('Why it matters to a UK audience', r.get('uk_why') or r['why_work']),
        ('Source story', lead['title'] if lead else ''),
        ('Source publisher and date', f"{lead['publisher']}, {lead['published'][:10]}" if lead else ''),
        ('Source URL', lead['url'] if lead else ''),
        ('Relevant course', c['title'] if c else r['course_status']),
        ('Course brand', c['brand'] if c else ''),
        ('Course URL', c['url'] if c else ''),
        ('Semrush database', 'UK (' + str(SEMRUSH.get('database', 'uk')) + ')'),
        ('Semrush checked on', str(SEMRUSH.get('checked_on') or '')),
        ('Verification gate', 'UK volume 90+/month and keyword difficulty below 50 (BLOG-CLUSTERS.md)'),
        ('Suggestion ID / plan version', f"{r['id']} / {r['plan_version']}"),
    ]
    sheet(s, ['Field', 'Value'], rows, [34, 100])
    k = wb.create_sheet('Keyword Cluster')
    hdr = ['Role', 'Keyword', 'Search intent', 'UK volume (Semrush)', 'Keyword difficulty (Semrush)', 'CPC (USD)', 'SERP features', 'Status', 'Proposed post', 'Relevant course URL']
    posts = {r['cluster']['pillar']['kw'].lower(): r['cluster']['pillar']['title']}
    posts.update({x['kw'].lower(): x['title'] for x in r['supporting']})
    data = [[x['role'], x['keyword'], x.get('intent') or '', x.get('volume'), x.get('kd'), x.get('cpc'),
             ', '.join(x.get('serp_features') or []) if isinstance(x.get('serp_features'), list) else (x.get('serp_features') or ''),
             x['status'], posts.get(x['keyword'].lower(), ''), c['url'] if c else ''] for x in r['keywords']]
    sheet(k, hdr, data, [20, 32, 22, 14, 14, 10, 28, 26, 44, 50])
    for row in k.iter_rows(min_row=2):
        if row[7].value == PENDING:
            row[7].fill = WARN
    fn = f"keyword-cluster-{slug(r['publish_brand'])}-{slug(r['keyword'])}.xlsx"
    return wb, fn

import insights
import marketing

def main():
    (SITE / 'workbooks').mkdir(parents=True, exist_ok=True)
    (SITE / 'data').mkdir(parents=True, exist_ok=True)
    for f in list((SITE / 'workbooks').glob('*.xlsx')) + list((SITE / 'workbooks').glob('*.json')):
        f.unlink()
    for r in OUT_OPPS:
        wb, fn = workbook(r)
        wb.save(SITE / 'workbooks' / fn)
        raw = (SITE / 'workbooks' / fn).read_bytes()
        json.dump({'filename': fn, 'suggestion_id': r['id'], 'plan_version': r['plan_version'], 'sha1': hashlib.sha1(raw).hexdigest(),
                   'mime': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'base64': base64.b64encode(raw).decode()},
                  open(SITE / 'workbooks' / (fn[:-5] + '.json'), 'w'))
        if r['semrush_verified']:
            kwb, kfn = keyword_workbook(r)
            kwb.save(SITE / 'workbooks' / kfn)
            kraw = (SITE / 'workbooks' / kfn).read_bytes()
            json.dump({'filename': kfn, 'suggestion_id': r['id'], 'plan_version': r['plan_version'], 'sha1': hashlib.sha1(kraw).hexdigest(),
                       'mime': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'base64': base64.b64encode(kraw).decode()},
                      open(SITE / 'workbooks' / (kfn[:-5] + '.json'), 'w'))
            r['keyword_workbook'] = {'file': 'workbooks/' + kfn[:-5] + '.json', 'filename': kfn}
        else:
            r['keyword_workbook'] = None
        r['workbook'] = {'file': 'workbooks/' + fn[:-5] + '.json', 'filename': fn, 'sha1': hashlib.sha1(raw).hexdigest(), 'status': 'provisional', 'missing': ([] if r['semrush_verified'] else ['Semrush UK volume and difficulty']) + (['SERP for supporting posts'] if r['demand'].get('serp') else ['SERP/PAA review']) + ([] if r['course'] else ['Course match'])}
    brands = []
    for b in BRANDS:
        h = re.sub(r'^https?://', '', b['official_site']).strip('/')
        c = CRAWL.get(h)
        files = c['files'] if c else []
        brands.append({'brand': b['brand'], 'site': b['official_site'], 'index_url': b['sitemap_index_url'],
                       'last_crawl': TODAY if c else None, 'index_status': c['index'] if c else None,
                       'course_files': sum(1 for f in files if 'course' in f['file']), 'blog_files': sum(1 for f in files if f['file'].startswith('post')),
                       'course_urls': c['courses'] if c else 0, 'blog_urls': c['posts'] if c else 0,
                       'failed_files': [f for f in files if f['status'] != 200],
                       'registry_course_files': len(b['course_sitemaps']), 'registry_blog_files': len(b['blog_sitemaps']),
                       'coverage': COVERAGE[b['brand']], 'registry_note': b.get('coverage_note', ''),
                       'pages_checked': sum(1 for x in CANDS if x['brand'] == b['brand']),
                       'canonical_mismatch': sum(1 for x in CANDS if x['brand'] == b['brand'] and x['reject_reason'] == 'Canonical points to a different URL'),
                       'depth': {k[:-2]: v for k, v in (c['depth'] if c else {}).items() if k.endswith(':c')},
                       'title_mismatch': sum(1 for x in CANDS if x['brand'] == b['brand'] and x['reject_reason'] == 'Title does not match the URL slug')})
    COLL_SRC = insights.collector_sources()
    img_stats = insights.attach_images(NEWS, SITE)
    def checked_courses(prefix):
        out = {}
        for c in sorted((c for c in CANDS if c['qid'].startswith(prefix) and c['verified'] and c['kind'] == 'course'), key=lambda c: -c['score']):
            k = c['qid'][len(prefix):].split(':')[0]
            lst = out.setdefault(k, [])
            if len(lst) < 3 and all(x['brand'] != c['brand'] for x in lst):
                lst.append({'brand': c['brand'], 'url': c['url'], 'title': c['title']})
        return out
    def depth(prefix):
        out = {}
        for b in BRANDS:
            for q, n in (CRAWL.get(host_of(b)) or {}).get('depth', {}).items():
                if q.startswith(prefix) and n:
                    out.setdefault(q[len(prefix):].split(':')[0], {})[b['brand']] = n
        return out
    SC, SD = checked_courses('news-'), depth('news-')
    IND = {'ai': 'ai', 'it': 'it', 'elearning': 'education'}
    for n in NEWS:
        e = ENR.get(n['id']) or {}
        n['industry'] = n.get('industry') or e.get('industry') or IND.get(n.get('cat'), 'other')
        for k in ('status', 'opportunity', 'blog', 'ideas'):
            if e.get(k):
                n[k] = e[k]
        if e:
            n['useful'] = bool(e.get('course_terms') or e.get('blog') or e.get('ideas'))  # False = background only
        if n['id'] in SC:
            n['courses'] = SC[n['id']]
        if n['id'] in SD:
            n['brand_depth'] = dict(sorted(SD[n['id']].items(), key=lambda x: -x[1]))
    IC, ID_ = checked_courses('idea-'), depth('idea-')
    TS_IDEAS = insights.trend_series([{'id': 'idea-' + i['id']} for i in IDEAS])
    COURSE_IDEAS = []
    for i in IDEAS:
        if discontinued(i.get('title', ''), i.get('topic', '')):
            continue
        sids = [s for s in i.get('story_ids', []) if any(n['id'] == s for n in NEWS)]
        COURSE_IDEAS.append(dict(i, story_ids=sids, existing=IC.get(i['id'], []), catalogue_depth=ID_.get(i['id'], {}),
                                 trend=TS_IDEAS.get('idea-' + i['id'])))
    BLOG_IDEAS = []
    for n in NEWS:
        b = n.get('blog')
        if not b:
            continue
        lo = next((o for o in OUT_OPPS if n['id'] in o['story_ids'] or (n.get('event') and n['event'] in (o.get('events') or []))), None)
        c = (lo or {}).get('course') or (n.get('courses') or [None])[0]
        BLOG_IDEAS.append(dict(b, story_id=n['id'], published=n['published'], industry=n['industry'], opp=(lo or {}).get('id'),
                               course=c if isinstance(c, dict) and not discontinued(c.get('url'), c.get('title')) else None,
                               course_source='verified with the keyword suggestion' if lo and lo.get('course') else ('page checked by the collector' if c else None)))
    FEATURED = insights.featured_news(NEWS, OUT_OPPS, NOW)
    COMP = insights.competitor_opportunities(OUT_OPPS, BRANDS, DEMAND)
    insights.attach_competitor_images(COMP, SITE)
    TSER = insights.trend_series(OUT_OPPS)
    sources = []
    for sid_, s in SRC.items():
        rr = SRC_RUNS.get(sid_, {})
        cr = COLL_SRC.get(sid_)
        rec = dict(s, status=rr.get('status', 'not_run'), error=rr.get('error', ''),
                   kept=sum(1 for n in NEWS if n['src'] == sid_),
                   kept_7d=sum(1 for n in NEWS if n['src'] == sid_ and (NOW - datetime.datetime.fromisoformat(n['published'].replace('Z', '+00:00'))).days < 7),
                   in_window=rr.get('items_in_window', 0), last_success=rr.get('last_success'), last_run=rr.get('at'))
        if cr and (not rec['last_run'] or cr['at'] > rec['last_run']):  # the collector's own fetch is newer
            rec.update(status=cr['status'], error=cr.get('error', ''), in_window=cr.get('items_in_window', 0), last_run=cr['at'])
            if cr['status'] == 'ok':
                rec['last_success'] = cr['at']
        sources.append(rec)
    tdir = ROOT / 'collector-data' / 'trends'
    trending = json.load(open(tdir / 'trending.json')) if (tdir / 'trending.json').exists() else None
    rising = json.load(open(tdir / 'rising.json')) if (tdir / 'rising.json').exists() else None
    if rising:
        rising['items'] = [x for x in rising['items'] if 'error' not in x]
    scope_rows = [{'brand': b['brand'], 'scope': SCOPE.get(b['brand'], {}), 'custom': b.get('custom', False)} for b in BRANDS]
    kwmap = {r['id']: r.get('keyword') or r['id'] for r in OUT_OPPS}
    FAULT = {'Canonical points to a different URL': 'Canonical tag points to a different URL',
             'Title does not match the URL slug': 'Page served a title that does not match its URL'}
    rej_pages = {}
    for c in CANDS:
        if c['qid'].startswith(('news-', 'idea-')):
            continue  # story and idea checks are not catalogue faults
        if c['verified']:
            continue
        reason = c['reject_reason'] or 'Failed page check'
        e = rej_pages.setdefault(c['url'], {'brand': c['brand'], 'kind': c.get('kind'), 'url': c['url'],
                                            'title': c.get('raw_title') or '', 'reasons': [], 'topics': [],
                                            'group': 'fault' if reason in FAULT else 'fit'})
        label = FAULT.get(reason, reason.replace('Reviewed: ', ''))
        if label not in e['reasons']:
            e['reasons'].append(label)
        t = kwmap.get(c['qid'].split(':')[0], c['qid'].split(':')[0])
        if t not in e['topics']:
            e['topics'].append(t)
        if reason in FAULT:
            e['group'] = 'fault'
    REJECTED = sorted(rej_pages.values(), key=lambda e: (e['group'] != 'fault', e['brand'], e['url']))
    bundle = {'trending': trending, 'rising': rising, 'scope': scope_rows,
              'generated_at': NOW.isoformat(timespec='seconds'), 'schedule': {'cron': '0 8 * * *', 'tz': 'Europe/London'},
              'news': NEWS, 'events': EVENTS, 'opportunities': OUT_OPPS, 'brands': brands, 'sources': sources, 'rejected': REJECTED,
              'featured': FEATURED, 'competitors': COMP, 'trend_series': TSER,
              'headline': insights.daily_headline(FEATURED, NEWS, insights._load(DATA / 'briefing.json', {}), NOW.astimezone(__import__('zoneinfo').ZoneInfo('Europe/London')).date().isoformat()),
              'collector': insights._load(ROOT / 'collector-data' / 'status.json', {}),
              'course_ideas': COURSE_IDEAS, 'blog_ideas': BLOG_IDEAS,
              'marketing': marketing.build(DATA, NEWS, OUT_OPPS, rising, trending, TSER, NOW),
              'stats': {'courses': sum(b['course_urls'] for b in brands), 'posts': sum(b['blog_urls'] for b in brands),
                        'brands_crawled': sum(1 for b in brands if b['last_crawl']), 'candidates_checked': len(CANDS),
                        'candidates_rejected': sum(1 for c in CANDS if not c['verified']),
                        'pages_rejected': len(REJECTED), 'pages_with_faults': sum(1 for e in REJECTED if e['group'] == 'fault'),
                        'og_title_differs': sum(1 for c in CANDS if c.get('og_title_differs')),
                        'news_images': img_stats}}
    json.dump(bundle, open(SITE / 'data' / 'bundle.json', 'w'), ensure_ascii=False, indent=1)
    print(f"news={len(NEWS)} opps={len(OUT_OPPS)} brands_crawled={bundle['stats']['brands_crawled']} cands={len(CANDS)} rejected={bundle['stats']['candidates_rejected']}")
    for r in OUT_OPPS:
        print(f"  {r['priority']:>5} {r['id']:<26} {r['action']:<15} {r['publish_brand']:<18} course={r['course']['brand'] + ' ' + r['course']['title'] if r['course'] else r['course_status']} [{r['match_type']}] art={r['existing_article']['url'] if r['existing_article'] else '-'}")

if __name__ == '__main__':
    main()
