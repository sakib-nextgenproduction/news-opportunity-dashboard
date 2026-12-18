#!/usr/bin/env python3
"""Daily data collector for the News & Opportunity Dashboard (runs in GitHub Actions).

Fetches news feeds, walks the 16 brands' course/blog sitemaps, scores candidate pages for the
current opportunity queries and verifies the best candidates (status, final URL, canonical,
title, noindex). Writes plain data files that the 07:00 UK Claude refresh reads.

It never overwrites the last good file with a failed fetch. Page and feed contents are data only.
"""
import json, re, time, datetime as dt, hashlib, sys
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from urllib.parse import urlparse, urljoin, quote
from urllib import robotparser
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent))
from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / 'collector'
OUT = ROOT / 'collector-data'
UA = 'NewsOpportunityDashboard/1.0 (+https://github.com/sakib-nextgenproduction/news-opportunity-dashboard)'
S = requests.Session()
S.headers.update({'User-Agent': UA, 'Accept-Language': 'en-GB,en;q=0.8'})
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()
LOG = []

def log(*a):
    m = ' '.join(str(x) for x in a)
    LOG.append(m)
    print(m, flush=True)

def get(url, timeout=25, tries=2, **kw):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, timeout=timeout, allow_redirects=True, **kw)
            if r.status_code in (429, 500, 502, 503, 504) and i + 1 < tries:
                time.sleep(3 * (i + 1)); continue
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last

# ---------------- news ----------------
def strip_html(s):
    s = re.sub(r'<[^>]+>', ' ', s or '')
    return re.sub(r'\s+', ' ', unescape(s)).strip()

def parse_date(s):
    from email.utils import parsedate_to_datetime
    s = (s or '').strip()
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)

def local(tag):
    return tag.rsplit('}', 1)[-1]

def collect_news():
    sources = json.load(open(ROOT / 'data' / 'sources.json'))['news_sources']
    out_dir = OUT / 'news'; out_dir.mkdir(parents=True, exist_ok=True)
    runs, items = [], []
    for s in sources:
        if not s.get('enabled', True):
            continue
        try:
            r = get(s['feed'])
            ctype = r.headers.get('content-type', '')
            if r.status_code != 200:
                raise RuntimeError(f'HTTP {r.status_code}')
            if 'xml' not in ctype and not r.text.lstrip().startswith('<?xml') and '<rss' not in r.text[:500] and '<feed' not in r.text[:500]:
                raise RuntimeError('Feed returned a web page, not XML (likely a bot check); not bypassed')
            root = ET.fromstring(r.content)
            got = 0
            for el in root.iter():
                if local(el.tag) not in ('item', 'entry'):
                    continue
                f = {local(c.tag): c for c in el}
                title = strip_html((f.get('title').text if f.get('title') is not None else '') or '')
                link = ''
                if f.get('link') is not None:
                    link = (f['link'].text or '').strip() or f['link'].get('href', '')
                for c in el:
                    if local(c.tag) == 'link' and c.get('rel') in (None, 'alternate') and c.get('href'):
                        link = link or c.get('href')
                link = link.split('?')[0].split('#')[0]
                date = None
                for k in ('pubDate', 'published', 'updated', 'date'):
                    if f.get(k) is not None:
                        date = parse_date(f[k].text); break
                desc = ''
                for k in ('description', 'summary', 'content'):
                    if f.get(k) is not None:
                        desc = strip_html(f[k].text or ''); break
                if not (title and link and date) or (NOW - date).days > 14:
                    continue
                items.append({'src': s['id'], 'title': title[:300], 'url': link, 'published': date.isoformat().replace('+00:00', 'Z'),
                              'desc': desc[:200], 'id': hashlib.sha1(link.encode()).hexdigest()[:10]})
                got += 1
            runs.append({'source': s['id'], 'status': 'ok', 'items_in_window': got})
            log('news ok', s['id'], got)
        except Exception as e:
            runs.append({'source': s['id'], 'status': 'failed', 'error': str(e)[:200]})
            log('news FAILED', s['id'], e)
        time.sleep(1)
    data = {'collected_at': NOW.isoformat(timespec='seconds'), 'source_runs': runs, 'items': items}
    (out_dir / f'{TODAY}.json').write_text(json.dumps(data, ensure_ascii=False, indent=1))
    (out_dir / 'latest.json').write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return runs

