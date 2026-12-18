"""Derived views for the dashboard: featured news, competitor ranking opportunities,
Google Trends series and source health. Imported by build.py; reads only repository data.

Nothing here invents numbers: every figure comes from a collector file, a curated news
ingest file or a dated SERP evidence file. Missing evidence is reported as missing.
"""
import datetime as dt
import glob
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse, quote_plus

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
CD = ROOT / 'collector-data'


def _load(p, default):
    try:
        return json.load(open(p))
    except Exception:
        return default


def _ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None


def host(u):
    return urlparse(u).netloc.lower().removeprefix('www.')


# ---------------------------------------------------------------- images
def attach_images(news, site_dir):
    """Give each story its publisher's own image when the collector saved one."""
    idx = _load(CD / 'news' / 'images.json', {})
    out = Path(site_dir) / 'media' / 'news'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for it in news:
        rec = idx.get(it['url'])
        if rec and rec.get('file') and (ROOT / rec['file']).exists():
            it['img'] = rec['file']
            it['img_ratio'] = round(rec.get('w', 16) / max(rec.get('h', 9), 1), 3)
            shutil.copy(ROOT / rec['file'], out / Path(rec['file']).name)
            n += 1
    return {'with_image': n, 'checked': len(idx), 'without_image': sum(1 for r in idx.values() if r.get('error'))}


# ---------------------------------------------------------------- featured news
def featured_news(news, opps, now):
    """Pick a lead and supporting stories: AI, IT, worldwide, and industry news that is useful to us.

    Window: 24 hours, widened to 72 hours (then 7 days) when there are too few stories.
    Momentum: independent publishers covering the same development (curated event groups).
    Impact: global source, the story feeds a keyword suggestion, curator's relevance rating.
    One card per development; at least one card per sector where the window allows."""
    by_event = {}
    for n in news:
        by_event.setdefault(n.get('event') or n['id'], []).append(n)
    linked = {e for o in opps for e in o.get('events', [])}
    chosen_window = None
    pool = []
    for hours in (24, 72, 168):
        pool = [n for n in news if (now - (_ts(n['published']) or now)).total_seconds() <= hours * 3600
                and (n['cat'] in ('ai', 'it') or n.get('region') == 'global' or n.get('useful'))]  # AI, IT, worldwide, and industry news with a course or content use
        events = {n.get('event') or n['id'] for n in pool}
        if len(events) >= 8:
            chosen_window = hours
            break
    chosen_window = chosen_window or 168
    cards = []
    for ev in {n.get('event') or n['id'] for n in pool}:
        members = [n for n in pool if (n.get('event') or n['id']) == ev]
        group = by_event.get(ev, members)
        pubs = sorted({g['publisher'] for g in group})
        recent = [g for g in group if (now - (_ts(g['published']) or now)).total_seconds() <= 72 * 3600] or members
        rep = sorted(recent, key=lambda n: (1 if n.get('img') else 0, 1 if n['region'] == 'global' else 0, n['published']), reverse=True)[0]
        age_h = min((now - _ts(g['published'])).total_seconds() for g in members) / 3600
        score = (3 * min(len(pubs), 4)
                 + (2 if any(g['region'] == 'global' for g in group) else 0)
                 + (3 if age_h <= 24 else 2 if age_h <= 48 else 1 if age_h <= 72 else 0)
                 + (2 if ev in linked else 0)
                 + {'high': 1, 'medium': 0.5}.get(rep.get('uk'), 0)
                 + (3 if any(g.get('useful') for g in group) else 0)
                 - (4 if ev not in linked and not any(g.get('useful') for g in group) and any(g.get('useful') is False for g in group) else 0))  # background only
        why = []
        if len(pubs) > 1:
            why.append(f'{len(pubs)} publishers covered it')
        if any(g['region'] == 'global' for g in group):
            why.append('worldwide development')
        if ev in linked:
            why.append('feeds a keyword suggestion')
        if any(g.get('useful') for g in group):
            why.append('points to a course or content opportunity')
        cards.append({'id': rep['id'], 'event': ev, 'latest_report': max(m['published'] for m in members), 'score': round(score, 1), 'coverage': len(pubs),
                      'publishers': pubs[:6], 'related': [g['id'] for g in group if g['id'] != rep['id']][:6],
                      'why': ', '.join(why) or 'recent and relevant', 'cat': rep['cat']})
    cards.sort(key=lambda c: (-c['score'], c['id']))
    picked, cats = [], set()
    if cards:
        # The lead is the strongest development; among the three strongest, one with a usable
        # publisher image is preferred so the homepage opens on a real article picture.
        imgd = {n['id'] for n in news if n.get('img')}
        lead = next((c for c in cards[:3] if c['id'] in imgd), cards[0])
        lead['lead_reason'] = 'highest impact score' if lead is cards[0] else 'one of the three highest impact scores, with a publisher image'
        picked.append(lead); cats.add(lead['cat'])
    for c in cards:  # one per remaining sector first
        if len(picked) >= 6:
            break
        if c not in picked and c['cat'] not in cats:
            picked.append(c); cats.add(c['cat'])
    for c in cards:
        if len(picked) >= 6:
            break
        if c not in picked:
            picked.append(c)
    return {'window_hours': chosen_window, 'selected_at': now.isoformat(timespec='seconds'),
            'method': 'Recency window 24h, widened to 72h or 7 days when fewer than six developments; momentum = independent publishers per development; one card per development, sector balance across AI, IT and e-learning.',
            'items': picked}


