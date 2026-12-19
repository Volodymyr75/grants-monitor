"""Bounded postdoc collection from public university pages, RSS and Jobbnorge."""
from __future__ import annotations
import datetime as dt
import json
import re
import urllib.parse as urlparse
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .adapters import Document, SourceError, blank, iso, is_postdoc, plain, robots_allowed
from .additional import deadline, original_record


@dataclass(frozen=True)
class Vacancy:
    key: str
    url: str
    title: str
    published: str | None = None
    category: str | None = None
    reference: str | None = None

    @property
    def postdoc(self):
        return is_postdoc(self.title) or bool(self.category and is_postdoc(self.category))


# Each route is limited to the public entry points confirmed in the audit.
ROUTES = {
    'kth': (r'/lediga-jobb/(?:rss/|\d+)', r'(?:l=en)?'),
    'tum': (r'/stellen(?:/feed\.xml|/\d+-[\w-]+)?', r'(?:page=\d+|lang=de)?'),
    'ethz': (r'(?:/site/index|/job/view/JOPG_ethz_[\w-]+)', r''),
    'aalto': (r'/en/open-positions(?:/[\w-]+)?', r'(?:page=\d+)?'),
    'jobbnorge': (r'/v3/Jobs', r'results=\d+&page=\d+'),
}


class PublicJobs:
    def __init__(self, http, config):
        self.http = http
        self.source = config['id']
        self.origin = 'https://' + urlparse.urlsplit(config['url']).netloc
        target = self.origin + '/robots.txt'
        try:
            self.robots = http.request(target, redirect_allowed=lambda url: url == target)
        except SourceError as exc:
            # The documented Jobbnorge public API has no robots.txt. A 403
            # blocks all further requests, including on this API host.
            if self.source != 'jobbnorge' or str(exc) != 'http_404':
                raise SourceError(f'{exc}:robots') from None
            self.robots = ''
        if '<html' in self.robots.lower():
            raise SourceError('invalid_robots')

    def allowed(self, url):
        parts = urlparse.urlsplit(url)
        path_rule, query_rule = ROUTES[self.source]
        if (f'{parts.scheme}://{parts.netloc}' != self.origin or parts.fragment
                or not re.fullmatch(path_rule, parts.path) or not re.fullmatch(query_rule, parts.query)):
            return False
        if parts.query:
            # A query is allowed only on these audited list/feed/API routes.
            if self.source == 'tum' and not ((parts.path == '/stellen' and parts.query.startswith('page=')) or (parts.path == '/stellen/feed.xml' and parts.query == 'lang=de')):
                return False
            if self.source == 'aalto' and parts.path != '/en/open-positions':
                return False
            if self.source == 'kth' and not re.fullmatch(r'/lediga-jobb/\d+', parts.path):
                return False
        return robots_allowed(self.robots, url, documented_query=True)

    def get(self, url, stage):
        if not self.allowed(url):
            raise SourceError(f'robots_disallowed:{stage}')
        try:
            return self.http.request(url, redirect_allowed=self.allowed)
        except SourceError as exc:
            raise SourceError(f'{exc}:{stage}') from None

    def vacancy(self, url, title, published=None, category=None, reference=None):
        parts = urlparse.urlsplit(urlparse.urljoin(self.origin, url))
        host = urlparse.urlsplit(self.origin).hostname
        # RSS publishes the same KTH public route on the canonical alias.
        if parts.hostname != host and not (self.source == 'kth' and parts.hostname in ('kth.se', 'www.kth.se')):
            raise SourceError('unexpected_vacancy_host')
        if parts.scheme != 'https' or parts.username or parts.password:
            raise SourceError('unexpected_vacancy_url')
        # KTH exposes an English version via the official language link. The
        # vacancy ID stays the same and Swedish-only adverts still parse.
        canonical = self.origin + parts.path + ('?l=en' if self.source == 'kth' else '')
        if not self.allowed(canonical):
            raise SourceError('unexpected_vacancy_path')
        key = parts.path.rsplit('/', 1)[-1]
        if self.source == 'tum':
            key = key.split('-', 1)[0]
        return Vacancy(key, canonical, title, published, category, reference)


def class_node(doc, name):
    node = next((n for n in doc.root.all() if name in n.attrs.get('class', '').split()), None)
    if node is None:
        raise SourceError('schema_changed')
    return node