# ---------------- news images ----------------
MEDIA = ROOT / 'media' / 'news'

def collect_news_images(limit=60, keep_days=10):
    """Download the publisher's own featured image (og:image / twitter:image) for recent stories.

    Only stories from the last 72 hours, curated stories first. Each image is the article's own
    image, resized to 640px wide WebP. Robots rules are respected; failures are recorded, never faked."""
    try:
        from PIL import Image
    except Exception:
        return {'status': 'skipped', 'reason': 'Pillow not installed'}
    import io, glob
    MEDIA.mkdir(parents=True, exist_ok=True)
    idx_f = OUT / 'news' / 'images.json'
    idx = json.load(open(idx_f)) if idx_f.exists() else {}
    latest = json.load(open(OUT / 'news' / 'latest.json'))['items']
    curated = set()
    for f in glob.glob(str(ROOT / 'data' / 'news_ingest_*.json')):
        try:
            d = json.load(open(f)); curated.update(i['url'] for i in (d['items'] if isinstance(d, dict) else d))
        except Exception:
            pass
    def age_h(i):
        try:
            return (NOW - dt.datetime.fromisoformat(i['published'].replace('Z', '+00:00'))).total_seconds() / 3600
        except Exception:
            return 1e9
    cand = [i for i in latest if age_h(i) <= 72 and i['url'] not in idx]
    cand.sort(key=lambda i: (i['url'] not in curated, age_h(i)))
    robots = {}
    def allowed(u):
        h = urlparse(u).scheme + '://' + urlparse(u).netloc
        if h not in robots:
            rp = robotparser.RobotFileParser()
            try:
                rr = get(h + '/robots.txt', timeout=10, tries=1)
                rp.parse(rr.text.splitlines() if rr.status_code == 200 else [])
            except Exception:
                rp.parse([])
            robots[h] = rp
        return robots[h].can_fetch(UA, u)
    got = fail = 0
    for i in cand[:limit]:
        rec = {'page': i['url'], 'checked': NOW.isoformat(timespec='seconds')}
        try:
            if not allowed(i['url']):
                raise RuntimeError('robots.txt disallows the article page')
            r = get(i['url'], timeout=20, tries=1)
            if r.status_code != 200:
                raise RuntimeError(f'article HTTP {r.status_code}')
            t = r.text[:500000]
            img = meta(t, 'og:image') or meta(t, 'og:image:url') or meta(t, 'twitter:image') or meta(t, 'twitter:image:src')
            if not img:
                raise RuntimeError('no og:image or twitter:image on the article')
            img = urljoin(r.url, unescape(img))
            if re.search(r'(govuk-opengraph-image|/default[-_]?(og|share|social)|placeholder|logo)', img, re.I):
                raise RuntimeError('publisher default image, not article-specific')
            ir = get(img, timeout=20, tries=1)
            if ir.status_code != 200 or not ir.headers.get('content-type', '').startswith('image/'):
                raise RuntimeError(f'image HTTP {ir.status_code}')
            im = Image.open(io.BytesIO(ir.content)).convert('RGB')
            if im.width < 300 or im.height < 150:
                raise RuntimeError('image too small to use')
            w = 640; h = round(im.height * w / im.width)
            im = im.resize((w, h), Image.LANCZOS)
            try:
                from faces import has_face
                if has_face(im):
                    raise RuntimeError("image shows a person's face; not reused")
            except ImportError:
                raise RuntimeError('face check unavailable; image not used')
            name = hashlib.sha1(i['url'].encode()).hexdigest()[:12] + '.webp'
            im.save(MEDIA / name, 'WEBP', quality=62, method=4)
            rec.update({'file': 'media/news/' + name, 'source_image': img, 'w': w, 'h': h})
            got += 1
        except Exception as e:
            rec['error'] = str(e)[:160]; fail += 1
        idx[i['url']] = rec
        time.sleep(0.5)
    # forget images older than keep_days so the repository stays small
    cutoff = (NOW - dt.timedelta(days=keep_days)).isoformat()
    for u, rec in list(idx.items()):
        if rec.get('checked', '') < cutoff:
            if rec.get('file'):
                (ROOT / rec['file']).unlink(missing_ok=True)
            del idx[u]
    idx_f.write_text(json.dumps(idx, indent=1))
    log('news images', got, 'saved,', fail, 'without image')
    return {'status': 'ok', 'saved': got, 'without_image': fail, 'checked': got + fail}

