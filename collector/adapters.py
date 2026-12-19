import datetime as dt
import html
import json
import re
import ssl
import sys
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOPICS = json.loads((ROOT / 'config/topics.json').read_text())['keywords']
EURAXESS_TAXONOMY = json.loads((ROOT / 'config/euraxess-fields.json').read_text())
SEDIA = 'https://api.tech.ec.europa.eu/search-api/prod/rest/search'
UA = 'GrantsMonitor/0.1 (public academic funding catalog; daily bounded collection)'


class SourceError(Exception):
    pass


class Node:
    def __init__(self, tag='', attrs=None, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs or []), parent, []

    def all(self, tag=None):
        for child in self.children:
            if isinstance(child, Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.all(tag)

    def text(self):
        if self.tag in ('script', 'style', 'nav'):
            return ''
        return ' '.join(' '.join(c.text() if isinstance(c, Node) else c for c in self.children).split())


class Document(HTMLParser):
    VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}

    def __init__(self, value):
        super().__init__(convert_charrefs=True)
        self.root = self.current = Node()
        self.feed(value)

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.current)
        self.current.children.append(n)
        if tag not in self.VOID:
            self.current = n

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        n = self.current
        while n.parent:
            if n.tag == tag:
                self.current = n.parent
                return
            n = n.parent

    def handle_data(self, text):
        self.current.children.append(text)


def plain(value):
    # Some SEDIA fields contain literal JSON Unicode escapes inside JSON strings.
    text = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m[1], 16)), str(value or ''))
    return Document(html.unescape(text)).root.text()


def first(metadata, key, default=None):
    value = metadata.get(key)
    return value[0] if isinstance(value, list) and value else (value if value else default)


def iso(value):
    if not value:
        return None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return value
    try:
        date = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if date.tzinfo is None:
            return None  # Never invent a time zone.
        return date.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    except ValueError:
        return None


def blank(title, description, kind, url):
    if not title or not description:
        raise SourceError('schema_changed')
    if len(description) > 50000:
        raise SourceError('record_too_large')
    return dict(title=title, description=description, summary=description[:500], kind=kind,
                organizer=None, programme=None, topics=[k for k in TOPICS if k.lower() in (title+' '+description).lower()],
                source_status='unknown', published_at=None, opens_at=None, primary_url=url,
                funding=dict(amount_min=None, amount_max=None, total_budget=None, currency=None, original=None),
                eligibility=dict(text=None, applicant_type=None, geography=None, evidence_url=url), deadlines=[])


def normalize_sedia(result):
    m = result['metadata']
    external = first(m, 'identifier')
    if not external or not first(m, 'descriptionByte'):
        raise SourceError('missing_details')
    url = 'https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/topic-details/'+urllib.parse.quote(external.lower())
    data = blank(plain(first(m,'title')), plain(first(m,'descriptionByte')), 'grant', url)
    data['organizer'] = 'European Commission'
    data['programme'] = 'Horizon Europe' if first(m,'frameworkProgramme') == '43108390' else first(m,'callTitle')
    data['source_status'] = {'31094501':'forthcoming','31094502':'open','31094503':'closed'}.get(str(first(m,'status')), 'unknown')
    conditions = plain(first(m,'topicConditions')) or None
    if conditions and len(conditions)>20000:
        raise SourceError('record_too_large')
    data['eligibility']['text'] = conditions
    actions = json.loads(first(m,'actions','[]'))
    dates, openings = set(), []
    for action in actions:
        dates.update(action.get('deadlineDates', []))
        if action.get('plannedOpeningDate'):
            openings.append(action['plannedOpeningDate'])
    # Action dates are official calendar dates. Metadata timestamps sometimes encode midnight with an offset;
    # prefer action dates, preserving their actual precision instead of inventing a 17:00 deadline.
    if not dates:
        dates.update(m.get('deadlineDate', []))
    data['opens_at'] = iso(min(openings)) if openings else iso(first(m,'startDate'))
    for i, value in enumerate(sorted(dates)):
        parsed = iso(value)
        data['deadlines'].append(dict(stage=str(i+1), value=parsed, timezone='UTC' if parsed and 'T' in parsed else None,
                                      precision=('datetime' if 'T' in parsed else 'date') if parsed else 'unknown', original=value))
    budget = first(m,'budgetOverview')
    if budget:
        # Keep the exact structured budget: topic totals are not per-project awards.
        data['funding']['original'] = budget if len(budget)<=20000 else None
    # Index ingest dates are NOT publication dates.
    data['published_at'] = None
    raw = json.dumps({k:m[k] for k in ('identifier','title','descriptionByte','topicConditions','actions','budgetOverview','status') if k in m},ensure_ascii=False)
    if len(raw)>70000:
        raw=json.dumps(data,ensure_ascii=False)
    return dict(external_id=external, data=data, raw=raw)