def require_title(doc):
    title = next((n.text() for n in doc.root.all('h1') if n.text()), '')
    if not title:
        raise SourceError('schema_changed')
    return title


def dot_date(value):
    return dt.datetime.strptime(value, '%d.%m.%Y').date().isoformat()


def kth_date(value):
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return dt.date.fromisoformat(value).isoformat()
    return dt.datetime.strptime(value, '%d.%b.%Y').date().isoformat()


def job_status(closes, listed):
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    if closes:
        return 'closed' if closes < now[:len(closes)] else 'open'
    return 'open' if listed else 'unknown'


def set_schedule(data, published, closes, original=None, zone=None, listed=True):
    data['published_at'] = published
    if closes:
        data['deadlines'] = [deadline(closes, original or closes, zone)]
    data['source_status'] = job_status(closes, listed)


def normalize_kth(content, vacancy, listed):
    doc = Document(content)
    title = require_title(doc)
    if not is_postdoc(title):
        raise SourceError('position_type_changed')
    body = class_node(doc, 'job-details-content').text()
    data = blank(title, body, 'postdoc', vacancy.url)
    data['organizer'] = 'KTH Royal Institute of Technology'
    pattern = r'(\d{4}-\d{2}-\d{2}|\d{1,2}\.[A-Za-z]{3}\.\d{4})'
    published = re.search(r'(?:Publicerat|Published)\s+' + pattern, body, re.I)
    closes = re.search(r'(?:Sista ansökningsdag|Last application date|Application deadline)\s*:?\s*' + pattern, body, re.I)
    # KTH RSS pubDate is the closing date, so only explicit detail labels
    # provide publication/deadline evidence.
    if not published or not closes:
        raise SourceError('schedule_unrecognized')
    set_schedule(data, kth_date(published[1]), kth_date(closes[1]), closes.group(), listed=listed)
    return original_record(vacancy.key, data)


def normalize_tum(content, vacancy, listed):
    doc = Document(content)
    posting = None
    for node in doc.root.all('script'):
        if node.attrs.get('type') != 'application/ld+json':
            continue
        candidate = json.loads(''.join(c for c in node.children if isinstance(c, str)))
        if isinstance(candidate, dict) and candidate.get('@type') == 'JobPosting':
            posting = candidate
            break
    if not posting:
        raise SourceError('schema_changed')
    reference = posting.get('identifier', {}).get('value')
    if not isinstance(reference, str) or not re.fullmatch(r'TUM-\d{4}-\d+', reference) or (vacancy.reference and reference != vacancy.reference):
        raise SourceError('unexpected_vacancy_id')
    title = posting.get('title', '')
    current_category = any('job-chip' in node.attrs.get('class', '').split() and node.text().casefold() == 'postdoc' for node in doc.root.all('li'))
    if not is_postdoc(title) and not current_category:
        raise SourceError('position_type_changed')
    data = blank(title, plain(posting.get('description')), 'postdoc', vacancy.url)
    data['organizer'] = posting.get('hiringOrganization', {}).get('name') or 'Technische Universität München'
    data['programme'] = posting.get('hiringOrganization', {}).get('department')
    original = posting.get('validThrough')
    closes = iso(original)
    published = iso(posting.get('datePosted'))
    if original and not closes:
        raise SourceError('schedule_unrecognized')
    set_schedule(data, published, closes, original, 'Europe/Berlin' if closes and 'T' in closes else None, listed)
    for node in doc.root.all('h2'):
        if node.text() == 'Ihr Profil':
            data['eligibility']['text'] = node.parent.text().removeprefix(node.text()).strip() or None
        if node.text() == 'Unser Angebot':
            data['funding']['original'] = node.parent.text().removeprefix(node.text()).strip() or None
    return original_record(reference, data)