# ---------------- competitor blog images ----------------
def collect_competitor_images(per_keyword=6, limit=80):
    """Featured image (og:image) of the competitor blogs that rank in the saved Google UK checks.

    Same rules as news images: robots.txt respected, publisher default/logo images skipped,
    images showing a person's face skipped, 640px WebP. Only pages the build counts as
    competitor blogs (not large companies, news, official or job pages)."""
    try:
        from PIL import Image
        import io, glob
        sys.path.insert(0, str(ROOT / 'pipeline'))
        import insights
    except Exception as e:
        return {'status': 'skipped', 'reason': str(e)[:120]}
    out = ROOT / 'media' / 'competitors'; out.mkdir(parents=True, exist_ok=True)
    idx_f = OUT / 'competitors' / 'images.json'; idx_f.parent.mkdir(parents=True, exist_ok=True)
    idx = json.load(open(idx_f)) if idx_f.exists() else {}
    urls = []
    for f in sorted(glob.glob(str(ROOT / 'data' / 'serp_*.json'))):
        d = json.load(open(f))
        for kw, rec in d.get('keywords', {}).items():
            n = 0
            for r in rec.get('results', []):
                if insights.page_kind(r['url'], r.get('title', '')) == 'Blog or article' and n < per_keyword:
                    n += 1
                    if r['url'] not in urls:
                        urls.append(r['url'])
    robots = {}
    def allowed(u):
        h = urlparse(u).scheme + '://' + urlparse(u).netloc
        if h not in robots:
            rp = robotparser.RobotFileParser()
            try:
                rr = get(h + '/robots.txt', timeout=10, tries=1)
                rp.parse(rr.text.splitlines() if rr.status_code == 200 else [])
            except Exception:
                rp.parse([])
            robots[h] = rp
        return robots[h].can_fetch(UA, u)
    got = fail = 0
    for u in [x for x in urls if x not in idx][:limit]:
        rec = {'page': u, 'checked': NOW.isoformat(timespec='seconds')}
        try:
            if not allowed(u):
                raise RuntimeError('robots.txt disallows the page')
            r = get(u, timeout=20, tries=1)
            if r.status_code != 200:
                raise RuntimeError(f'page HTTP {r.status_code}')
            t = r.text[:500000]
            img = meta(t, 'og:image') or meta(t, 'og:image:url') or meta(t, 'twitter:image') or meta(t, 'twitter:image:src')
            if not img:
                raise RuntimeError('no og:image or twitter:image on the page')
            img = urljoin(r.url, unescape(img))
            if re.search(r'(govuk-opengraph-image|/default[-_]?(og|share|social)|placeholder|logo)', img, re.I):
                raise RuntimeError('site default image, not article-specific')
            ir = get(img, timeout=20, tries=1)
            if ir.status_code != 200 or not ir.headers.get('content-type', '').startswith('image/'):
                raise RuntimeError(f'image HTTP {ir.status_code}')
            im = Image.open(io.BytesIO(ir.content)).convert('RGB')
            if im.width < 300 or im.height < 150:
                raise RuntimeError('image too small to use')
            w = 640; h = round(im.height * w / im.width)
            im = im.resize((w, h), Image.LANCZOS)
            from faces import has_face
            if has_face(im):
                raise RuntimeError("image shows a person's face; not reused")
            name = hashlib.sha1(u.encode()).hexdigest()[:12] + '.webp'
            im.save(out / name, 'WEBP', quality=62, method=4)
            rec.update({'file': 'media/competitors/' + name, 'source_image': img, 'w': w, 'h': h})
            got += 1
        except Exception as e:
            rec['error'] = str(e)[:160]; fail += 1
        idx[u] = rec
        time.sleep(0.5)
    idx_f.write_text(json.dumps(idx, indent=1))
    log('competitor images', got, 'saved,', fail, 'without image')
    return {'status': 'ok', 'saved': got, 'without_image': fail}

