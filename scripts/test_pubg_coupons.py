import pubg_coupons as m
from pubg_coupons import KST, collect, main

from datetime import datetime
import unittest
class Cases(unittest.TestCase):
    now = datetime(2026,12,12,11,0,tzinfo=KST)
    url = "https://pubg.com/ko/news/123"
    positive = "<article><p>G-COIN 리딤 코드</p><ul><li>FIXTURE12</li><li>한 계정당 한 번만 수령 가능합니다.</li><li>26/12/13, 8 PM (KST)까지</li><li>PC Steam/Kakao/Epic Games Store</li></ul></article>"
    def test_positive(self):
        c=collect(self.url,self.positive,self.now)
        self.assertEqual(c[0]["code"],"FIXTURE12")
        self.assertEqual(c[0]["expires_at"],"2026-12-13T20:00:00+09:00")
        self.assertEqual(c[0]["status"],"review_required")
    def test_expired(self):
        self.assertEqual(collect(self.url,self.positive.replace("26/12/13","23/11/03"),self.now),[])
    def test_private(self):
        self.assertEqual(collect(self.url,self.positive.replace("FIXTURE12</li>","FIXTURE12</li><li>당첨자에게 이메일 지급</li>"),self.now),[])
    def test_unknown_expiry(self):
        self.assertEqual(collect(self.url,self.positive.replace("26/12/13","언젠가"),self.now),[])
    def test_no_shared_scope(self):
        self.assertEqual(collect(self.url,self.positive.replace("한 계정당 한 번","선착순으로 한 번"),self.now),[])
    def test_coupon_item(self):
        self.assertEqual(collect(self.url,"<li>밀수품 쿠폰 x20</li>",self.now),[])
    def test_dedup(self):
        self.assertEqual(len(collect(self.url,self.positive+self.positive,self.now)),1)
    def test_foreign_domains(self):
        for u in (self.url.replace("pubg.com","pubg.com.evil.test"),self.url.replace("pubg.com","pubg.com@evil.test"),"https://pubg.com/ko/events/redeem",self.url+"?redirect=x"):
            with self.assertRaises(ValueError): collect(u,self.positive,self.now)
    def test_return_codes(self):
        import contextlib, io
        old = m.fetch
        old_datetime = m.datetime
        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None): return self.now
        m.datetime = Frozen
        with contextlib.redirect_stdout(io.StringIO()) as std:
            try:
                m.fetch = lambda u: self.positive
                self.assertEqual(main([self.url]),0)
                self.assertIn("FIXTURE12",std.getvalue())
                def failed(u): raise OSError("fixture")
                m.fetch = failed
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(main([self.url]),1)
                self.assertIn("incomplete",err.getvalue())
            finally:
                m.fetch = old
                m.datetime = old_datetime
if __name__ == "__main__":
    unittest.main(verbosity=2)