# ---------------------------------------------------------------- competitor rankings
OFFICIAL = re.compile(r'((^|\.)gov\.uk$|(^|\.)gov$|(^|\.)nhs\.uk$|(^|\.)ico\.org\.uk$|(^|\.)europa\.eu$|wikipedia\.org$|(^|\.)ac\.uk$|(^|\.)edu$|(^|\.)police\.uk$|ofqual|parliament\.uk$|(^|\.)unesco\.org$|(^|\.)oecd\.org$|(^|\.)nist\.gov$|(^|\.)arxiv\.org$|sciencedirect\.com$|tandfonline\.com$|(^|\.)turing\.ac\.uk$)')
FORUM = re.compile(r'(reddit\.com|quora\.com|youtube\.com|linkedin\.com|facebook\.com|(^|\.)x\.com|twitter\.com|medium\.com|tiktok\.com|amazon\.co\.uk|github\.com)$')
ARTICLE = re.compile(r'/(blog|blogs|news|article|articles|insights?|guides?|resources|learn|learning-centre|knowledge|hub|library|explained|what-is|topics?|academy|post|posts|magazine|stories)(/|$)|/what-is-|/how-to-|/\d{4}/\d{2}/', re.I)
PRODUCT = re.compile(r'/(courses?|training|product|products|pricing|shop|qualifications?|certifications?|solutions?|services?)(/|$)', re.I)


JOBS = re.compile(r'(indeed\.|reed\.co\.uk|totaljobs\.com|glassdoor\.|cv-library\.co\.uk|monster\.|jobsite\.co\.uk|adzuna\.|guardianjobs|nhsjobs|civilservicejobs|ziprecruiter\.|simplyhired\.)')
DOCS = re.compile(r'^(support|docs|learn|help|developer|developers|kb|adoption)\.')
ARTICLE_TITLE = re.compile(r'(^what (is|are|does)\b|^how (to|do|does|can)\b|^why\b|\bexplained\b|\bguide\b|\btips\b|\bvs\.?\b|\bversus\b|\bbest\b.*\b(20\d\d|tools|ways)\b|\bwhat you need to know\b|\b\d+ (ways|tips|steps|examples|reasons|things)\b|\?$|\bcomplete\b|\bintroduction\b|\bbeginner)', re.I)

_EX = _load(DATA / 'competitor_exclusions.json', {})
LARGE = sorted(set(_EX.get('large_companies', [])) - set(_EX.get('news_publishers', [])))
NEWS = sorted(set(_EX.get('news_publishers', [])))

def _in(h, doms):
    return any(h == d or h.endswith('.' + d) or h.startswith(d + '.') for d in doms)

def page_kind(u, title=''):
    """Classify a ranking page. Only 'Blog or article' pages count as competitors:
    official and reference sites, job listings, forums and video, help documentation,
    course or product pages, home pages and PDFs are other results, not blog competitors."""
    h, p = host(u), urlparse(u).path
    if OFFICIAL.search(h):
        return 'Official or reference'
    if _in(h, LARGE):
        return 'Large company or technology vendor'
    if _in(h, NEWS):
        return 'News publisher'
    if JOBS.search(h) or re.search(r'/(jobs?|vacanc(y|ies)|careers?)(/|$)', p, re.I):
        return 'Job listing'
    if FORUM.search(h):
        return 'Forum, social or video'
    if p.lower().endswith('.pdf'):
        return 'Document (PDF)'
    if DOCS.search(h) or re.search(r'/(docs|documentation|help|support)(/|$)', p, re.I):
        return 'Help documentation'
    if ARTICLE.search(p):
        return 'Blog or article'
    if PRODUCT.search(p):
        return 'Course or product page'
    if p.strip('/') == '':
        return 'Home page'
    slug = [x for x in p.split('/') if x]
    if ARTICLE_TITLE.search(title or '') or (slug and len(slug[-1].split('-')) >= 4):
        return 'Blog or article'
    return 'Other page'