# ---------------- catalogue ----------------
def ntok(t):
    t = t.lower()
    return t[:-1] if len(t) > 3 and t.endswith('s') and not t.endswith('ss') else t

def load_queries():
    qs = []
    for part in (ROOT / 'data' / 'queries.txt').read_text().strip().split(';'):
        qid, kind, phr = part.split('|')
        ps = []
        for x in phr.split(','):
            a, w = x.rsplit(':', 1)
            ps.append(([ntok(t) for t in a.split('-')], float(w)))
        qs.append((qid, kind, ps))
    return qs

def slug_toks(u):
    seg = [x for x in urlparse(u).path.split('/') if x]
    return set(ntok(t) for t in (seg[-1] if seg else '').split('-'))

def meta(t, prop):
    m = re.search(r'<meta[^>]+(?:property|name)=["\']' + re.escape(prop) + r'["\'][^>]+content=["\']([^"\']*)', t, re.I) or \
        re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']' + re.escape(prop) + r'["\']', t, re.I)
    return m.group(1) if m else ''

def verify(u, rp):
    o = {'st': 0, 'fin': 0, 'can': 2, 'ty': '?', 'ni': 0, 'pd': '', 'ti': '', 'og': 0}
    if rp and not rp.can_fetch(UA, u):
        o['st'] = -2; return o
    try:
        r = get(u, timeout=25)
        o['st'] = r.status_code
        o['fin'] = 1 if urlparse(r.url).path == urlparse(u).path else 0
        t = r.text[:400000]
        # Page title for checks comes from <title> (then <h1>); og:title is recorded only for
        # information and never decides whether a page passes (stale og:title is not an error).
        ht = (re.search(r'<title[^>]*>([^<]*)', t, re.I) or [None, ''])[1]
        h1 = (re.search(r'<h1[^>]*>(.*?)</h1>', t, re.I | re.S) or [None, ''])[1]
        og = meta(t, 'og:title')
        clean = lambda x: re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', x or ''))).strip()
        o['ti'] = clean(ht) or clean(h1) or clean(og)
        o['og'] = 1 if og and clean(og) and clean(og).lower()[:40] not in o['ti'].lower() else 0
        cm = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)', t, re.I)
        if cm:
            o['can'] = 1 if urlparse(urljoin(u, cm.group(1))).path == urlparse(u).path else 0
        bc = (re.search(r'<body[^>]+class=["\']([^"\']*)', t, re.I) or [None, ''])[1]
        m = re.search(r'single-(course|product|post|bundle_course|page)', bc)
        o['ty'] = m.group(1) if m else '?'
        o['ni'] = 1 if re.search(r'<meta[^>]+name=["\']robots["\'][^>]+noindex', t, re.I) else 0
        o['pd'] = meta(t, 'article:published_time')[:10]
    except Exception:
        o['st'] = -1
    return o