def euraxess_links(content):
    document = Document(content)
    links = {}
    for a in document.root.all('a'):
        href = a.attrs.get('href','')
        if re.fullmatch(r'/(?:jobs|funding)/\d+', href):
            links[href.rsplit('/',1)[-1]] = (urllib.parse.urljoin('https://euraxess.ec.europa.eu',href),a.text())
    if not links and 'Search results (0)' not in document.root.text():
        raise SourceError('schema_changed')
    return links


def is_postdoc(title):
    # English (including the observed Posdoctoral spelling), German, Swedish
    # and Norwegian titles. Do not equate EURAXESS R1/R2 with a position type.
    return bool(re.search(r'\b(?:post[ -]?do[ck]\w*|posdoctoral\w*)', title, re.I))


def taxonomy_values(nodes, key):
    by_label = {item['label'].casefold(): item['id'] for item in EURAXESS_TAXONOMY[key]}
    labels = set()
    for node in nodes:
        # EURAXESS uses nested divs for separate field/profile labels.
        leaves = [n.text() for n in node.all() if n.tag in ('div', 'li') and not any(n.all('div')) and not any(n.all('li')) and n.text()]
        labels.update(leaves or [node.text()])
    return [{'id': by_label.get(label.casefold()), 'label': label} for label in sorted(labels) if label]


def normalize_euraxess(content, url):
    document = Document(content)
    # Current cards place the actual vacancy title in the page-header content
    # block (a div); the h1 is the generic "Job offer" heading. Older cards
    # used an h1 with the same title class.
    header = next((n for n in document.root.all() if 'euraxess-page-header' in n.attrs.get('class','').split()), None)
    scope = header if header is not None else document.root
    title = next((n.text() for n in scope.all() if 'ecl-content-block__title' in n.attrs.get('class','').split() and n.text()), None)
    if not title:
        raise SourceError('schema_changed')
    fields = {}
    taxonomy_nodes = {'Research Field': [], 'Researcher Profile': []}
    date_node = None
    for dl in document.root.all('dl'):
        label=None
        for n in dl.all():
            if n.tag=='dt':
                label=n.text()
            elif n.tag=='dd' and label:
                fields[label]=n.text()
                if label in taxonomy_nodes:
                    taxonomy_nodes[label].append(n)
                if label=='Application Deadline':
                    date_node=next(n.all('time'),None)
    def section(name):
        heading=next((n for n in document.root.all('h2') if n.attrs.get('id')==name),None)
        return heading.parent.text().removeprefix(heading.text()).strip() if heading else ''
    description=section('offer-description')
    kind='grant' if '/funding/' in urllib.parse.urlsplit(url).path else 'postdoc'
    if kind=='postdoc' and not is_postdoc(title+' '+fields.get('Positions','')):
        return None  # R2 alone is insufficient; hosting invitations are not funded postdocs.
    data=blank(title,description,kind,url)
    for label, key in [('Research Field', 'research_fields'), ('Researcher Profile', 'researcher_profiles')]:
        if taxonomy_nodes[label]:
            data[key] = taxonomy_values(taxonomy_nodes[label], key)
    data['organizer']=fields.get('Organisation/Company')
    data['programme']=fields.get('Is the job funded through the EU Research Framework Programme?')
    data['eligibility']['text']=section('requirements') or None
    data['eligibility']['geography']=None  # Job location is not applicant nationality eligibility.
    posted=re.search(r'Posted on:\s*(\d{1,2} [A-Za-z]+ \d{4})',document.root.text())
    if posted:
        try:data['published_at']=dt.datetime.strptime(posted[1],'%d %B %Y').date().isoformat()
        except ValueError:pass
    original=fields.get('Application Deadline')
    parsed=iso(date_node.attrs.get('datetime')) if date_node else None
    zone=re.search(r'\(([^)]+)\)',original or '')
    if original:
        data['deadlines']=[dict(stage='1',value=parsed,timezone=zone[1] if zone else None,precision='datetime' if parsed and 'T' in parsed else 'date' if parsed else 'unknown',original=original)]
        data['source_status']='open' if parsed and parsed[:10]>=dt.datetime.now(dt.timezone.utc).date().isoformat() else 'closed' if parsed else 'unknown'
    data['funding']['original']=section('benefits') or fields.get('Salary')
    return dict(external_id=url.rsplit('/',1)[-1],data=data,raw=json.dumps({'title':title,'description':description,'fields':fields,**{key:data[key] for key in ('research_fields','researcher_profiles') if key in data}},ensure_ascii=False))