def competitor_opportunities(opps, brands_registry, demand):
    brand_hosts = {}
    for b in brands_registry:
        brand_hosts[host(b['official_site'])] = b['brand']
    def our_brand(u):
        h = host(u)
        for bh, name in brand_hosts.items():
            if h == bh or h.endswith('.' + bh):
                return name
        return None
    # Full SERP evidence files: data/serp_<date>.json (provider, query, depth, positions, URLs, titles)
    serp = {}
    for f in sorted(glob.glob(str(DATA / 'serp_*.json'))):
        d = _load(f, {})
        for kw, rec in d.get('keywords', {}).items():
            serp[kw.lower()] = dict(rec, source=d.get('source'), engine=d.get('engine'), params=d.get('params'),
                                    checked_on=rec.get('checked_on') or d.get('checked_on'), file=Path(f).name)
    # Domain-level evidence carried from the Google UK check recorded in demand files
    partial = {}
    for oid, k in demand.get('keywords', {}).items():
        if k.get('serp_kw') and k.get('top'):
            partial[k['serp_kw'].lower()] = {'top': k['top'], 'checked_on': k.get('serp_checked_on'), 'note': k.get('note', '')}
    rows, existing = [], []
    for o in opps:
        for k in o.get('keywords', []):
            if k['role'] == 'Related query' or 'Transactional' in (k.get('intent') or ''):
                continue
            kw = k['keyword']
            base = {'id': 'cmp-' + re.sub(r'[^a-z0-9]+', '-', (o['id'] + '-' + kw).lower()).strip('-')[:70],
                    'opportunity': o['id'], 'topic': o['keyword'], 'origin': o.get('origin', 'uk'),
                    'story_ids': o.get('story_ids', [])[:3], 'keyword': kw, 'role': k['role'],
                    'intent': k.get('intent') or 'Informational', 'intent_source': 'Semrush' if k.get('status') in ('Verified', 'Below threshold') else 'Estimated from the topic and results',
                    'recommended_brand': o['publish_brand'],
                    'google_url': 'https://www.google.co.uk/search?q=' + quote_plus(kw) + '&gl=uk&hl=en-GB'}
            full = serp.get(kw.lower())
            if full:
                res = full.get('results', [])
                ours = [dict(r, brand=our_brand(r['url'])) for r in res if our_brand(r['url'])]
                ext = [dict(r, domain=host(r['url']), kind=page_kind(r['url'], r.get('title', ''))) for r in res if not our_brand(r['url'])]
                comp = [c for c in ext if c['kind'] == 'Blog or article']
                n_org = full.get('organic_results_found', len(res))
                ev = {'verification': 'Verified', 'checked_on': full.get('checked_on'), 'depth': n_org,
                      'source': full.get('source'), 'query': kw, 'engine': full.get('engine') or 'google.co.uk', 'file': full.get('file')}
                if ours:
                    existing.append(dict(base, **ev, brand_rankings=[{'brand': r['brand'], 'position': r['pos'], 'url': r['url'], 'title': r.get('title', '')} for r in ours]))
                    continue
                others = [c for c in ext if c['kind'] != 'Blog or article']
                rows.append(dict(base, **ev, status_note=f"None of our 16 brands in the {n_org} Google UK organic results checked (first two results pages); deeper results not checked",
                                 competitors=[{'position': c['pos'], 'domain': c['domain'], 'title': c.get('title', ''), 'url': c['url'], 'kind': c['kind']} for c in comp],
                                 other_results=[{'position': c['pos'], 'domain': c['domain'], 'title': c.get('title', ''), 'url': c['url'], 'kind': c['kind']} for c in others],
                                 competitor_blogs=len(comp),
                                 action=('Create a content cluster (pillar and supporting posts)' if len(comp) >= 3 else
                                         'Create a new blog post' if comp else
                                         'Write a blog post: no competitor blogs rank yet, the results are official, product or help pages')))
                continue
            part = partial.get(kw.lower())
            if part:
                ours = [(i + 1, d) for i, d in enumerate(part['top']) if our_brand('https://' + d)]
                ev = {'verification': 'Domains only', 'checked_on': part['checked_on'], 'depth': len(part['top']),
                      'source': 'Google UK results page viewed in Chrome (gl=uk); domains recorded in order, page URLs and titles not recorded',
                      'query': kw, 'engine': 'google.co.uk'}
                if ours:
                    existing.append(dict(base, **ev, brand_rankings=[{'brand': our_brand('https://' + d), 'position': None, 'order': i, 'url': '', 'title': ''} for i, d in ours]))
                    continue
                rows.append(dict(base, **ev, status_note=f"No configured brand among the {len(part['top'])} domains recorded; deeper results not checked",
                                 competitors=[{'position': None, 'order': i + 1, 'domain': d, 'title': '', 'url': '', 'kind': 'Page type not recorded'} for i, d in enumerate(part['top'])
                                              if not (OFFICIAL.search(d) or FORUM.search(d) or JOBS.search(d) or _in(d, LARGE) or _in(d, NEWS))],
                                 other_results=[{'position': None, 'order': i + 1, 'domain': d, 'title': '', 'url': '', 'kind': page_kind('https://' + d + '/')} for i, d in enumerate(part['top'])
                                                if OFFICIAL.search(d) or FORUM.search(d) or JOBS.search(d) or _in(d, LARGE) or _in(d, NEWS)],
                                 competitor_blogs=None, serp_note=part['note'],
                                 action='Verify page-level rankings before writing'))
                continue
            rows.append(dict(base, verification='Not checked', checked_on=None, depth=0, source=None, query=kw, engine='google.co.uk',
                             status_note='No Google UK ranking data yet: needs a SERP data provider', competitors=[], other_results=[], competitor_blogs=None,
                             action='Check Google UK rankings first'))
    order = {'Verified': 0, 'Domains only': 1, 'Not checked': 2}
    rows.sort(key=lambda r: (order[r['verification']], -(r['competitor_blogs'] or 0), r['topic'], r['keyword']))
    return {'rows': rows, 'existing_brand_rankings': existing,
            'provider': {'full_serp_files': sorted({r.get('file') for r in rows + existing if r.get('file')}),
                         'note': 'Page-level Google UK rankings (positions, URLs, titles, top 100) need an authorised SERP data provider: '
                                 'the Semrush connector (Organic Results report, UK database), an Ahrefs plan with SERP Overview, or a SERP API key for the collector. '
                                 'None is connected, so only domain-level evidence from the 17 December Google UK check is shown.'}}