def explicit_deadline(body):
    # Only match a date connected to an explicit application deadline. Avoid
    # publication, employment start and interview dates.
    label = r'(?:application deadline(?: is)?|deadline for (?:applications|submission)(?: is)?|apply (?:by|until)|applications (?:must be submitted|are accepted) (?:by|until)|bewerbungsfrist(?: bis)?|bewerbungsschluss|bis zum)\s*:?\s*'
    date_pattern = r'(\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+\s+\d{4}|[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})'
    match = re.search(label + date_pattern + r'(?:\s*\((\d{2}:\d{2})\s+(EET|EEST|CET|CEST|UTC)\))?', body, re.I)
    if not match:
        return None, None, None
    value = re.sub(r'(\d)(?:st|nd|rd|th)\b', r'\1', match[1], flags=re.I).replace(',', '')
    for fmt in ('%d.%m.%Y', '%d %B %Y', '%B %d %Y'):
        try:
            day = dt.datetime.strptime(value, fmt).date()
            break
        except ValueError:
            day = None
    if not day:
        return None, None, None
    if match[2]:
        offsets = {'EET': 2, 'EEST': 3, 'CET': 1, 'CEST': 2, 'UTC': 0}
        zone = match[3].upper()
        local = dt.datetime.combine(day, dt.time.fromisoformat(match[2]), dt.timezone(dt.timedelta(hours=offsets[zone])))
        return local.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'), match.group(), zone
    return day.isoformat(), match.group(), None


def normalize_ethz(content, vacancy, listed):
    doc = Document(content)
    title = require_title(doc)
    body = class_node(doc, 'description').text()
    if not is_postdoc(title):
        raise SourceError('position_type_changed')
    data = blank(title, body, 'postdoc', vacancy.url)
    data['organizer'] = 'ETH Zürich'
    closes, original, zone = explicit_deadline(body)
    set_schedule(data, vacancy.published, closes, original, zone, listed)
    return original_record(vacancy.key, data)


def normalize_aalto(content, vacancy, listed):
    doc = Document(content)
    title = require_title(doc)
    if not is_postdoc(title):
        raise SourceError('position_type_changed')
    body = class_node(doc, 'aalto-vacancy-content').text()
    data = blank(title, body, 'postdoc', vacancy.url)
    data['organizer'] = 'Aalto University'
    published = re.search(r'Published:\s*(\d{1,2}\.\d{1,2}\.\d{4})', doc.root.text())
    deadline_heading = next((n for n in doc.root.all('h2') if n.text() == 'Application closes on'), None)
    date_node = next(deadline_heading.parent.all('time'), None) if deadline_heading else None
    displayed = dot_date(date_node.text()) if date_node else None
    closes, original, zone = explicit_deadline(body)
    # Drupal's time element can encode midday for a date-only display. The
    # explicit textual EET deadline, when present, gives the actual time.
    if displayed and closes and zone and closes[:10] != displayed:
        # A UTC date may differ from the announced local day. Compare the
        # original local date instead of overwriting it with the UTC day.
        offsets = {'EET': 2, 'EEST': 3, 'CET': 1, 'CEST': 2, 'UTC': 0}
        local = dt.datetime.fromisoformat(closes.replace('Z', '+00:00')).astimezone(dt.timezone(dt.timedelta(hours=offsets[zone])))
        if local.date().isoformat() != displayed:
            raise SourceError('conflicting_deadlines')
    elif displayed and closes and not zone and displayed != closes:
        raise SourceError('conflicting_deadlines')
    if not closes and displayed:
        closes, original = displayed, 'Application closes on ' + date_node.text()
    set_schedule(data, dot_date(published[1]) if published else vacancy.published, closes, original, zone, listed)
    # Workday's requisition reference distinguishes separate postings with the
    # same title. Read the public link only; never request the application URL.
    refs = {match[1] for a in doc.root.all('a') if (parts := urlparse.urlsplit(a.attrs.get('href', ''))).hostname == 'aalto.wd3.myworkdayjobs.com' and (match := re.search(r'_(R\d+(?:-\d+)?)(?:/|$)', parts.path))}
    if len(refs) != 1:
        raise SourceError('missing_vacancy_reference')
    return original_record(refs.pop(), data)


def rss_entries(content, public):
    root = ET.fromstring(content)
    channel = root.find('channel')
    if root.tag != 'rss' or channel is None:
        raise SourceError('schema_changed')
    entries = []
    for item in channel.findall('item'):
        title, link = item.findtext('title'), item.findtext('link')
        if not title or not link:
            raise SourceError('schema_changed')
        entries.append(public.vacancy(link, title, category=item.findtext('category'), reference=item.findtext('guid') if public.source == 'tum' else None))
    return entries