def robots_allowed(text, url, *, documented_query=False):
    """RFC 9309 wildcard matching and longest-rule precedence for User-agent: *."""
    # The publisher explicitly says "Disallow any search with parameter" and then
    # allows pagination. Keep that more conservative intent even where /jobs wins
    # against /*? under longest-path matching.
    parsed=urllib.parse.urlsplit(url)
    if parsed.query and not documented_query and not re.fullmatch(r'page=\d+',parsed.query):
        return False
    rules=[]; active=False
    for line in text.splitlines():
        line=line.split('#',1)[0].strip()
        if ':' not in line:continue
        key,value=(x.strip() for x in line.split(':',1))
        if key.lower()=='user-agent':active=value=='*'
        elif active and key.lower() in ('allow','disallow') and value:
            end=value.endswith('$');pattern=value[:-1] if end else value
            if re.match('^'+re.escape(pattern).replace(r'\*','.*')+('$' if end else ''),urllib.parse.urlsplit(url).path+('?' + urllib.parse.urlsplit(url).query if urllib.parse.urlsplit(url).query else '')):
                rules.append((len(pattern.replace('*','')),key.lower()=='allow'))
    return max(rules,default=(0,True))[1]


class HTTP:
    def __init__(self, delay=1):
        self.delay=delay; self.last=0; self.requests=0

    def request(self, url, data=None, headers=None, *, binary=False, redirect_allowed=None):
        for attempt in range(3):
            time.sleep(max(0,self.delay-(time.monotonic()-self.last)))
            self.last=time.monotonic();self.requests+=1
            try:
                req=urllib.request.Request(url,data=data,headers={'User-Agent':UA,**(headers or {})})
                context=ssl.create_default_context()
                # Bundled Python on macOS may lack the system CA bundle used by curl.
                if sys.platform=='darwin' and Path('/etc/ssl/cert.pem').exists():
                    context.load_verify_locations('/etc/ssl/cert.pem')
                if redirect_allowed:
                    class PublicRedirect(urllib.request.HTTPRedirectHandler):
                        def redirect_request(self, req, fp, code, msg, headers, newurl):
                            if not redirect_allowed(newurl):
                                raise SourceError('redirect_disallowed')
                            return super().redirect_request(req, fp, code, msg, headers, newurl)
                    opener=urllib.request.build_opener(urllib.request.HTTPSHandler(context=context),PublicRedirect())
                    response=opener.open(req,timeout=25)
                else:
                    response=urllib.request.urlopen(req,timeout=25,context=context)
                with response:
                    body=response.read(8_000_001)
                    if len(body)>8_000_000:raise SourceError('response_too_large')
                    return body if binary else body.decode('utf-8')
            except urllib.error.HTTPError as e:
                if e.code not in (429,500,502,503,504) or attempt==2:
                    raise SourceError('http_'+str(e.code)) from None
                time.sleep(min(20,2**attempt*2))
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                # On macOS the SEDIA chain is trusted by curl's native certificate store,
                # but not always by bundled Python. Keep TLS verification enabled.
                # This fallback is ONLY for the fixed public API, never secrets/callbacks.
                if isinstance(getattr(e,'reason',None),ssl.SSLError) and urllib.parse.urlsplit(url).hostname=='api.tech.ec.europa.eu' and not any(k.lower()=='authorization' for k in (headers or {})):
                    command=['curl','--silent','--show-error','--max-time','25','--max-filesize','8000000','--write-out','\n%{http_code}','--user-agent',UA]
                    for k,v in (headers or {}).items():command+=['--header',k+': '+v]
                    if data is not None:command+=['--data-binary','@-']
                    try:
                        result=subprocess.run(command+[url],input=data,capture_output=True,timeout=30)
                        content,code=result.stdout.rsplit(b'\n',1)
                        if result.returncode==0 and code==b'200':return content if binary else content.decode('utf-8')
                    except (OSError,ValueError,subprocess.TimeoutExpired):pass
                if attempt==2:raise SourceError('tls_error' if isinstance(getattr(e,'reason',None),ssl.SSLError) else 'network_error') from None
                time.sleep(2**attempt)