# ---------------------------------------------------------------- trends series
def trend_series(opps):
    d = _load(CD / 'trends' / 'latest.json', {})
    out = {}
    for o in opps:
        k = d.get('keywords', {}).get(o['id'])
        s = (k or {}).get('series')
        if not s or not s.get('values'):
            continue
        months = {}
        for day, v in zip(s['dates'], s['values']):
            months.setdefault(day[:7], []).append(v)
        mk = sorted(months)
        out[o['id']] = {'keyword': k['trend_kw'], 'geo': s.get('geo', 'GB'), 'checked_on': d.get('checked_on'),
                        'weekly_dates': s['dates'][-52:], 'weekly': s['values'][-52:],
                        'months': mk, 'monthly': [round(sum(months[m]) / len(months[m]), 1) for m in mk]}
    return out


# ---------------------------------------------------------------- source health
def collector_sources():
    d = _load(CD / 'news' / 'latest.json', {})
    return {r['source']: dict(r, at=d.get('collected_at')) for r in d.get('source_runs', [])}


def attach_competitor_images(comp, site_dir):
    """Add the collector's saved featured image to each competitor blog, and copy the files."""
    idx = _load(CD / 'competitors' / 'images.json', {})
    out = Path(site_dir) / 'media' / 'competitors'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in comp.get('rows', []):
        for c in r.get('competitors', []):
            rec = idx.get(c.get('url'))
            if rec and rec.get('file') and (ROOT / rec['file']).exists():
                c['img'] = rec['file']
                shutil.copy(ROOT / rec['file'], out / Path(rec['file']).name)
                n += 1
    comp['images'] = {'with_image': n, 'checked': len(idx)}


def daily_headline(featured, news, briefing, today):
    """The Today headline always describes the lead featured story.

    A headline written by the daily run (data/briefing.json) is used only when it is dated today
    and names the same lead development (lead_event) that the featured section shows; otherwise
    the headline is built from the lead story's own summary, which was written in our words when
    the story was ingested. Runs on every build, so the collector's rebuilds keep it current too.
    """
    items = (featured or {}).get('items') or []
    if not items:
        return None
    lead = items[0]
    by = {n['id']: n for n in news}
    n = by.get(lead['id'])
    if not n:
        return None
    ev = n.get('event') or n['id']
    out = {'date': today, 'lead_id': n['id'], 'lead_event': ev, 'lead_title': n['title'],
           'publishers': lead.get('publishers') or [n['publisher']], 'selected_at': featured.get('selected_at')}
    b = briefing or {}
    if b.get('date') == today and b.get('lead_event') == ev and (b.get('headline') or '').strip():
        return dict(out, text=b['headline'].strip(), source='daily run')
    s = (n.get('summary') or '').strip()
    first = re.split(r'(?<=[a-z0-9%)])[.;]\s+', s)[0].rstrip('.;') if s else ''
    text = first if 30 <= len(first) <= 170 else (s[:167].rsplit(' ', 1)[0] + '…' if len(s) > 170 else s) or n['title']
    return dict(out, text=text, source='lead story summary')
