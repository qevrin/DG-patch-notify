"""Run coupon collector and stage validated candidates in a protected Cloudflare Worker."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from patch_slot import production_slot
from urllib.request import build_opener, Request

from pubg_coupons import canonical, CODE, NoRedirect, TARGETS

HOST = "https://patch-notify-sender.qudth853.workers.dev"
MAX_CANDIDATES = 40

class PreparationError(Exception):
    pass

class Coupon503(PreparationError):
    pass

def gather(source):
    script = Path(__file__).with_name("pubg_coupons.py")
    args = [canonical(source)] if source else ["--discover"]
    # The read-only collector does not need Worker or Cloudflare credentials.
    env = {k: v for k, v in os.environ.items() if k in {
        "PATH", "HOME", "LANG", "LC_ALL", "PLAYWRIGHT_BROWSERS_PATH",
        "PYTHONUTF8", "SSL_CERT_FILE", "SSL_CERT_DIR",
    }}
    process = subprocess.run(
        [sys.executable, str(script), *args], capture_output=True,
        text=True, encoding="utf-8", env=env, timeout=480, check=False,
    )
    for line in process.stderr.splitlines():
        if line.startswith(("CouponQuest discovery: ", "CouponQuest discovery unavailable: ", "Coupon collection incomplete: ", "PUBG source: ")):
            print(line)
    if any("HTTP 503" in line or "unavailable: 503" in line for line in process.stderr.splitlines()):
        raise Coupon503("source_503")
    if process.returncode or len(process.stdout) > 100_000:
        raise PreparationError("공식 공지 수집이 완료되지 않아 업로드하지 않았습니다.")
    # Existing Playwright helper may emit status lines before the final JSON.
    try:
        return json.loads(process.stdout)
    except ValueError:
        raise PreparationError("수집 결과의 JSON 형식이 올바르지 않습니다.") from None

def prepare(candidates, now):
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise PreparationError("쿠폰 수집 결과의 개수 또는 형식이 올바르지 않습니다.")
    pending = {}
    for item in candidates:
        if not isinstance(item, dict) or item.get("status") != "review_required":
            raise PreparationError("쿠폰 후보 형식이 올바르지 않습니다.")
        code, source, when, labels = (item.get(key) for key in ("code", "source_url", "expires_at", "platform_labels"))
        if (
            not isinstance(code, str) or not 5 <= len(code) <= 32 or not CODE.fullmatch(code)
            or not isinstance(source, str) or not isinstance(when, str) or len(when) > 40
            or not isinstance(labels, list) or not 1 <= len(labels) <= 12
            or not all(isinstance(x, str) and TARGETS.fullmatch(x) for x in labels)
        ):
            raise PreparationError("쿠폰 후보 값이 올바르지 않습니다.")
        try:
            source = canonical(source)
            until = datetime.fromisoformat(when)
        except ValueError:
            raise PreparationError("공식 출처 또는 만료 시각이 올바르지 않습니다.") from None
        if until.utcoffset() is None:
            raise PreparationError("만료 시각에 시간대가 없습니다.")
        normalized = {label.casefold() for label in labels}
        pc = [name for name, choices in (("Steam", {"steam","스팀"}), ("카카오", {"kakao","카카오"})) if normalized & choices]
        if not pc: raise PreparationError("PC 플랫폼 Steam 또는 카카오 확인이 필요합니다.")
        if until <= now:
            continue
        payload = {"code": code, "source_url": source, "expires_at": until.astimezone(timezone.utc).isoformat(), "platform_labels": pc}
        if code in pending and pending[code] != payload:
            raise PreparationError("동일 쿠폰 코드에 서로 다른 출처 또는 조건이 있어 업로드하지 않았습니다.")
        pending[code] = payload
    return list(pending.values())

def upload_all(candidates, slot=None):
    if slot is None or production_slot(str(slot)) is None: raise PreparationError("원래 21시 슬롯이 없거나 수집 시간이 종료되었습니다.")
    configured = os.environ.get("WORKER_BASE_URL", "").strip().rstrip("/")
    if configured != HOST:
        raise PreparationError("WORKER_BASE_URL이 프로젝트의 등록된 Cloudflare Worker 주소와 다릅니다.")
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "DG-Patch-Notify/1.0"}
    for name, env in (
        ("Authorization", "WORKER_UPLOAD_TOKEN"),
        ("CF-Access-Client-Id", "CF_ACCESS_CLIENT_ID"),
        ("CF-Access-Client-Secret", "CF_ACCESS_CLIENT_SECRET"),
    ):
        value = os.environ.get(env, "")
        if not value or any(not 33 <= ord(char) <= 126 for char in value):
            raise PreparationError(f"{env} 설정을 확인하세요.")
        headers[name] = "Bearer " + value if name == "Authorization" else value
    client = build_opener(NoRedirect)
    inserted = 0
    for payload in candidates:
        if datetime.fromisoformat(payload["expires_at"]) <= datetime.now(timezone.utc):
            continue
        if production_slot(str(slot)) is None: raise PreparationError("수집 시간 종료")
        payload = {**payload, "scheduled_at": slot}
        request = Request(HOST + "/coupon-jobs", method="POST", headers=headers, data=json.dumps(payload, ensure_ascii=False).encode())
        try:
            with client.open(request, timeout=20) as response:
                result = json.loads(response.read(8192))
                if response.status not in {200, 201} or not isinstance(result, dict) or result.get("ok") is not True or type(result.get("inserted")) is not bool:
                    raise ValueError
                if result.get("queue_status") not in ("uploaded","already_queued","sent"):
                    raise PreparationError("stale coupon queue conflict")
                inserted += int(result["inserted"])
        except HTTPError as e:
            if e.code==503: raise Coupon503("worker_503") from None
            raise PreparationError(f"worker_http_{e.code}") from None
        except Exception:
            # Request exception text may contain sensitive information; never print it.
            raise PreparationError(f"Cloudflare 저장 응답을 확인하지 못했습니다. 확인된 신규 저장: {inserted}건.") from None
    return inserted

def main():
    try:
        switch = os.environ.get("PUBG_COUPON_UPLOAD", "false")
        if switch not in {"true", "false"}:
            raise PreparationError("업로드 여부 설정이 올바르지 않습니다.")
        mode = "upload" if switch == "true" else "dry-run"
        source = os.environ.get("PUBG_COUPON_SOURCE_URL", "").strip()
        slot = production_slot(os.environ.get("PATCH_SLOT_UTC","")) if switch=="true" else None
        if switch=="true" and slot is None: raise PreparationError("수집 시간 종료 또는 예정 시각 없음")
        candidates=None
        while True:
            try:
                if candidates is None: candidates=prepare(gather(source), datetime.now(timezone.utc))
                count = upload_all(candidates,slot) if switch=="true" and candidates else 0
                break
            except Coupon503:
                if not slot or time.time()+600>=slot: raise
                print("PUBG_COUPON outcome=retry_503_in_600s",flush=True)
                time.sleep(600)
        # Only counts are logged; code, URLs and authorization remain private to the process.
        print(f"PUBG_COUPON mode={mode} candidates={len(candidates)} inserted={count}")
        return 0
    except PreparationError as error:
        print(str(error), file=sys.stderr)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        print("쿠폰 수집 또는 업로드를 완료하지 못했습니다.", file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
