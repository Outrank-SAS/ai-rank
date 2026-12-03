#!/usr/bin/env python3
"""ai-rank: see who ChatGPT, Gemini and Google AI Mode recommend in your category, what they
search for before answering, and which pages they read.

Stdlib only. Two backends:
  seoforagent  (default) one SEOforAgent key (sfa_live_...). Real ChatGPT/Gemini app and AI Mode answers incl.
               the hidden searches, plus perplexity/claude/chatgpt_api/gemini_api. $0.02 per app answer.
  dataforseo   your own DataForSEO login (chatgpt, gemini, ai_mode).

  python3 airank.py run    --prompts prompts.txt --engines chatgpt,gemini,ai_mode --repeat 3 --out runs/crm
  python3 airank.py report --run runs/crm --brand Attio --domain attio.com --competitors "HubSpot,Pipedrive,Salesforce"
"""
import argparse, base64, concurrent.futures as cf, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from collections import Counter, defaultdict

DFS_BASE = 'https://api.dataforseo.com/v3'
DFS_EP = {
    'chatgpt': '/ai_optimization/chat_gpt/llm_scraper/live/advanced',
    'gemini': '/ai_optimization/gemini/llm_scraper/live/advanced',
    'ai_mode': '/serp/google/ai_mode/live/advanced',
}
SFA_URL = os.environ.get('SEOFORAGENT_URL', 'https://seoforagent.com').rstrip('/') + '/api/v1/sfa/ai/check'
# ai-rank engine name -> SEOforAgent engine. The first three are the real consumer apps.
SFA_ENGINES = {'chatgpt': 'chatgpt_app', 'gemini': 'gemini_app', 'ai_mode': 'ai_mode',
               'chatgpt_api': 'chatgpt', 'gemini_api': 'gemini', 'perplexity': 'perplexity', 'claude': 'claude'}
SFA_MAX_PROMPTS, SFA_MAX_ANSWERS, SFA_MAX_REPEAT = 25, 60, 5
LIST_WORDS = re.compile(r'\b(best(?![ -]practice)|top \d+|top-\d+|\d+ best|alternatives?|compared|comparison|picks)\b|\bvs\b.*\bvs\b', re.I)
UA = 'Mozilla/5.0 (compatible; ai-rank/0.1)'


# ---------- helpers ----------
def die(msg):
    sys.exit(f'ai-rank: {msg}')


def post(url, body, headers, timeout=300):
    req = urllib.request.Request(url, json.dumps(body).encode(), {**headers, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def host_of(url):
    try:
        return urllib.parse.urlparse(url).hostname.lower().removeprefix('www.')
    except Exception:
        return None


def clean_url(url):
    p = urllib.parse.urlparse(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.startswith('utm_')]
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q), fragment=''))


def read_prompts(path):
    lines = [l.strip() for l in open(path, encoding='utf-8')]
    return [l for l in lines if l and not l.startswith('#')]


# ---------- DataForSEO backend ----------
def dfs_auth():
    login, pwd = os.environ.get('DATAFORSEO_LOGIN'), os.environ.get('DATAFORSEO_PASSWORD')
    if not (login and pwd):
        die('set DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD (https://app.dataforseo.com/api-access)')
    return 'Basic ' + base64.b64encode(f'{login}:{pwd}'.encode()).decode()


CITATION_KEYS = ('sources', 'references')