def crawl_brand(b, qs):
    site = b['official_site'].rstrip('/')
    host = urlparse(site).netloc
    rp = robotparser.RobotFileParser()
    try:
        rr = get(site + '/robots.txt', timeout=15, tries=1)
        rp.parse(rr.text.splitlines() if rr.status_code == 200 else [])
    except Exception:
        rp = None
    kids, ixs, custom = [], 0, b.get('custom', False)
    if b.get('sitemap_index_url'):
        try:
            r = get(b['sitemap_index_url'])
            ixs = r.status_code
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                if local(root.tag) == 'urlset':
                    kids = [b['sitemap_index_url']]  # a plain sitemap: classify each URL by its path
                else:
                    allk = [el.text.strip() for el in root.iter() if local(el.tag) == 'loc' and el.text]
                    kids = [k for k in allk if re.search(r'/(course|bundle_course|post)-sitemap\d*\.xml$', k)]
                    if not kids and custom:
                        kids = [k for k in allk if not re.search(r'(attachment|author|tag|category|page|image|video)[-_]?sitemap', k)]
        except Exception:
            ixs = ixs or -1
    if not kids and not custom:  # fall back to known child sitemaps from the registry
        kids = [x['url'] for x in b['course_sitemaps'] + b['blog_sitemaps']] + \
               [x['url'] for x in b.get('supplementary_sitemaps', []) if x.get('use_by_default')]
    H, C, B = [], [], []
    def fetch_child(u):
        try:
            r = get(u)
            if r.status_code != 200:
                return (u, r.status_code, [])
            root = ET.fromstring(r.content)
            locs = []
            for url in root.iter():
                if local(url.tag) != 'url':
                    continue
                loc = next((c.text.strip() for c in url if local(c.tag) == 'loc' and c.text), None)
                if loc:
                    locs.append(loc)
            return (u, 200, locs)
        except Exception:
            return (u, -1, [])
    with ThreadPoolExecutor(4) as ex:
        for u, st, locs in ex.map(fetch_child, kids):
            H.append((u.rsplit('/', 1)[-1], st, len(locs)))
            fam_blog = '/post-sitemap' in u
            fam_known = bool(re.search(r'/(course|bundle_course|post)-sitemap\d*\.xml$', u))
            for loc in locs:
                p = urlparse(loc).path
                segs = [x for x in p.split('/') if x]
                if re.search(r'/(category|tag|author|page|cart|checkout|my-account|login)/', p):
                    continue
                if fam_known:
                    is_blog = fam_blog
                elif re.search(r'/(courses?|training|programmes?|programs?|qualifications?|product|bundle)/', p):
                    is_blog = False
                elif re.search(r'/(blogs?|news|articles?|insights?|guides?|resources)/', p):
                    is_blog = True
                else:
                    continue  # unclassified page in a generic sitemap
                if is_blog:
                    if re.fullmatch(r'/(blogs?)?/?', p):
                        continue
                    B.append(loc)
                else:
                    if len(segs) < 2:
                        continue
                    C.append(loc)
    for it in b.get('items', []):  # rows supplied by the brand owner (CSV in the dashboard)
        u = it.get('url', '')
        if urlparse(u).netloc.replace('www.', '') != host.replace('www.', ''):
            continue
        (B if it.get('type') == 'blog' else C).append(u)
    if b.get('items'):
        H.append(('owner-supplied-list', 200, len(b['items'])))
    C, B = list(dict.fromkeys(C)), list(dict.fromkeys(B))
    # products the group no longer sells (data/catalogue_exclusions.json) never enter the catalogue
    try:
        _ex = [re.compile(x['pattern'], re.I) for x in json.load(open(ROOT / 'data' / 'catalogue_exclusions.json')).get('discontinued', [])]
    except Exception:
        _ex = []
    nC, nB = len(C), len(B)
    C = [u for u in C if not any(rx.search(urlparse(u).path.replace('-', ' ')) for rx in _ex)]
    B = [u for u in B if not any(rx.search(urlparse(u).path.replace('-', ' ')) for rx in _ex)]
    if nC - len(C) or nB - len(B):
        print(f'  {host}: left out {nC - len(C)} course and {nB - len(B)} blog URLs for discontinued products')
    CT = [(u, slug_toks(u)) for u in C]; BT = [(u, slug_toks(u)) for u in B]
    R, NCOUNT = [], []
    for qid, kind, ps in qs:
        pool = CT if kind == 'c' else BT
        sc = []
        for u, t in pool:
            s = sum(w for toks, w in ps if all(x in t for x in toks))
            s -= len(t) * 0.05
            if s >= (5 if kind == 'c' else 8):
                sc.append((s, u))
        sc.sort(reverse=True)
        NCOUNT.append((qid, len(sc)))
        top = 1 if qid.startswith(('news-', 'idea-')) else (3 if kind == 'c' else 2)  # story and course-idea checks: best page per brand only
        for s, u in sc[:top]:
            R.append((qid, u, s))
    uniq = list(dict.fromkeys(u for _, u, _ in R))
    V = {}
    with ThreadPoolExecutor(4) as ex:
        for u, o in zip(uniq, ex.map(lambda x: verify(x, rp), uniq)):
            V[u] = o
    lines = [f"BRAND\t{host}\tindex:{ixs}\tcourses:{len(C)}\tposts:{len(B)}"]
    for f, st, n in sorted(H):
        lines.append(f"H\t{f}\t{st}\t{n}")
    for qid, n in NCOUNT:
        if n:
            lines.append(f"N\t{qid}\t{n}")
    for qid, u, s in R:
        v = V[u]
        path = u.replace(site, '').replace('https://' + host, '')
        lines.append('\t'.join(['Q', qid, path, f'{s:.2f}', str(v['st']), str(v['fin']), str(v['can']), v['ty'], str(v['ni']), v['pd'], v['ti'][:90].replace('\t', ' '), 'og-differs' if v.get('og') else '']))
    ok = any(st == 200 for _, st, _ in H)
    return host, ok, lines, {'index': ixs, 'files': len(H), 'failed_files': [f for f, st, _ in H if st != 200], 'courses': len(C), 'posts': len(B), 'verified_pages': len(uniq)}

