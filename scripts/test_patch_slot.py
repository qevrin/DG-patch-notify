import unittest
from datetime import datetime,timezone
from patch_slot import production_slot,due
from patch_precollect import run,Transient

class Slot(unittest.TestCase):
    def test_year_boundary(self):
        for d,on in (("2026-12-16",True),("2026-12-23",False),("2026-12-30",True),("2027-01-06",False),("2027-01-13",True)):
            slot=int(datetime.fromisoformat(d+"T12:00:00+00:00").timestamp())
            self.assertEqual(due("pubg",slot),on)
            self.assertTrue(due("overwatch",slot))
            self.assertTrue(due("coupon",slot))
    def test_late_rollover(self):
        slot=int(datetime.fromisoformat("2026-12-22T12:00:00+00:00").timestamp())
        self.assertFalse(due("pubg",slot))
        self.assertIsNone(production_slot(str(slot),datetime.fromisoformat("2026-12-22T18:48:11+00:00")))
        self.assertEqual(production_slot(str(slot),datetime.fromisoformat("2026-12-22T11:00:00+00:00")),slot)
        self.assertIsNone(production_slot(str(slot),datetime.fromisoformat("2026-12-22T12:00:00+00:00")))
    def test_503_retries_only_failed_prep(self):
        calls=[]; clock=[100]
        def prep(game,slot,cache):
            calls.append((game,clock[0]))
            if len(calls)==1: cache["details"]="ok";raise Transient()
            self.assertEqual(cache["details"],"ok")
            return "uploaded"
        self.assertEqual(run("pubg",2000,lambda:clock[0],lambda n:clock.__setitem__(0,clock[0]+n),prep),0)
        self.assertEqual(calls,[("pubg",100),("pubg",700)])
    def test_cutoff(self):
        self.assertEqual(run("pubg",500,lambda:100,lambda n:self.fail("late sleep"),lambda *args:(_ for _ in ()).throw(Transient())),1)
if __name__=="__main__": unittest.main()
