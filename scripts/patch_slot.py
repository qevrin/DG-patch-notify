"""Korean-time production slot: one evening, never move to tomorrow."""
from datetime import datetime, timezone, timedelta, date
import os
KST = timezone(timedelta(hours=9))
ANCHOR = date(2026,12,16)

def due(game, slot):
    day = datetime.fromtimestamp(slot, KST).date()
    return game in ("overwatch", "coupon") or (
        game in ("valorant","pubg") and day.weekday()==2 and (day-ANCHOR).days % 14 == 0)

def production_slot(raw="", now=None):
    now = now or datetime.now(timezone.utc)
    if raw:
        if not raw.isdigit(): return None
        slot = int(raw)
    else:
        local = now.astimezone(KST)
        slot = int(local.replace(hour=21,minute=0,second=0,microsecond=0).timestamp())
    if slot % 86400 != 12*3600: return None
    return slot if slot-3600 <= now.timestamp() < slot else None

if __name__=="__main__":
    game = os.environ["PATCH_GAME"]
    slot = production_slot(os.environ.get("PATCH_SLOT_UTC",""))
    run = bool(slot and due(game,slot))
    with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as f:
        print(f"run={str(run).lower()}",file=f)
        print(f"slot={slot or ''}",file=f)
    print(f"PATCH_GATE game={game} slot={slot} outcome={'ready' if run else 'outside_slot_or_not_due'}")
