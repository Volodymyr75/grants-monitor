"""Bounded collectors for the four additional public funding sources."""
import datetime as dt
import hashlib
import io
import json
import re
import urllib.parse
from zoneinfo import ZoneInfo

from .adapters import Document, Node, SourceError, blank, robots_allowed

MONTHS = ('січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня').split()
EN_MONTHS = ('January February March April May June July August September October November December').split()
UK_DATE = r'(?:\d{1,2}\.\d{1,2}\.20\d{2}|\d{1,2}\s+(?:' + '|'.join(MONTHS) + r')\s+20\d{2}(?:\s+року)?)'
EN_DATE = r'(?:' + '|'.join(EN_MONTHS) + r')\s+\d{1,2},?\s+20\d{2}'


def clean(value):
    return ' '.join(value.split())


def heading(doc, title):
    node = next((n for n in doc.root.all() if n.tag in ('h1', 'h2', 'h3', 'h4') and n.text() == title), None)
    if node is None:
        raise SourceError('schema_changed')
    return node


def section(doc, title):
    node = heading(doc, title)
    siblings = node.parent.children
    selected = []
    for child in siblings[siblings.index(node) + 1:]:
        if isinstance(child, Node):
            if re.fullmatch(r'h[1-6]', child.tag) and child.tag <= node.tag:
                break
            selected.append(child.text())
    return clean(' '.join(selected))


def original_record(external, data, **evidence):
    raw = json.dumps(evidence or data, ensure_ascii=False)
    if len(raw) > 70000:
        raw = json.dumps(data, ensure_ascii=False)
    if len(raw) > 70000:
        raise SourceError('record_too_large')
    return dict(external_id=external, data=data, raw=raw)


def deadline(value, original, zone=None, stage='1'):
    return dict(stage=stage, value=value, timezone=zone, precision='datetime' if 'T' in value else 'date', original=original)


def scheduled_status(opens, closes, now):
    today = now.date().isoformat()
    if closes and closes < (now.isoformat(timespec='seconds').replace('+00:00', 'Z') if 'T' in closes else today):
        return 'closed'
    if opens and opens > (now.isoformat(timespec='seconds').replace('+00:00', 'Z') if 'T' in opens else today):
        return 'forthcoming'
    return 'open' if opens and closes else 'unknown'


def uk_date(value):
    if '.' in value:
        return dt.datetime.strptime(value, '%d.%m.%Y').date()
    day, month, year, *_ = value.split()
    return dt.date(int(year), MONTHS.index(month.lower()) + 1, int(day))


def english_date(value):
    month, day, year = value.replace(',', '').split()
    return dt.date(int(year), EN_MONTHS.index(month) + 1, int(day))


def uk_schedule(text, label):
    # Match the explicitly labelled application date, not grant implementation dates.
    match = re.search(r'(?:' + label + r')[^:]{0,280}:\s*(' + UK_DATE + r')(?:\s*,\s*(\d{1,2}:\d{2})\s+за київським часом)?', text, re.I)
    if not match:
        return None, None, None
    date = uk_date(match[1])
    if match[2]:
        local = dt.datetime.combine(date, dt.time.fromisoformat(match[2]), ZoneInfo('Europe/Kyiv'))
        return local.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'), match.group(), 'Europe/Kyiv'
    return date.isoformat(), match.group(), None


class PublicPage:
    """Check the site's robots rules for each URL; keep requests on the public host."""
    def __init__(self, http, url):
        self.http = http
        parts = urllib.parse.urlsplit(url)
        self.origin = f'{parts.scheme}://{parts.netloc}'
        self.robots = http.request(self.origin + '/robots.txt', redirect_allowed=lambda target: target == self.origin + '/robots.txt')
        if '<html' in self.robots.lower():
            raise SourceError('invalid_robots')

    def same_origin(self, url):
        parts = urllib.parse.urlsplit(url)
        return f'{parts.scheme}://{parts.netloc}' == self.origin and not parts.query and not parts.fragment

    def get(self, url, *, binary=False):
        if not self.same_origin(url):
            raise SourceError('unexpected_url')
        if not robots_allowed(self.robots, url):
            raise SourceError('robots_disallowed')
        url = urllib.parse.quote(url, safe=':/%')
        return self.http.request(url, binary=binary, redirect_allowed=lambda target: self.same_origin(target) and robots_allowed(self.robots, target))