def collect_links(node, out):
    """Links the engine cited: only its sources/references lists, never images, inline links or chips."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in CITATION_KEYS and isinstance(v, list):
                out.extend({'url': clean_url(c['url']), 'title': c.get('title') or ''}
                           for c in v if isinstance(c, dict) and str(c.get('url', '')).startswith('http'))
            elif k != 'search_results':
                collect_links(v, out)
    elif isinstance(node, list):
        for v in node:
            collect_links(v, out)


def dfs_ask(auth, engine, prompt, location, language):
    keyword = prompt.replace('%', '%25').replace('+', '%2B')
    body = [{'keyword': keyword, 'location_code': location, 'language_code': language}]
    if engine == 'chatgpt':
        body[0]['force_web_search'] = True
    t = post(DFS_BASE + DFS_EP[engine], body, {'Authorization': auth})['tasks'][0]
    if t['status_code'] != 20000:
        raise RuntimeError(f"{t['status_code']} {t['status_message']}")
    res = (t.get('result') or [{}])[0] or {}
    text = res.get('markdown') or '\n\n'.join(
        it.get('markdown') or it.get('text') or '' for it in res.get('items') or [] if isinstance(it, dict))
    cited = []
    collect_links(res, cited)
    read = [{'url': clean_url(s['url']), 'title': s.get('title') or ''}
            for s in res.get('search_results') or [] if s.get('url')]
    return {'answer': text, 'cited': dedupe(cited), 'read': dedupe(read),
            'searches': res.get('fan_out_queries') or [], 'model': res.get('model'), 'cost': t.get('cost')}


def dedupe(links):
    seen, out = set(), []
    for l in links:
        if l['url'] not in seen:
            seen.add(l['url'])
            out.append(l)
    return out


def run_dataforseo(prompts, engines, repeat, workers, location, language):
    bad = [e for e in engines if e not in DFS_EP]
    if bad:
        die(f'dataforseo engines are {", ".join(DFS_EP)} (got {", ".join(bad)})')
    auth = dfs_auth()
    jobs = [(p, e, i) for p in prompts for e in engines for i in range(repeat)]

    def job(j):
        p, e, i = j
        err = ''
        for _ in range(3):
            try:
                r = dfs_ask(auth, e, p, location, language)
                if not r['answer'].strip():
                    raise RuntimeError('empty answer')
                return {'prompt': p, 'engine': e, 'run': i, **r}
            except Exception as ex:
                err = str(ex)
                time.sleep(2)
        return {'prompt': p, 'engine': e, 'run': i, 'error': err}

    with cf.ThreadPoolExecutor(workers) as ex:
        yield from ex.map(job, jobs)


# ---------- SEOforAgent backend ----------
def run_seoforagent(prompts, engines, repeat, brand, domain, location, language):
    key = os.environ.get('SEOFORAGENT_API_KEY') or os.environ.get('SEOFORAGENT_KEY') or read_sfa_key()
    if not key:
        die('no SEOforAgent key: run `npx seoforagent init` (saves one to ~/.config/seoforagent/key) or set SEOFORAGENT_API_KEY.'
            ' Or use your own DataForSEO login with --provider dataforseo.')
    bad = [e for e in engines if e not in SFA_ENGINES]
    if bad:
        die(f'seoforagent engines are {", ".join(SFA_ENGINES)} (got {", ".join(bad)})')
    if not 1 <= repeat <= SFA_MAX_REPEAT:
        die(f'seoforagent takes --repeat 1 to {SFA_MAX_REPEAT}')
    remote = [SFA_ENGINES[e] for e in engines]
    local = {v: k for k, v in SFA_ENGINES.items()}
    per_call = max(1, min(SFA_MAX_PROMPTS, SFA_MAX_ANSWERS // (len(engines) * repeat)))
    for i in range(0, len(prompts), per_call):
        chunk = prompts[i:i + per_call]
        body = {'prompts': chunk, 'engines': remote, 'repeat': repeat, 'full_answers': True,
                'location_code': location, 'language_code': language}
        if brand:
            body['brand'] = brand
        if domain:
            body['domain'] = domain
        try:
            r = post(SFA_URL, body, {'Authorization': f'Bearer {key}'})
        except urllib.error.HTTPError as ex:
            try:
                env = json.load(ex)
            except Exception:
                env = {}
            err = env.get('error') if isinstance(env.get('error'), dict) else {}
            hint = env.get('agent_guidance')
            die(f"seoforagent: {err.get('message') or ex}" + (f'\n{hint}' if hint else ''))
        data = r.get('data') or {}
        charged = ((r.get('cost') or {}).get('charged_usd')) or 0
        for n, a in enumerate(data.get('answers') or []):
            row = {'prompt': a.get('prompt'), 'engine': local.get(a.get('engine'), a.get('engine')), 'run': a.get('run', 0),
                   'cost': charged if n == 0 else 0}
            if not a.get('ok'):
                yield {**row, 'error': a.get('error')}
                continue
            text = a.get('untrusted_text') or {}
            yield {**row,
                   'answer': text.get('answer') or text.get('answer_preview', ''),
                   'cited': [{'url': s['url'], 'title': s.get('title') or ''} for s in a.get('sources') or []],
                   'read': [{'url': s['url'], 'title': s.get('title') or ''} for s in a.get('pages_read') or []],
                   'searches': a.get('fan_out_queries') or []}


def read_sfa_key():
    base = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    try:
        return open(os.path.join(base, 'seoforagent', 'key')).read().strip()
    except OSError:
        return None


# ---------- report ----------
def name_re(name):
    return re.compile(r'(?<![a-z0-9])' + re.escape(name.strip().lower()) + r'(?![a-z0-9])')


def first_pos(text, pattern):
    m = pattern.search(text)
    return m.start() if m else -1


def build_report(rows, brand, domain, competitors, check_lists):
    ok = [r for r in rows if not r.get('error')]
    if not ok:
        die('no successful answers in this run')
    names = [brand] + competitors
    pats = {n: name_re(n) for n in names}
    per_brand = {n: Counter() for n in names}
    by_engine = defaultdict(Counter)
    by_prompt = defaultdict(lambda: {'answers': 0, 'named': 0, 'first': Counter()})
    cited_pages, read_pages, titles, searches = Counter(), Counter(), {}, Counter()
    missed_pages = Counter()
    brand_dom = (domain or '').lower().removeprefix('www.') or None

    for r in ok:
        text = (r.get('answer') or '').lower()
        pos = {n: first_pos(text, p) for n, p in pats.items()}
        named = sorted([n for n in names if pos[n] >= 0], key=lambda n: pos[n])
        for rank, n in enumerate(named, 1):
            per_brand[n]['answers'] += 1
            per_brand[n]['pos_sum'] += rank
            if rank == 1:
                per_brand[n]['first'] += 1
        bp = by_prompt[r['prompt']]
        bp['answers'] += 1
        bp['named'] += brand in named
        if named:
            bp['first'][named[0]] += 1
        e = by_engine[r['engine']]
        e['answers'] += 1
        e['mentioned'] += brand in named
        e['first'] += bool(named) and named[0] == brand
        e['cited'] += any(host_of(c['url']) == brand_dom or (host_of(c['url']) or '').endswith('.' + str(brand_dom))
                          for c in r.get('cited') or []) if brand_dom else 0
        for q in r.get('searches') or []:
            searches[q.strip().lower()] += 1
        for c in r.get('cited') or []:
            cited_pages[c['url']] += 1
            titles.setdefault(c['url'], c.get('title') or '')
            if brand not in named:
                missed_pages[c['url']] += 1
        for c in r.get('read') or []:
            read_pages[c['url']] += 1
            titles.setdefault(c['url'], c.get('title') or '')

    n = len(ok)
    pages = Counter(cited_pages)
    pages.update(read_pages)
    lists = [u for u, _ in pages.most_common() if LIST_WORDS.search(titles.get(u, '') or u.replace('-', ' '))
             and host_of(u) != brand_dom]
    on_list = {}
    if check_lists:
        with cf.ThreadPoolExecutor(8) as ex:
            for u, hit in zip(lists[:30], ex.map(lambda u: page_mentions(u, pats[brand]), lists[:30])):
                on_list[u] = hit

    out = {
        'answers': n, 'errors': len(rows) - n, 'brand': brand,
        'share_of_voice': [
            {'name': k, 'named_in': v['answers'], 'pct': round(100 * v['answers'] / n, 1),
             'named_first': v['first'], 'avg_position': round(v['pos_sum'] / v['answers'], 1) if v['answers'] else None}
            for k, v in sorted(per_brand.items(), key=lambda kv: -kv[1]['answers'])],
        'by_engine': {k: dict(v) for k, v in by_engine.items()},
        'by_prompt': [{'prompt': k, 'answers': v['answers'], 'you_named': v['named'],
                       'named_first': v['first'].most_common(3)}
                      for k, v in sorted(by_prompt.items(), key=lambda kv: kv[1]['named'] / kv[1]['answers'])],
        'hidden_searches': searches.most_common(40),
        'top_pages': [{'url': u, 'title': titles.get(u, ''), 'cited': cited_pages[u], 'read': read_pages[u]}
                      for u, _ in pages.most_common(30)],
        'lists': [{'url': u, 'title': titles.get(u, ''), 'cited': cited_pages[u], 'read': read_pages[u],
                   'in_answers_without_you': missed_pages[u], 'you_are_on_it': on_list.get(u)} for u in lists[:30]],
    }
    return out


def page_mentions(url, pattern):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read(3_000_000).decode('utf-8', 'ignore').lower()
        return bool(pattern.search(re.sub(r'<[^>]+>', ' ', html)))
    except Exception:
        return None


def to_markdown(rep):
    L = [f"# Who AI recommends: {rep['brand']}", '',
         f"{rep['answers']} answers analysed" + (f" ({rep['errors']} failed)" if rep['errors'] else '') + '.', '',
         '## Share of voice', '', '| Brand | Named in | % | Named first | Avg position |', '|---|---|---|---|---|']
    for b in rep['share_of_voice']:
        L.append(f"| {b['name']} | {b['named_in']} | {b['pct']}% | {b['named_first']} | {b['avg_position'] or '-'} |")
    L += ['', '## By engine', '', '| Engine | Answers | You named | You first | Your site cited |', '|---|---|---|---|---|']
    for e, v in rep['by_engine'].items():
        L.append(f"| {e} | {v.get('answers', 0)} | {v.get('mentioned', 0)} | {v.get('first', 0)} | {v.get('cited', 0)} |")
    L += ['', '## By question (weakest first)', '', '| Question | You named | Named first |', '|---|---|---|']
    for q in rep['by_prompt']:
        firsts = ', '.join(f'{n} {c}x' for n, c in q['named_first']) or '-'
        L.append(f"| {q['prompt'][:80]} | {q['you_named']}/{q['answers']} | {firsts} |")
    if rep['hidden_searches']:
        L += ['', '## What the AI searched before answering', '']
        L += [f'- `{q}` ({c}x)' for q, c in rep['hidden_searches'][:25]]
    L += ['', '## Lists the AI leans on', '', '| Page | Cited | Read | Answers without you | You on it? |', '|---|---|---|---|---|']
    for p in rep['lists']:
        on = {True: 'yes', False: '**no**', None: '?'}[p['you_are_on_it']]
        L.append(f"| [{(p['title'] or p['url'])[:70]}]({p['url']}) | {p['cited']} | {p['read']} | {p['in_answers_without_you']} | {on} |")
    L += ['', '## Most used pages overall', '']
    L += [f"- [{(p['title'] or p['url'])[:80]}]({p['url']}): cited {p['cited']}, read {p['read']}" for p in rep['top_pages'][:15]]
    L += ['', '_Generated with ai-rank._', '']
    return '\n'.join(L)


# ---------- CLI ----------
def main():
    ap = argparse.ArgumentParser(prog='airank', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run', help='ask the AI engines your prompts and save every answer')
    r.add_argument('--prompts', required=True, help='text file, one buyer question per line')
    r.add_argument('--engines', default='chatgpt,gemini,ai_mode')
    r.add_argument('--repeat', type=int, default=1, help='ask each prompt N times (answers vary run to run)')
    r.add_argument('--provider', choices=['seoforagent', 'dataforseo'], default=os.environ.get('AIRANK_PROVIDER', 'seoforagent'))
    r.add_argument('--brand', help='seoforagent only: your brand name (adds mention flags to the stored result)')
    r.add_argument('--domain', help='seoforagent only: your domain')
    r.add_argument('--location', type=int, default=2840, help='DataForSEO location code (2840 = United States)')
    r.add_argument('--language', default='en')
    r.add_argument('--workers', type=int, default=10)
    r.add_argument('--out', required=True, help='run folder')
    p = sub.add_parser('report', help='turn a run into a report')
    p.add_argument('--run', required=True)
    p.add_argument('--brand', required=True)
    p.add_argument('--domain')
    p.add_argument('--competitors', default='', help='comma separated')
    p.add_argument('--check-lists', action='store_true', help='open each cited list and check if you are on it')
    a = ap.parse_args()

    if a.cmd == 'run':
        prompts = read_prompts(a.prompts)
        engines = [e.strip() for e in a.engines.split(',') if e.strip()]
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, 'answers.jsonl')
        it = (run_dataforseo(prompts, engines, a.repeat, a.workers, a.location, a.language) if a.provider == 'dataforseo'
              else run_seoforagent(prompts, engines, a.repeat, a.brand, a.domain, a.location, a.language))
        done = fails = 0
        cost = 0.0
        with open(path, 'w') as f:
            for row in it:
                f.write(json.dumps(row) + '\n')
                f.flush()
                done += 1
                fails += bool(row.get('error'))
                cost += row.get('cost') or 0
                print(f'\r{done} answers, {fails} failed', end='', file=sys.stderr)
        print(f'\nsaved {path}' + (f' (cost ${cost:.2f})' if cost else ''), file=sys.stderr)
    else:
        rows = [json.loads(l) for l in open(os.path.join(a.run, 'answers.jsonl'))]
        comps = [c.strip() for c in a.competitors.split(',') if c.strip()]
        rep = build_report(rows, a.brand, a.domain, comps, a.check_lists)
        json.dump(rep, open(os.path.join(a.run, 'report.json'), 'w'), indent=2)
        md = to_markdown(rep)
        open(os.path.join(a.run, 'report.md'), 'w').write(md)
        print(md)


if __name__ == '__main__':
    main()