def sedia_search(http, query, page=1, size=50, text='***'):
    boundary='grants-monitor-form'
    parts=[]
    for key,value in {'query':query,'languages':['en'],'sort':{'field':'es_SortDate','order':'DESC'}}.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{key}.json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(value)}\r\n')
    body=(''.join(parts)+f'--{boundary}--\r\n').encode()
    result=json.loads(http.request(SEDIA+'?'+urllib.parse.urlencode(dict(apiKey='SEDIA',text=text,pageNumber=page,pageSize=size)),body,{'Content-Type':'multipart/form-data; boundary='+boundary}))
    if not isinstance(result.get('results'),list):raise SourceError('schema_changed')
    return result


def collect_sedia(config, http, known, cursor):
    page=max(1,int(cursor or 1)); scanned=0;seen=set();records=[];errors=[]
    query={'bool':{'must':[{'terms':{'type':['1','2']}},{'term':{'frameworkProgramme':config['programme']}},{'terms':{'status':['31094501','31094502']}},{'term':{'language':'en'}}]}}
    ids=[x['external_id'] for x in known[:config['detail_limit']//3]]
    # Always revisit the newest page, independently of the historical scan cursor.
    if page>1:
        newest=sedia_search(http,query,1,config['page_size']);scanned+=len(newest['results'])
        for r in newest['results']:
            external=first(r.get('metadata',{}),'identifier')
            if external and external not in ids:ids.append(external)
    next_page=page
    for _ in range(config['max_pages']):
        result=sedia_search(http,query,next_page,config['page_size']);scanned+=len(result['results'])
        for r in result['results']:
            external=first(r.get('metadata',{}),'identifier')
            if external and external not in ids:ids.append(external)
        next_page+=1
        if (next_page-1)*config['page_size']>=result.get('totalResults',0):next_page=1;break
        # Never advance past a page whose details cannot fit in this run.
        if len(ids)>=config['detail_limit']:break
    for external in ids[:config['detail_limit']]:
        if external in seen:continue
        seen.add(external)
        try:
            result=sedia_search(http,{'bool':{'must':[{'term':{'identifier':external}}]}},size=20,text='"'+external+'"')
            matches=[r for r in result['results'] if first(r.get('metadata',{}),'identifier')==external and first(r['metadata'],'descriptionByte') and first(r['metadata'],'language')=='en']
            if not matches:raise SourceError('missing_details')
            record=normalize_sedia(matches[0])
            # Stale search-index entries can point to closed details. Preserve updates for known records only.
            if record['data']['source_status']!='closed' or external in {x['external_id'] for x in known}:
                records.append(record)
        except (SourceError,ValueError,KeyError) as e:errors.append(str(e) if isinstance(e,SourceError) else 'schema_changed')
    # If capped inside a page, revisit it; known IDs rotate by last_verified_at.
    capped=len(ids)>config['detail_limit']
    return records,str(page if capped else next_page),errors,scanned,capped


def collect_euraxess(config, http, known, cursor, *, coverage=None):
    try:
        robots = http.request('https://euraxess.ec.europa.eu/robots.txt')
    except SourceError as exc:
        raise SourceError(f'{exc}:robots') from None
    front_page_only = config.get('front_page_only', False)
    page = 0 if front_page_only else max(0, int(cursor or 0))
    records, errors, seen = [], [], set()
    scanned = 0
    scanned_ids, matched_ids = set(), set()
    reported_total = None
    details_verified = 0
    next_page = page
    capped = False

    def fetch_details(links):
        nonlocal details_verified
        for external, (url, title) in links.items():
            if external in seen or not (title == 'known' or is_postdoc(title) or '/funding/' in url):
                continue
            if len(seen) >= config['detail_limit']:
                return False
            seen.add(external)
            if not robots_allowed(robots, url):
                errors.append('robots_disallowed:detail')
                continue
            try:
                record = normalize_euraxess(http.request(url), url)
                details_verified += 1
                if record:
                    records.append(record)
            except SourceError as exc:
                # Stop requests to this source on an access refusal. Already
                # verified details remain available for the partial import.
                if str(exc) == 'http_403':
                    raise SourceError('http_403:detail') from None
                errors.append(f'{exc}:detail')
            except (ValueError, KeyError):
                errors.append('schema_changed:detail')
        return True

    def fetch_page(number):
        nonlocal scanned, reported_total
        url = config['url'] + ('?page=' + str(number) if number else '')
        if not robots_allowed(robots, url):
            raise SourceError(f'robots_disallowed:list_page_{number}')
        try:
            content = http.request(url)
            found = euraxess_links(content)
        except SourceError as exc:
            raise SourceError(f'{exc}:list_page_{number}') from None
        scanned += len(found)
        scanned_ids.update(found)
        matched_ids.update(external for external, (_, title) in found.items() if is_postdoc(title))
        total = re.search(r'Search results\s*\(([\d,\s]+)\)', Document(content).root.text())
        if total:
            reported_total = int(re.sub(r'[^\d]', '', total[1]))
        return content, found

    try:
        known_links = {k['external_id']: (k['primary_url'], 'known') for k in known[:config['detail_limit']//2]}
        capped = not fetch_details(known_links)
        if page > 0 and not capped:
            _, newest = fetch_page(0)
            capped = not fetch_details(newest)
        for _ in range(config['max_pages']):
            if capped:
                break
            content, found = fetch_page(next_page)
            # Process each successfully retrieved page before advancing. A
            # later blocked page must not discard the earlier verified records.
            if not fetch_details(found):
                capped = True
                break
            if front_page_only:
                next_page = 0
                break
            next_page += 1
            if not found or 'rel="next"' not in content and not re.search(r'>\s*Next\s*<', content):
                if '?page=' + str(next_page) not in html.unescape(content):
                    next_page = 0
                    break
    except SourceError as exc:
        if not scanned and not records:
            raise
        errors.append(str(exc))
    if coverage is not None:
        coverage.update(coverage_scope='first_page' if front_page_only else 'batch', reported_total=reported_total,
                        scanned_unique=len(scanned_ids), matched_postdoc=len(matched_ids), details_verified=details_verified,
                        capped=capped, complete=False)
    return records, str(next_page), errors, scanned, capped