def list_entries(content, public):
    doc = Document(content)
    entries = []
    if public.source == 'ethz':
        for node in doc.root.all('li'):
            if 'job-ad__item__wrapper' not in node.attrs.get('class', '').split():
                continue
            link = next(node.all('a'), None)
            if link is None:
                raise SourceError('schema_changed')
            title = link.attrs.get('aria-label', '').split(' - ', 1)[0] or link.text()
            published = re.search(r'\b(\d{2}\.\d{2}\.\d{4})\s*\|', node.text())
            entries.append(public.vacancy(link.attrs.get('href', ''), title, dot_date(published[1]) if published else None))
    elif public.source == 'tum':
        for node in doc.root.all('article'):
            if 'job-row' not in node.attrs.get('class', '').split():
                continue
            heading = next(node.all('h3'), None)
            link = next(heading.all('a'), None) if heading else None
            if link is None:
                raise SourceError('schema_changed')
            category = 'Postdoc' if re.search(r'\bPostdoc\s*·', node.text()) else None
            entries.append(public.vacancy(link.attrs.get('href', ''), link.text(), category=category))
    else:
        for link in doc.root.all('a'):
            if 'aalto-listing__link' in link.attrs.get('class', '').split() and re.match(r'^/en/open-positions/[^/]+$', link.attrs.get('href', '')):
                entries.append(public.vacancy(link.attrs['href'], link.text()))
    if not entries:
        raise SourceError('schema_changed:list')
    total = re.search(r'\b(\d+)\s+Stellen\b', doc.root.text()) if public.source == 'tum' else None
    next_pages = []
    for link in doc.root.all('a'):
        href = urlparse.urljoin(public.origin + config_list_path(public.source), link.attrs.get('href', ''))
        parts = urlparse.urlsplit(href)
        if parts.path == config_list_path(public.source) and re.fullmatch(r'page=\d+', parts.query) and public.allowed(href):
            next_pages.append(int(parts.query.split('=')[1]))
    return entries, int(total[1]) if total else None, sorted(set(next_pages))


def config_list_path(source):
    return {'tum': '/stellen', 'aalto': '/en/open-positions', 'ethz': '/site/index'}[source]


class JobRun:
    def __init__(self, config, public, known, normalize):
        self.config, self.public, self.normalize = config, public, normalize
        self.known = {}
        for row in known:
            try:
                vacancy = public.vacancy(row['primary_url'], row['title'], row.get('published_at'), reference=row['external_id'] if public.source == 'tum' else None)
                self.known[vacancy.key] = vacancy
            except (SourceError, KeyError):
                continue
        self.seen, self.matches, self.attempted = set(), set(), set()
        self.records, self.errors = {}, []
        self.verified, self.capped = 0, False

    def detail(self, vacancy, listed):
        if vacancy.key in self.attempted:
            return
        if len(self.attempted) >= self.config['detail_limit']:
            self.capped = True
            return
        self.attempted.add(vacancy.key)
        try:
            content = self.public.get(vacancy.url, 'detail')
            record = self.normalize(content, vacancy, listed)
            self.verified += 1
            self.records[record['external_id']] = record
        except SourceError as exc:
            if str(exc).startswith('http_403:'):
                raise
            self.errors.append(str(exc) if ':' in str(exc) else f'{exc}:detail')
        except (ValueError, KeyError, TypeError):
            self.errors.append('schema_changed:detail')

    def scan(self, entries):
        self.seen.update(v.key for v in entries)
        self.matches.update(v.key for v in entries if v.postdoc)
        candidates = [v for v in entries if v.postdoc]
        # New vacancies first, followed by oldest last-verified known records.
        age = {key: i for i, key in enumerate(self.known)}
        for vacancy in sorted(candidates, key=lambda v: (v.key in age, age.get(v.key, 0))):
            self.detail(vacancy, True)

    def result(self, coverage, scope, total=None, complete=False):
        coverage.update(coverage_scope=scope, reported_total=total, scanned_unique=len(self.seen), matched_postdoc=len(self.matches),
                        details_verified=self.verified, capped=self.capped, complete=bool(complete and not self.errors and not self.capped))
        return list(self.records.values()), '0', self.errors, len(self.seen), self.capped