def collect_catalogue():
    reg = json.load(open(ROOT / 'brand-sitemaps.json'))
    cust_p = ROOT / 'data' / 'brands_custom.json'
    if cust_p.exists():
        for cb in json.load(open(cust_p)).get('brands', []):
            if not cb.get('official_site'):
                continue
            ex = next((x for x in reg['brands'] if x['brand'].lower() == cb['brand'].lower()), None)
            if ex:  # owner-supplied rows for an existing brand
                ex['items'] = cb.get('items', [])
            else:
                reg['brands'].append({'brand': cb['brand'], 'official_site': cb['official_site'], 'sitemap_index_url': cb.get('sitemap_index_url', ''),
                                      'course_sitemaps': [], 'blog_sitemaps': [], 'custom': True, 'items': cb.get('items', [])})
    qs = load_queries()
    out_dir = OUT / 'crawl'; out_dir.mkdir(parents=True, exist_ok=True)
    status = {}
    def one(b):
        try:
            return b, crawl_brand(b, qs)
        except Exception as e:
            return b, (None, False, None, {'error': str(e)[:200]})
    with ThreadPoolExecutor(4) as ex:
        for b, (host, ok, lines, info) in ex.map(one, reg['brands']):
            name = re.sub(r'[^a-z0-9]+', '', b['brand'].lower())
            if ok and lines:
                (out_dir / f'{name}.txt').write_text('\n'.join(lines) + '\n')
                status[b['brand']] = dict(info, status='ok', at=NOW.isoformat(timespec='seconds'))
                log('crawl ok', b['brand'], info)
            else:
                status[b['brand']] = dict(info, status='failed_kept_previous')
                log('crawl FAILED (kept previous file)', b['brand'], info)
    return status