def nrfu_links(content, base):
    doc = Document(content)
    region = heading(doc, 'Оголошені конкурси').parent.parent
    links = {}
    for link in region.all('a'):
        title = link.text()
        url = urllib.parse.urljoin(base, link.attrs.get('href', ''))
        parts = urllib.parse.urlsplit(url)
        if parts.hostname != urllib.parse.urlsplit(base).hostname or parts.scheme != 'https':
            continue
        number = re.match(r'^(20\d{2}\.\d+)\b', title)
        if number:
            key = number[1]
        elif re.search(r'\bконкурс\b', title, re.I) and parts.path.startswith('/news/'):
            key = 'news-' + parts.path.rstrip('/').split('/')[-1]
        else:
            continue
        links[key] = (title, url)
    if not links:
        raise SourceError('schema_changed')
    return links


def pdf_text(content):
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 80:
            raise SourceError('pdf_too_many_pages')
        text = clean(' '.join(page.extract_text() or '' for page in reader.pages))
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError('pdf_parse_error') from exc
    if len(text) < 100:
        raise SourceError('pdf_text_missing')
    return text


def nrfu_normalize(external, title, url, text, now, digest=None):
    opens, open_evidence, _ = uk_schedule(text, r'Дата та час початку подання')
    closes, close_evidence, zone = uk_schedule(text, r'Дата та час завершення подання|Кінцевий термін подання заявок')
    # LUKE publishes two explicit CET/EET times; use the stated offset rather than
    # guessing whether the publication intended daylight saving time.
    paired = re.search(r'Кінцевий термін подання заявок:\s*(' + UK_DATE + r'),\s*(\d{2}:\d{2})\s+CET\s*/\s*' + UK_DATE + r',\s*\d{2}:\d{2}\s+EET', text, re.I)
    if paired:
        value = dt.datetime.combine(uk_date(paired[1]), dt.time.fromisoformat(paired[2]), dt.timezone(dt.timedelta(hours=1)))
        closes, close_evidence, zone = value.astimezone(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'), paired.group(), 'CET'
    # Keep an original excerpt plus application date evidence; the linked PDF
    # remains authoritative for complete conditions, including appendices.
    description = text[:43000]
    for evidence in (open_evidence, close_evidence):
        if evidence and evidence not in description:
            description += '\n\n' + evidence
    data = blank(title, description, 'grant', url)
    data['organizer'] = 'Національний фонд досліджень України'
    data['programme'] = 'НФДУ'
    if digest:
        data['document_sha256'] = digest
    data['opens_at'] = opens
    data['source_status'] = scheduled_status(opens, closes, now)
    if closes:
        data['deadlines'] = [deadline(closes, close_evidence, zone)]
    # Retain exact source snippets rather than guessing award amounts or eligibility.
    eligibility = re.search(r'(?:ВИМОГИ ДО УЧАСНИКІВ|Вимоги до Учасника|Учасниками Конкурсу|Учасником Конкурсу)[\s\S]{100,4000}', text, re.I)
    data['eligibility']['text'] = eligibility.group() if eligibility else None
    funding = re.search(r'(?:максимальн\w*\s+(?:обсяг|розмір)\s+фінансування|загальн\w*\s+обсяг\s+фінансування)[^.]{10,250}', text, re.I)
    data['funding']['original'] = funding.group() if funding else None
    if not opens and not closes and re.search(r'Оголошення конкурсу заплановане', text, re.I):
        data['source_status'] = 'announced'
    return original_record(external, data, source_url=url, title=title, original_excerpt=description, document_sha256=digest)


def collect_nrfu(config, http, known, cursor):
    now = dt.datetime.now(dt.timezone.utc)
    public = PublicPage(http, config['url'])
    links = nrfu_links(public.get(config['url']), config['url'])
    for watch in config.get('watch', []):
        links.setdefault(watch['id'], (watch['title'], watch['url']))
    for record in known:
        if record.get('title'):
            links.setdefault(record['external_id'], (record['title'], record['primary_url']))
    entries = list(links.items())
    limit = config['detail_limit']
    start = min(int(cursor or 0), len(entries) - 1)
    selected = entries[start:start + limit]
    next_cursor = start + len(selected) if start + len(selected) < len(entries) else 0
    records, errors, cache = [], [], {}
    known_ids = {record['external_id'] for record in known}
    for external, (title, url) in selected:
        try:
            if url not in cache:
                if urllib.parse.urlsplit(url).path.lower().endswith('.pdf'):
                    body = public.get(url, binary=True)
                    cache[url] = pdf_text(body), hashlib.sha256(body).hexdigest()
                else:
                    doc = Document(public.get(url))
                    article = next((n for n in doc.root.all('div') if 'entry-content' in n.attrs.get('class', '').split()), None)
                    if article is None:
                        raise SourceError('schema_changed')
                    cache[url] = article.text(), None
            text, digest = cache[url]
            record = nrfu_normalize(external, title, url, text, now, digest)
            if record['data']['source_status'] != 'closed' or external in known_ids:
                records.append(record)
        except (SourceError, ValueError, ImportError) as exc:
            errors.append(str(exc) if isinstance(exc, SourceError) else 'document_parse_error')
    return records, str(next_cursor), errors, len(selected), bool(next_cursor)


def normalize_humboldt(content, url, now, known=()):
    doc = Document(content)
    title = heading(doc, 'Humboldt Research Fellowship').text()
    description = section(doc, 'Humboldt Research Fellowship for postdocs and experienced researchers')
    offer = section(doc, 'What we offer')
    eligibility = section(doc, 'You must meet the following criteria')
    schedule = section(doc, 'Deadlines')
    # The current programme notice explicitly publishes the next opening date.
    notice = ' '.join(n.text() for n in doc.root.all('h4') if 'call' in n.text().lower() and 'applications' in n.text().lower())
    evidence = clean(notice + ' ' + description)
    match = re.search(r'(?:next call will open on|call (?:opened|opens) on)\s+(' + EN_DATE + r')', evidence, re.I)
    opening = english_date(match[1]).isoformat() if match else None
    if not opening:
        previous = next((r for r in known if r.get('opens_at')), None)
        opening = previous['opens_at'] if previous else None
    if not opening:
        raise SourceError('schedule_unrecognized')
    external = 'research-fellowship-' + opening[:7]
    data = blank(title, clean(description + ' ' + offer + ' ' + schedule), 'grant', url)
    data['organizer'] = 'Alexander von Humboldt Foundation'
    data['programme'] = title
    data['opens_at'] = opening
    data['source_status'] = 'forthcoming' if opening > now.date().isoformat() else 'unknown'
    if re.search(r'applications (?:are|is) (?:currently )?open|call is (?:currently )?open', evidence, re.I) and opening <= now.date().isoformat():
        data['source_status'] = 'open'
    data['eligibility']['text'] = eligibility or None
    data['funding']['original'] = offer or None
    # The last round closes when the quota is reached; no fake fixed deadline.
    records = [original_record(external, data)]
    closed = re.search(r'maximum number of applications for the (?:last )?call in\s+(' + '|'.join(EN_MONTHS) + r')\s+(20\d{2})', evidence, re.I)
    if not closed:
        closed = re.search(r'maximum number of applications for the\s+(' + '|'.join(EN_MONTHS) + r')\s+(20\d{2}) call', evidence, re.I)
    if closed:
        old_id = f'research-fellowship-{closed[2]}-{EN_MONTHS.index(closed[1].capitalize()) + 1:02d}'
        previous = next((r for r in known if r['external_id'] == old_id), None)
        if previous and old_id != external:
            old = dict(data, opens_at=previous.get('opens_at'), source_status='closed')
            records.append(original_record(old_id, old))
    return records


def normalize_ems(content, url, now):
    doc = Document(content)
    description = section(doc, 'Individual travel grants')
    process = section(doc, 'Application Process')
    if not description or 'two application rounds' not in process:
        raise SourceError('schema_changed')
    dates = re.findall(r'(First|Second) Round\s*:\s*Call opens on\s+([A-Za-z]+)\s+(\d{1,2})\s*\.\s*Application deadline:\s*([A-Za-z]+)\s+(\d{1,2})', process)
    if len(dates) != 2:
        raise SourceError('schedule_unrecognized')
    today = now.date()
    result = []
    for number, open_month, open_day, close_month, close_day in dates:
        opening_month, closing_month = EN_MONTHS.index(open_month) + 1, EN_MONTHS.index(close_month) + 1
        year = today.year
        closes = dt.date(year, closing_month, int(close_day))
        if closes < today:
            year += 1
            closes = closes.replace(year=year)
        opens = dt.date(year - int(opening_month > closing_month), opening_month, int(open_day))
        title = 'EMS European Solidarity – Individual travel grants'
        data = blank(title, description + '\n\n' + process, 'conference', url)
        data['organizer'] = 'European Mathematical Society'
        data['programme'] = 'European Solidarity'
        data['opens_at'] = opens.isoformat()
        data['source_status'] = scheduled_status(data['opens_at'], closes.isoformat(), now)
        data['deadlines'] = [deadline(closes.isoformat(), f'{number} Round: Application deadline: {close_month} {close_day} (annual schedule)')]
        data['eligibility']['text'] = description
        amount = re.search(r'The limit is normally\s+([\d,]+) euros\s*\(for trips outside of Europe\)\s+or\s+([\d,]+) euros\s*\(for trips within Europe\)', description, re.I)
        if amount:
            data['funding'].update(amount_max=max(int(amount[1].replace(',', '')), int(amount[2].replace(',', ''))), currency='EUR', original=amount.group())
        result.append(original_record(f'individual-travel-{year}-{number.lower()}', data))
    return result


def normalize_sfu(content, url, now):
    doc = Document(content)
    title = heading(doc, '#ScienceForUkraine Micro Travel Grant Programme').text()
    key = next((n.text() for n in doc.root.all('h2') if re.match(r'MTG 20\d{2} [–-] Key Information', n.text())), None)
    if not key:
        raise SourceError('schema_changed')
    year = re.search(r'20\d{2}', key)[0]
    goals = section(doc, '1. Goals and Scope')
    info = section(doc, key)
    eligibility = section(doc, '2.1 Who can apply (mandatory criteria)')
    # The publisher permits search indexing and reference. Retain short
    # original excerpts and the link, without copying the complete rules or awardee list.
    description = goals.split('. MTG reimburses')[0].strip() + '.'
    if not goals or not eligibility or len(description) > 500:
        raise SourceError('schema_changed')
    data = blank(title + ' ' + year, description, 'conference', url)
    data['organizer'] = 'ScienceForUkraine'
    data['programme'] = 'Micro Travel Grant Programme'
    opening = re.search(r'reopened since\s+(' + EN_DATE + r')', info, re.I)
    data['opens_at'] = english_date(opening[1]).isoformat() if opening else None
    # Published reopening is not evidence that applications are still accepted.
    data['source_status'] = 'unknown'
    if re.search(r'(?:applications|call) (?:are|is) closed', info, re.I):
        data['source_status'] = 'closed'
    amount = re.search(r'MTG reimburses eligible costs up to EUR\s+([\d,]+)', goals, re.I)
    if amount:
        data['funding'].update(amount_max=int(amount[1].replace(',', '')), currency='EUR', original=amount.group())
    data['eligibility']['text'] = eligibility[:500].rsplit(';', 1)[0].strip() or None
    return [original_record('mtg-' + year, data)]


def collect_programme(config, http, known, cursor, normalize):
    public = PublicPage(http, config['url'])
    now = dt.datetime.now(dt.timezone.utc)
    content = public.get(config['url'])
    if normalize is normalize_humboldt:
        records = normalize(content, config['url'], now, known)
    else:
        records = normalize(content, config['url'], now)
    known_ids = {record['external_id'] for record in known}
    return [r for r in records if r['data']['source_status'] != 'closed' or r['external_id'] in known_ids], '0', [], 1, False


def collect_humboldt(config, http, known, cursor):
    return collect_programme(config, http, known, cursor, normalize_humboldt)


def collect_ems(config, http, known, cursor):
    return collect_programme(config, http, known, cursor, normalize_ems)


def collect_sfu(config, http, known, cursor):
    return collect_programme(config, http, known, cursor, normalize_sfu)
