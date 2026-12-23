"""Collect only, build an AI patch card and upload to D1; never access Discord."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
import json, os, sys, time
from patch_slot import production_slot, due

HOST="https://patch-notify-sender.qudth853.workers.dev"
ROOT=Path(__file__).resolve().parents[1]
GAMES={"overwatch":("fetch_overwatch_ids",0xF99E1A),"pubg":("fetch_pubg_ids",0xF2A900),"valorant":("fetch_valorant_ids",0xFF4655)}

class Transient(Exception): pass
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def request(path,payload=None):
    if os.environ.get("WORKER_BASE_URL","").strip().rstrip("/")!=HOST:
        raise RuntimeError("WORKER_BASE_URL invalid")
    headers={"Content-Type":"application/json","Accept":"application/json","User-Agent":"DG-Patch-Notify/1.0"}
    for k,n in (("Authorization","WORKER_UPLOAD_TOKEN"),("CF-Access-Client-Id","CF_ACCESS_CLIENT_ID"),("CF-Access-Client-Secret","CF_ACCESS_CLIENT_SECRET")):
        v=os.environ.get(n,"")
        if not v or any(not 33<=ord(c)<=126 for c in v): raise RuntimeError(n+" missing or invalid")
        headers[k]="Bearer "+v if k=="Authorization" else v
    body=None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    req=Request(HOST+path,data=body,headers=headers,method="GET" if body is None else "POST")
    try:
        with build_opener(NoRedirect).open(req,timeout=30) as res:
            data=json.loads(res.read(65536))
    except HTTPError as e:
        if e.code==503: raise Transient("worker_503") from None
        raise RuntimeError(f"worker_http_{e.code}") from None
    if data.get("ok") is not True: raise RuntimeError("worker response invalid")
    return data

def seen(game):
    state=json.loads((ROOT/"state"/"actions"/(game+".json")).read_text(encoding="utf-8"))
    if state.get("initialized") is not True or not isinstance(state.get("seen"),list) or not all(isinstance(x,str) for x in state["seen"]):
        raise RuntimeError("legacy state missing")
    if state.get("pending"): raise RuntimeError("legacy pending requires review")
    return set(state["seen"])

def prepare(game,slot,cache):
    import check_patches as patches
    fetch,color=GAMES[game]
    if "health" not in cache:
        h=request("/health")
        if h.get("database")!="ready" or h.get("upload_auth")!="configured" or h.get("manual_send_enabled") is not False or h.get("delivery") not in ("disabled","scheduled") or h.get("slot_contract")!=2: raise RuntimeError("worker not ready for cutover")
        cache["health"]=True
    if "url" not in cache:
        ids=getattr(patches,fetch)()
        if not ids: raise RuntimeError("source_empty")
        cache["url"]=ids[0]
    url=cache["url"]
    if url in seen(game): return "already_sent_legacy"
    if "checked" not in cache:
        status=request("/job-status",{"game":game,"article_url":url,"scheduled_at":slot}).get("queue_status")
        if status=="stale_conflict": raise RuntimeError("stale_conflict")
        if status in ("sent","already_queued"): return status
        if status!="new": raise RuntimeError("invalid queue status")
        cache["checked"]=True
    if "details" not in cache: cache["details"]=patches.fetch_article_details(url)
    details=cache["details"]
    if not details.get("raw_text","").strip(): raise RuntimeError("article_empty")
    if "embed" not in cache:
        # 503 signals from Gemini propagate instead of a short internal retry.
        summary=patches.summarize_with_ai(details["raw_text"])
        if not isinstance(summary,dict) or not summary.get("intro") or not summary.get("sections"): raise RuntimeError("summary_failed")
        cache["embed"]=patches.build_embed_from_ai(details,summary,color)
    if production_slot(str(slot)) is None: return "late_no_upload"
    result=request("/jobs",{"game":game,"format":"ai","article_url":url,"payload":{"embeds":[cache["embed"]]},"banner_url":f"https://raw.githubusercontent.com/qevrin/DG-patch-notify/main/assets/{game}_banner.png","scheduled_at":slot})
    status=result.get("queue_status")
    if status not in ("uploaded","already_queued","sent"): raise RuntimeError("stale_or_invalid_queue")
    return status

def retryable(e):
    return isinstance(e,Transient) or getattr(e,"status_code",None)==503 or getattr(getattr(e,"response",None),"status_code",None)==503 or getattr(e,"code",None)==503

def run(game,slot,now=time.time,sleep=time.sleep,prepare_fn=prepare):
    cache={}
    while now()<slot:
        try:
            state=prepare_fn(game,slot,cache)
            print(f"PATCH_PREP game={game} slot_utc={slot} outcome={state}")
            return 0 if state!="late_no_upload" else 1
        except Exception as e:
            if not retryable(e) or now()+600>=slot:
                print(f"PATCH_PREP game={game} slot_utc={slot} outcome=failed type={type(e).__name__}",file=sys.stderr)
                return 1
            print(f"PATCH_PREP game={game} slot_utc={slot} outcome=retry_503_in_600s",flush=True)
            sleep(600)
    print(f"PATCH_PREP game={game} slot_utc={slot} outcome=missed")
    return 1

if __name__=="__main__":
    game=os.environ["PATCH_GAME"];slot=production_slot(os.environ.get("PATCH_SLOT_UTC",""))
    if not slot or not due(game,slot): raise SystemExit("outside original collection slot")
    os.environ["PATCH_PREP_RETRY_503"]="true"
    raise SystemExit(run(game,slot))