# ---------------- Google Trends (best effort, Mondays or when keywords change) ----------------
def collect_trends(force=False):
    kws_file = ROOT / 'data' / 'trends_keywords.json'
    if not kws_file.exists():
        return {'status': 'skipped', 'reason': 'no keywords file'}
    kws = json.load(open(kws_file))
    out = OUT / 'trends'; out.mkdir(parents=True, exist_ok=True)
    prev = out / 'latest.json'
    sig = hashlib.sha1(json.dumps(kws, sort_keys=True).encode()).hexdigest()
    old = json.load(open(prev)) if prev.exists() else {}
    if not force and NOW.weekday() != 0 and old.get('keywords_sig') == sig:
        return {'status': 'skipped', 'reason': 'not Monday and keywords unchanged'}
    sess = requests.Session(); sess.headers.update({'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en-GB'})
    try:
        sess.get('https://trends.google.com/explore?geo=GB', timeout=20)
    except Exception:
        pass
    J = lambda t: json.loads(t[t.index('{'):])
    res, fails = {}, 0
    for oid, kw in kws.items():
        try:
            req = {'comparisonItem': [{'keyword': kw, 'geo': 'GB', 'time': 'today 5-y'}], 'category': 0, 'property': ''}
            r = sess.get('https://trends.google.com/trends/api/explore?hl=en-GB&tz=0&req=' + quote(json.dumps(req)), timeout=20)
            if r.status_code != 200:
                raise RuntimeError(f'HTTP {r.status_code}')
            w = next(x for x in J(r.text)['widgets'] if x['id'] == 'TIMESERIES')
            d = sess.get('https://trends.google.com/trends/api/widgetdata/multiline?hl=en-GB&tz=0&req=' + quote(json.dumps(w['request'])) + '&token=' + w['token'], timeout=20)
            tl = J(d.text)['default']['timelineData']
            allv = [p['value'][0] for p in tl]
            alld = [dt.datetime.fromtimestamp(int(p['time']), dt.timezone.utc).date().isoformat() for p in tl]
            v = allv[-52:]
            avg = lambda a: round(sum(a) / len(a)) if a else None
            res[oid] = {'trend_kw': kw, 'weeks': len(v), 'avg12m': avg(v), 'last4w': avg(v[-4:]), 'prior': avg(v[:-4]), 'zero_weeks': sum(1 for x in v if x == 0),
                        'series': {'geo': 'GB', 'window': 'past 5 years, weekly', 'start': alld[0] if alld else None, 'dates': alld, 'values': allv}}
        except Exception as e:
            fails += 1
            res[oid] = {'trend_kw': kw, 'error': str(e)[:120]}
            if fails >= 3:  # Google is limiting this runner: stop, keep previous values
                log('trends: stopped after repeated refusals')
                break
        time.sleep(4)
    ok = sum(1 for x in res.values() if 'error' not in x)
    if ok:
        merged = dict(old.get('keywords', {}))
        merged.update({k: v for k, v in res.items() if 'error' not in v})
        prev.write_text(json.dumps({'checked_on': TODAY, 'keywords_sig': sig, 'keywords': merged}, indent=1))
    log('trends', ok, 'ok of', len(kws))
    return {'status': 'ok' if ok else 'failed_kept_previous', 'ok': ok, 'of': len(kws)}

TECH = re.compile(r'\b(ai|a\.i\.|artificial intelligence|chatgpt|openai|gemini|claude|copilot|llm|nvidia|cyber|hack|ransomware|data breach|outage|microsoft|google|apple|meta|amazon|aws|tesla|robot|quantum|chip|semiconductor|software|app|iphone|android|windows|crypto|bitcoin|starlink|spacex|deepfake|algorithm|cloud|coding|python|tech)\b', re.I)
EDU = re.compile(r'\b(school|university|exam|gcse|a-level|ofsted|ofqual|ucas|student|teacher|apprentice|course|qualification|skills|degree|college|tuition)\b', re.I)

def collect_trending():
    out = OUT / 'trends'; out.mkdir(parents=True, exist_ok=True)
    geos = ['GB', 'US', 'IN', 'AU', 'CA']
    res, runs = [], []
    for g in geos:
        try:
            r = get(f'https://trends.google.com/trending/rss?geo={g}')
            if r.status_code != 200:
                raise RuntimeError(f'HTTP {r.status_code}')
            root = ET.fromstring(r.content)
            n = 0
            for it in root.iter():
                if local(it.tag) != 'item':
                    continue
                f = {}
                news = []
                for c in it:
                    t = local(c.tag)
                    if t == 'news_item':
                        ni = {local(x.tag): (x.text or '').strip() for x in c}
                        if ni.get('news_item_url', '').startswith('https://'):
                            news.append({'title': strip_html(ni.get('news_item_title', ''))[:160], 'url': ni['news_item_url'].split('?')[0], 'source': ni.get('news_item_source', '')[:60]})
                    else:
                        f[t] = (c.text or '').strip()
                title = strip_html(f.get('title', ''))
                if not title:
                    continue
                blob = title + ' ' + ' '.join(x['title'] for x in news)
                topic = 'ai_it' if TECH.search(blob) else 'education' if EDU.search(blob) else 'other'
                d = parse_date(f.get('pubDate'))
                res.append({'geo': g, 'query': title[:120], 'traffic': f.get('approx_traffic', ''), 'published': d.isoformat().replace('+00:00', 'Z') if d else '',
                            'topic': topic, 'news': news[:3]})
                n += 1
            runs.append({'geo': g, 'status': 'ok', 'items': n})
        except Exception as e:
            runs.append({'geo': g, 'status': 'failed', 'error': str(e)[:120]})
        time.sleep(2)
    ok = any(x['status'] == 'ok' for x in runs)
    if ok:
        (out / 'trending.json').write_text(json.dumps({'collected_at': NOW.isoformat(timespec='seconds'), 'runs': runs, 'items': res}, ensure_ascii=False, indent=1))
    log('trending', runs)
    return {'status': 'ok' if ok else 'failed_kept_previous', 'runs': runs}

