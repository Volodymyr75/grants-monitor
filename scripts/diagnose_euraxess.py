"""Read-only EURAXESS pagination or Mathematics filter probe.

Pagination checks robots, the first listing, and its advertised next page.
Mathematics checks robots and the exact public filter URL once. No credentials,
production writes, browser impersonation, or retry after refusal.
"""
import argparse
import datetime as dt
import http.cookiejar
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from collector.adapters import Document, UA, robots_allowed

ORIGIN = 'https://euraxess.ec.europa.eu'
LIST_URL = ORIGIN + '/jobs/search'
ROBOTS_URL = ORIGIN + '/robots.txt'
MATHEMATICS_URL = LIST_URL + '?f%5B0%5D=job_research_field%3A298'
PUBLIC_URLS = (ROBOTS_URL, LIST_URL, LIST_URL + '?page=1', MATHEMATICS_URL)
SAFE_HEADERS = ('Content-Type', 'Server', 'Via', 'Retry-After', 'X-Cache', 'CF-Mitigated')
ERROR_MARKERS = (
    'access denied', 'forbidden', 'request blocked', 'request unsuccessful',
    'you don\'t have permission', 'you do not have permission',
    'automated access', 'automated requests', 'bot protection',
    'captcha', 'please enable javascript', 'cloudflare', 'akamai',
    'rate limit', 'too many requests', 'security policy', 'web application firewall',
)


def next_page_url(content, current=LIST_URL):
    for link in Document(content).root.all('a'):
        attrs = link.attrs
        if ('next' in (attrs.get('rel') or '').lower().split()
                or (attrs.get('aria-label') or '').lower() == 'go to next page'
                or link.text().strip().lower() == 'next'):
            href = attrs.get('href') or ''
            target = urllib.parse.urljoin(current, href)
            if target == LIST_URL + '?page=1':
                return target
    return None


def safe_header(value):
    # Headers are explicitly allowlisted; remove network and credential-like
    # values even from these public metadata fields.
    value = re.sub(r'https?://\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]+', '[redacted]', value, flags=re.I)
    value = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[\da-fA-F:]{8,}\b|[A-Za-z0-9_=-]{32,}', '[redacted]', value)
    return ' '.join(value.split())[:160]


def sanitized_error_fragment(content):
    # Return only recognizable public error phrases from visible text. The
    # remainder (including cookies, scripts, IDs, IPs, URLs, and arbitrary data)
    # is intentionally discarded rather than logged verbatim.
    visible = Document(content).root.text().lower()
    return [marker for marker in ERROR_MARKERS if marker in visible]


class PublicRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A filter redirect is itself a diagnostic result; do not make a
        # second request or mistake an unfiltered redirect for success.
        if req.full_url == MATHEMATICS_URL or newurl == MATHEMATICS_URL or newurl not in PUBLIC_URLS:
            raise urllib.error.HTTPError(req.full_url, code, 'unexpected_redirect', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class DiagnosticSession:
    def __init__(self, delay=1.5):
        self.jar = http.cookiejar.CookieJar()
        context = ssl.create_default_context()
        if sys.platform == 'darwin' and Path('/etc/ssl/cert.pem').exists():
            context.load_verify_locations('/etc/ssl/cert.pem')
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(self.jar),
            PublicRedirect(),
        )
        self.last = 0
        self.delay = delay
        self.events = []

    def get(self, url):
        if url not in PUBLIC_URLS:
            raise ValueError('unexpected_url')
        time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        request = urllib.request.Request(url, headers={'User-Agent': UA})
        try:
            response = self.opener.open(request, timeout=25)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read(8_000_001)
            if len(body) > 8_000_000:
                raise ValueError('response_too_large')
            content = body.decode('utf-8', errors='replace')
            code = response.getcode()
            event = {
                'url': url, 'status': code,
                'headers': {name.lower(): safe_header(response.headers[name]) for name in SAFE_HEADERS if response.headers.get(name)},
                'set_cookie_count': len(response.headers.get_all('Set-Cookie', [])),
                'cookie_jar_count': len(self.jar),
                'cookies_sent_count': len([item for item in (request.get_header('Cookie') or '').split(';') if item.strip()]),
            }
            if code != 200:
                event['sanitized_error_fragment'] = sanitized_error_fragment(content)
            self.events.append(event)
            print(json.dumps(event, ensure_ascii=False), flush=True)
            return code, content


def diagnose(session):
    code, robots = session.get(ROBOTS_URL)
    if code != 200:
        return f'http_{code}:robots'
    if '<html' in robots.lower() or not robots_allowed(robots, LIST_URL):
        return 'robots_disallowed_or_invalid'
    code, content = session.get(LIST_URL)
    if code != 200:
        return f'http_{code}:first_page'
    next_url = next_page_url(content)
    if not next_url:
        return 'next_link_missing'
    if not robots_allowed(robots, next_url):
        return 'robots_disallowed:next_page'
    code, _ = session.get(next_url)
    return 'success' if code == 200 else f'http_{code}:next_page'


def diagnose_mathematics(session):
    code, robots = session.get(ROBOTS_URL)
    if code != 200:
        return {'result': f'http_{code}:robots'}
    # Report both interpretations: the production collector's conservative
    # parameter rule and the specific robots path match. Only this fixed,
    # user-requested diagnostic uses the latter; a specific denial stops it.
    if '<html' in robots.lower():
        return {'result': 'invalid_robots'}
    report = {
        'collector_allows_filter': robots_allowed(robots, MATHEMATICS_URL),
        'robots_path_match_allows_filter': robots_allowed(robots, MATHEMATICS_URL, documented_query=True),
    }
    if not report['robots_path_match_allows_filter']:
        return {**report, 'result': 'robots_disallowed:mathematics'}
    code, content = session.get(MATHEMATICS_URL)
    if code != 200:
        return {**report, 'result': f'http_{code}:mathematics'}
    doc = Document(content)
    selected = any(
        option.attrs.get('value') == '298' and 'selected' in option.attrs
        for select in doc.root.all('select') if select.attrs.get('name') == 'job_research_field[]'
        for option in select.all('option')
    )
    count_node = next((node for node in doc.root.all() if node.attrs.get('id') == 'search_results_count'), None)
    count = re.search(r'Search results\s*\(([\d,\s]+)\)', count_node.text()) if count_node else None
    total = int(re.sub(r'[^\d]', '', count[1])) if count else None
    cards = sum(node.attrs.get('id') == 'job-teaser-content' for node in doc.root.all())
    return {**report, 'result': 'success' if selected and total is not None and (total == 0 or cards > 0) else 'filter_not_verified',
            'mathematics_selected': selected, 'reported_total': total, 'listing_cards': cards}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='reports/euraxess-diagnostic.json')
    parser.add_argument('--delay', type=float, default=1.5, help='Minimum seconds between requests (1.5–30)')
    parser.add_argument('--mode', choices=('pagination', 'mathematics'), default='pagination')
    args = parser.parse_args()
    if not 1.5 <= args.delay <= 30:
        parser.error('--delay must be between 1.5 and 30 seconds')
    session = DiagnosticSession(args.delay)
    try:
        details = diagnose_mathematics(session) if args.mode == 'mathematics' else {'result': diagnose(session)}
    except (urllib.error.URLError, OSError, ValueError):
        details = {'result': 'network_or_response_error'}
    report = {'checked_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'delay_seconds': args.delay, 'mode': args.mode, **details, 'requests': session.events}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'diagnostic_result': details['result'], 'mode': args.mode, 'delay_seconds': args.delay, 'request_count': len(session.events), **details}, ensure_ascii=False))


if __name__ == '__main__':
    main()
