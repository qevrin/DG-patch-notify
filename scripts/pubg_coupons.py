"""Collect conservative candidates from known official PUBG KR article URLs.
No Discord, database writes, login, code redemption, or automatic approval.
"""
import argparse
import json
import re
import sys
from datetime import datetime
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
HOSTS = {"pubg.com", "www.pubg.com"}
PATH = re.compile(r"/ko/(?:news|events/notice)/[1-9][0-9]{0,9}/?")
LABEL = r"(?:G-COIN\s*)?(?:(?:공개|공용|이벤트)\s*)?(?:리딤|교환|쿠폰|보상)\s*코드"
TOKEN = r"(?=[A-Z0-9-]*[A-Z])[A-Z0-9]+(?:-[A-Z0-9]+)*"
INLINE = re.compile(rf"{LABEL}\s*[:：]\s*({TOKEN})$")
NEXT = re.compile(rf"{LABEL}\s*[:：]?$")
CODE = re.compile(TOKEN)
SHARED = re.compile(r"누구나\s*(?:사용|입력|등록)|한\s*계정당\s*한\s*번|계정\s*당\s*1\s*회|공용\s*(?:리딤|쿠폰)\s*코드")
RESTRICTED = re.compile(r"개인별|개별\s*지급|추천\s*코드|당첨자|이메일|메일로|현장(?:에서|\s*배포)|선착순|보상\s*인벤토리|퀘스트를?\s*완료|양도\s*금지")
END = re.compile(r"(\d{2}|\d{4})[./-](\d{1,2})[./-](\d{1,2})\.?\s*,?\s*(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?\s*\(?(KST|UTC)\)?\s*까지", re.I)
TARGETS = re.compile(r"Steam|스팀|Kakao|카카오|Epic Games Store|Epic|PlayStation|Xbox|콘솔|PC", re.I)

def canonical(url):
    try:
        p = urlsplit(url)
        safe = p.scheme == "https" and p.netloc in HOSTS and PATH.fullmatch(p.path) and not p.query and not p.fragment
    except ValueError:
        safe = False
    if not safe:
        raise ValueError("official PUBG Korea article URL required")
    return "https://" + p.netloc + p.path.rstrip("/")

class Blocks(HTMLParser):
    breaks = {"p", "li", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "div", "section", "article"}
    hidden = {"script", "style", "noscript", "svg", "template", "nav", "footer"}
    def __init__(self):
        super().__init__()
        self.visible = []
        self.buffer = []
        self.skip = None
    def flush(self):
        line = " ".join("".join(self.buffer).split())
        if line:
            self.visible.append(line)
        self.buffer.clear()
    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in self.hidden:
            self.flush()
            self.skip = tag
        elif tag in self.breaks:
            self.flush()
    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        if tag in self.breaks:
            self.flush()
    def handle_data(self, data):
        if not self.skip:
            self.buffer.append(data)

def expiry(text):
    hit = END.search(text)
    if not hit:
        return None
    y, m, d, h, minute, half, zone = hit.groups()
    year = int(y) + (2000 if len(y) == 2 else 0)
    hour = int(h)
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + 12 * (half.upper() == "PM")
    try:
        return datetime(year, int(m), int(d), hour, int(minute or 0), tzinfo=ZoneInfo(zone.upper()) if zone.upper() != "KST" else KST)
    except ValueError:
        return None

def collect(url, html, now):
    url = canonical(url)
    if now.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    parser = Blocks()
    parser.feed(html)
    parser.close()
    parser.flush()
    lines = parser.visible
    records = {}
    for i, line in enumerate(lines):
        hit = INLINE.fullmatch(line)
        separated = NEXT.fullmatch(line) and i + 1 < len(lines)
        if not hit and not separated:
            continue
        code = hit[1] if hit else lines[i+1]
        if not (5 <= len(code) <= 32 and CODE.fullmatch(code)):
            continue
        start = i + (0 if hit else 1)
        context = " ".join(lines[max(0, i-2):start+6])
        end = expiry(context)
        if not SHARED.search(context) or RESTRICTED.search(context) or not end or now >= end:
            continue
        platforms = sorted({m.group() for m in TARGETS.finditer(context)})
        if not platforms:
            continue
        records[code] = {"code": code, "source_url": url, "expires_at": end.isoformat(), "platform_labels": platforms, "status": "review_required"}
    return list(records.values())

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        return None

def fetch(url):
    url = canonical(url)
    with build_opener(NoRedirect).open(Request(url, headers={"User-Agent":"DG-Patch-Notify/1.0"}), timeout=12) as response:
        if response.headers.get_content_type() != "text/html":
            raise ValueError("expected official HTML")
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("article too large")
        return raw.decode("utf-8")

CQ_HOST = "https://couponquest.net"
CQ_LIST = CQ_HOST + "/games/krmobile"
CQ_DETAIL = re.compile(r"/coupons/krmobile-([a-z0-9-]{5,32})-[0-9]{1,12}")
USER_AGENT = "DG-Patch-Notify"