SEEDS = ['artificial intelligence', 'ChatGPT', 'cyber security', 'machine learning', 'online courses', 'data analyst']

def collect_rising():
    out = OUT / 'trends'; out.mkdir(parents=True, exist_ok=True)
    sess = requests.Session(); sess.headers.update({'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en-GB'})
    try:
        sess.get('https://trends.google.com/explore?geo=GB', timeout=20)
    except Exception:
        pass
    J = lambda t: json.loads(t[t.index('{'):])
    res, fails = [], 0
    for geo in ['GB', '']:
        for seed in SEEDS:
            try:
                req = {'comparisonItem': [{'keyword': seed, 'geo': geo, 'time': 'today 1-m'}], 'category': 0, 'property': ''}
                r = sess.get('https://trends.google.com/trends/api/explore?hl=en-GB&tz=0&req=' + quote(json.dumps(req)), timeout=20)
                if r.status_code != 200:
                    raise RuntimeError(f'HTTP {r.status_code}')
                w = next(x for x in J(r.text)['widgets'] if x['id'] == 'RELATED_QUERIES')
                d = sess.get('https://trends.google.com/trends/api/widgetdata/relatedsearches?hl=en-GB&tz=0&req=' + quote(json.dumps(w['request'])) + '&token=' + w['token'], timeout=20)
                lists = J(d.text)['default']['rankedList']
                top = [{'query': x['query'], 'value': x.get('value')} for x in (lists[0]['rankedKeyword'] if lists else [])][:10]
                rising = [{'query': x['query'], 'growth': x.get('formattedValue', '')} for x in (lists[1]['rankedKeyword'] if len(lists) > 1 else [])][:10]
                res.append({'seed': seed, 'geo': geo or 'Worldwide', 'top': top, 'rising': rising})
            except Exception as e:
                fails += 1
                res.append({'seed': seed, 'geo': geo or 'Worldwide', 'error': str(e)[:100]})
                if fails >= 4:
                    break
            time.sleep(4)
        if fails >= 4:
            break
    ok = sum(1 for x in res if 'error' not in x)
    if ok:
        (out / 'rising.json').write_text(json.dumps({'collected_at': NOW.isoformat(timespec='seconds'), 'window': 'past 30 days', 'items': res}, ensure_ascii=False, indent=1))
    log('rising', ok, 'of', len(res))
    return {'status': 'ok' if ok else 'failed_kept_previous', 'ok': ok, 'of': len(res)}

if __name__ == '__main__':
    OUT.mkdir(exist_ok=True)
    news = collect_news()
    try:
        imgs = collect_news_images()
    except Exception as e:
        imgs = {'status': 'failed', 'error': str(e)[:200]}
    try:
        cimgs = collect_competitor_images()
    except Exception as e:
        cimgs = {'status': 'failed', 'error': str(e)[:200]}
    cat = collect_catalogue()
    tr = collect_trends(force='--trends' in sys.argv)
    tg = collect_trending()
    rs = collect_rising()
    (OUT / 'status.json').write_text(json.dumps({'collected_at': NOW.isoformat(timespec='seconds'), 'news': news, 'news_images': imgs, 'competitor_images': cimgs, 'catalogue': cat, 'trends': tr, 'trending': tg, 'rising': rs}, indent=1))
    (OUT / 'run.log').write_text('\n'.join(LOG) + '\n')