def collect_university(config, http, known, cursor, *, coverage):
    public = PublicJobs(http, config)
    source = config['id']
    normalize = {'kth': normalize_kth, 'tum': normalize_tum, 'ethz': normalize_ethz, 'aalto': normalize_aalto}[source]
    run = JobRun(config, public, known, normalize)
    scope = 'feed_window' if source == 'kth' else 'catalog'
    total, complete = None, False
    try:
        if source in ('kth', 'tum'):
            feed_url = config['url'] if source == 'kth' else config['feed_url']
            run.scan(rss_entries(public.get(feed_url, 'feed'), public))
        if source != 'kth':
            first_page = 1 if source == 'tum' else 0
            page = first_page
            pending = {page}
            visited, list_ids = set(), set()
            while pending and len(visited) < config['max_pages']:
                page = min(pending)
                pending.remove(page)
                url = config['url'] + (f'?page={page}' if page != first_page else '')
                entries, reported, pages = list_entries(public.get(url, f'list_page_{page}'), public)
                if reported is not None:
                    if total is not None and total != reported:
                        run.errors.append('list_total_changed')
                    total = reported
                visited.add(page)
                pending.update(set(pages) - visited)
                found = {v.key for v in entries}
                if not found - list_ids:
                    raise SourceError('repeated_list_page')
                list_ids.update(found)
                run.scan(entries)
            if pending or (total is not None and len(list_ids) < total):
                run.capped = True
            # The explicit count refers to the HTML listing, not only RSS.
            complete = total is not None and len(list_ids) == total and not pending
        for key, vacancy in run.known.items():
            if key not in run.attempted:
                run.detail(vacancy, False)
    except (SourceError, ET.ParseError, ValueError, KeyError, TypeError) as exc:
        error = str(exc) if isinstance(exc, SourceError) else 'schema_changed:list'
        if not run.seen and not run.records:
            raise SourceError(error) from None
        run.errors.append(error)
    return run.result(coverage, scope, total, complete)


def normalize_jobbnorge(item):
    external = str(item['id'])
    url = item['link']
    parts = urlparse.urlsplit(url)
    if not external.isdigit() or parts.scheme != 'https' or parts.netloc != 'www.jobbnorge.no' or parts.path != '/ledige-stillinger/stilling/' + external or parts.query or parts.fragment:
        raise SourceError('unexpected_vacancy_id')
    data = blank(item['title'], item.get('summary') or item['title'], 'postdoc', url)
    data['description_scope'] = 'summary'
    data['organizer'] = item.get('employer') or None
    data['programme'] = item.get('department') or None
    published = dot_date(item['publicationDate']) if item.get('publicationDate') else None
    closes = dot_date(item['deadline']) if item.get('deadline') else None
    set_schedule(data, published, closes, item.get('deadline'))
    return original_record(external, data, **{key: item.get(key) for key in ('id', 'title', 'summary', 'employer', 'department', 'publicationDate', 'deadline', 'jobType', 'link')})


def collect_jobbnorge(config, http, known, cursor, *, coverage):
    public = PublicJobs(http, config)
    records, errors, seen, matches = {}, [], set(), set()
    size = config['page_size']
    capped = False
    try:
        for page in range(1, config['max_pages'] + 1):
            body = json.loads(public.get(config['url'] + f'?results={size}&page={page}', f'list_page_{page}'))
            items = body.get('jobs')
            if not isinstance(items, list):
                raise SourceError('schema_changed:list')
            found = {str(item['id']) for item in items}
            if found and not found - seen:
                raise SourceError('repeated_list_page')
            seen.update(found)
            for item in items:
                external = str(item['id'])
                if not (is_postdoc(item.get('title', '')) or is_postdoc((item.get('jobType') or {}).get('name', ''))):
                    continue
                matches.add(external)
                try:
                    records[external] = normalize_jobbnorge(item)
                except (SourceError, ValueError, KeyError, TypeError) as exc:
                    errors.append(str(exc) if isinstance(exc, SourceError) else 'schema_changed:record')
            if len(items) > size:
                raise SourceError('unexpected_page_size')
            if len(items) < size:
                break
        else:
            capped = True
    except (SourceError, ValueError, KeyError, TypeError) as exc:
        error = str(exc) if isinstance(exc, SourceError) else 'schema_changed:list'
        if not seen and not records:
            raise SourceError(error) from None
        errors.append(error)
    # No verified total endpoint, and the public API supplies only summaries.
    coverage.update(coverage_scope='catalog', reported_total=None, scanned_unique=len(seen), matched_postdoc=len(matches),
                    details_verified=0, capped=capped, complete=False)
    return list(records.values()), '0', errors, len(seen), capped