class CouponLinks(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

def couponquest_get(url, content_type):
    with build_opener(NoRedirect).open(
        Request(url, headers={"User-Agent": USER_AGENT}), timeout=10
    ) as response:
        if response.headers.get_content_type() != content_type:
            raise ValueError("unexpected CouponQuest content type")
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("CouponQuest response too large")
        return raw.decode("utf-8-sig")

def couponquest_sources(get=couponquest_get):
    # CouponQuest discovers candidates; it does not establish PC platform eligibility.
    robots_url = CQ_HOST + "/robots.txt"
    policy = RobotFileParser(robots_url)
    try:
        policy.parse(get(robots_url, "text/plain").splitlines())
    except HTTPError as error:
        if error.code not in (404, 410):
            raise
        policy.parse([])
    if not policy.can_fetch(USER_AGENT, CQ_LIST):
        raise ValueError("CouponQuest robots disallows collection")
    paths = {}
    for href in CouponLinks(get(CQ_LIST, "text/html")).links:
        path = href.removeprefix(CQ_HOST)
        match = CQ_DETAIL.fullmatch(path)
        if match:
            paths[path] = match[1].upper()
    if not paths:
        raise ValueError("CouponQuest page format not recognized")
    trusted = {}
    failed = False
    for path, code in list(paths.items())[:8]:
        url = CQ_HOST + path
        if not policy.can_fetch(USER_AGENT, url):
            continue
        try:
            links = CouponLinks(get(url, "text/html")).links
        except HTTPError as error:
            # Preserve transient status for the upload retry controller.
            if error.code == 503:
                print("CouponQuest discovery unavailable: HTTP 503", file=sys.stderr)
            failed = True
            continue
        except (OSError, ValueError):
            failed = True
            continue
        for href in links:
            try:
                article = canonical(href)
            except ValueError:
                continue
            trusted.setdefault(article, set()).add(code)
    return trusted, len(paths), failed

def steam_only(record):
    # Legacy function name, now PC Steam and Kakao only.
    labels = {label.casefold() for label in record["platform_labels"]}
    platforms = [name for name, choices in (("Steam",{"steam","스팀"}),("카카오",{"kakao","카카오"})) if labels & choices]
    return {**record, "platform_labels": platforms} if platforms else None

def discover():
    # Reuse the repository's normal Playwright installation if requested.
    from check_patches import browser_links

    lists = (
        ("https://pubg.com/ko/news?category=notice", r"^/ko/news/[1-9][0-9]*/?$"),
        ("https://pubg.com/ko/events/notice", r"^/ko/events/notice/[1-9][0-9]*/?$"),
    )
    urls = []
    failures = []
    for (index, pattern), label in zip(lists, ("news", "events")):
        try:
            links = browser_links(index, pattern)
        except Exception as error:
            if label == "news":
                failures.append(type(error).__name__)
            detail = re.search(r"HTTP ([1-5][0-9]{2})", str(error))
            status = f" HTTP {detail[1]}" if detail else ""
            print(f"PUBG source: {label} index {type(error).__name__}{status}", file=sys.stderr)
            continue
        found = []
        for link in links:
            p = urlsplit(link)
            if p.scheme == "https" and p.netloc in HOSTS and re.fullmatch(pattern, p.path):
                candidate = canonical("https://pubg.com" + p.path)
                if candidate not in found:
                    found.append(candidate)
        if not found:
            if label == "news":
                failures.append("NoOfficialArticleLinks")
            else:
                print("PUBG source: events index has no usable article links; continuing with official news", file=sys.stderr)
        print(f"PUBG source: {label} index links={len(found)}", file=sys.stderr)
        urls.extend(found[:10])
    return urls, failures

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--discover", action="store_true", help="scan official PUBG notices and events using Playwright")
    p.add_argument("url", nargs="*", help="official Korean PUBG news or event article URL")
    args = p.parse_args(argv)
    if len(args.url) > 20 or not (args.url or args.discover):
        p.error("pass 1–20 official article URLs or --discover")
    now = datetime.now(KST)
    results = {}
    try:
        urls = list(map(canonical, args.url))
    except ValueError:
        p.error("official PUBG Korea article URL required")
    failures = []
    if args.discover:
        try:
            discovered, failures = discover()
            urls.extend(discovered)
        except Exception as error:
            failures.append(type(error).__name__)
    direct_urls = set(urls)
    couponquest = {}
    # Separate source failures: CouponQuest must not block healthy official notices.
    if args.discover:
        try:
            couponquest, count, partial = couponquest_sources()
            print(f"CouponQuest discovery: candidates={count} official_links={len(couponquest)} partial={partial}", file=sys.stderr)
            urls.extend(couponquest)
        except (OSError, ValueError) as error:
            status = error.code if isinstance(error, HTTPError) else type(error).__name__
            print(f"CouponQuest discovery unavailable: {status}", file=sys.stderr)
    for url in dict.fromkeys(urls):
        try:
            for coupon in collect(url, fetch(url), now):
                candidate = steam_only(coupon)
                if candidate and (url in direct_urls or candidate["code"] in couponquest[url]):
                    results.setdefault(candidate["code"], candidate)
        except (OSError, URLError, ValueError) as error:
            if url in direct_urls:
                failures.append(type(error).__name__)
                status = f" HTTP {error.code}" if isinstance(error, HTTPError) else ""
                print(f"PUBG source: article {urlsplit(url).path} {type(error).__name__}{status}", file=sys.stderr)
            else:
                status = f" HTTP {error.code}" if isinstance(error, HTTPError) else ""
                print(f"CouponQuest discovery unavailable: linked article {type(error).__name__}{status}", file=sys.stderr)
    print(json.dumps(list(results.values()), ensure_ascii=False, indent=2))
    if failures:
        print(f"Coupon collection incomplete: {len(failures)} source error(s)", file=sys.stderr)
    return bool(failures)

if __name__ == "__main__":
    raise SystemExit(main())
