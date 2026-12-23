import unittest
from contextlib import redirect_stderr
from io import StringIO
from datetime import datetime, timezone
from urllib.error import HTTPError

from pubg_coupons import CQ_HOST, CQ_LIST, collect, couponquest_sources, steam_only
from upload_pubg_coupons import prepare

ARTICLE = "https://pubg.com/ko/news/123"
DETAIL = "/coupons/krmobile-steam2026-123"
NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)

class SteamSources(unittest.TestCase):
    def test_couponquest_links_only_to_allowed_official_articles(self):
        pages = {
            CQ_HOST + "/robots.txt": "User-agent: *\nAllow: /",
            CQ_LIST: f'<a href="{DETAIL}">candidate</a><a href="https://bad.example{DETAIL}">bad</a>',
            CQ_HOST + DETAIL: f'<a href="{ARTICLE}">official</a><a href="https://pubg.com.evil/ko/news/5">bad</a>',
        }
        result, count, partial = couponquest_sources(lambda url, _: pages[url])
        self.assertEqual(result, {ARTICLE: {"STEAM2026"}})
        self.assertEqual(count, 1)
        self.assertFalse(partial)

    def test_robots_disallow_does_not_fetch_listing(self):
        seen = []
        def get(url, _):
            seen.append(url)
            return "User-agent: *\nDisallow: /games/"
        with self.assertRaises(ValueError):
            couponquest_sources(get)
        self.assertEqual(seen, [CQ_HOST + "/robots.txt"])

    def test_community_only_code_not_promoted(self):
        pages = {
            CQ_HOST + "/robots.txt": "",
            CQ_LIST: f'<a href="{DETAIL}">candidate</a>',
            CQ_HOST + DETAIL: '<a href="https://blog.naver.com/example/5">source</a>',
        }
        self.assertEqual(couponquest_sources(lambda url, _: pages[url]), ({}, 1, False))

    def test_only_explicit_steam_is_retained(self):
        html = "<p>공용 쿠폰 코드: EXAMPLE2026</p><p>누구나 사용</p><p>{platform}</p><p>2026-12-31 21:00 KST까지</p>"
        for platform, expected in [("스팀 및 카카오", True), ("Steam", True), ("PC", False), ("카카오", True), ("콘솔", False), ("모바일", False)]:
            with self.subTest(platform=platform):
                records = collect(ARTICLE, html.format(platform=platform), NOW)
                candidate = steam_only(records[0]) if records else None
                self.assertEqual(bool(candidate), expected)
                if candidate:
                    self.assertEqual(prepare([candidate], NOW)[0]["platform_labels"], candidate["platform_labels"])

    def test_expired_coupon_not_collected(self):
        html = "<p>공용 쿠폰 코드: EXAMPLE2026</p><p>누구나 사용</p><p>Steam</p><p>2026-12-12 21:00 KST까지</p>"
        self.assertEqual(collect(ARTICLE, html, NOW), [])

    def test_503_from_secondary_source_does_not_invent_result(self):
        def get(url, _):
            if url.endswith("robots.txt"):
                return ""
            raise HTTPError(url, 503, "unavailable", {}, None)
        with self.assertRaises(HTTPError):
            couponquest_sources(get)

    def test_couponquest_detail_503_is_reported(self):
        def get(url, _):
            if url.endswith("robots.txt"): return ""
            if url == CQ_LIST: return f'<a href="{DETAIL}">candidate</a>'
            raise HTTPError(url, 503, "unavailable", {}, None)
        log=StringIO()
        with redirect_stderr(log):
            result,count,partial=couponquest_sources(get)
        self.assertEqual((result,count,partial),({},1,True))
        self.assertIn("HTTP 503",log.getvalue())

if __name__ == "__main__":
    unittest.main()
