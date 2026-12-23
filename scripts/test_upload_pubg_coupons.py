import contextlib
from datetime import datetime, timezone
import io
import json
import subprocess
import types
import unittest
from unittest.mock import patch
import upload_pubg_coupons as target

SOURCE = "https://pubg.com/ko/news/6835"
CANDIDATE = {"code":"FIXTURE-1234", "source_url":SOURCE, "expires_at":"2099-01-01T20:00:00+09:00", "platform_labels":["Steam","PC"], "status":"review_required"}
ENV = {
    "PUBG_COUPON_UPLOAD":"true", "WORKER_BASE_URL":target.HOST + "/",
    "WORKER_UPLOAD_TOKEN":"fixture-upload-secret", "CF_ACCESS_CLIENT_ID":"fixture-access-id", "CF_ACCESS_CLIENT_SECRET":"fixture-access-secret",
}

class Reply(io.BytesIO):
    status = 201

class Tests(unittest.TestCase):
    def invoke(self, env, gathered=None, gather_error=None):
        body, errors = io.StringIO(), io.StringIO()
        with patch.dict(target.os.environ, env, clear=True), patch.object(target, "production_slot", return_value=2000000000), patch.object(target, "gather", return_value=gathered, side_effect=gather_error), patch.object(target, "build_opener") as build, contextlib.redirect_stdout(body), contextlib.redirect_stderr(errors):
            opener = build.return_value
            opener.open.return_value = Reply(b'{"ok":true,"inserted":true,"queue_status":"uploaded"}')
            rc = target.main()
            return rc, body.getvalue(), errors.getvalue(), build, opener

    def test_manual_defaults_dry_and_logs_only_count(self):
        rc, out, err, build, _ = self.invoke({}, [CANDIDATE])
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("mode=dry-run candidates=1 inserted=0", out)
        self.assertNotIn("FIXTURE", out)
        build.assert_not_called()

    def test_upload_uses_bearer_access_headers_and_schema(self):
        rc, out, err, _, opener = self.invoke(ENV, [CANDIDATE, CANDIDATE])
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("mode=upload candidates=1 inserted=1", out)
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        headers = {k.lower():v for k,v in request.header_items()}
        self.assertEqual(request.full_url, target.HOST + "/coupon-jobs")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(headers["authorization"], "Bearer fixture-upload-secret")
        self.assertEqual(headers["cf-access-client-id"], "fixture-access-id")
        self.assertEqual(headers["cf-access-client-secret"], "fixture-access-secret")
        payload = json.loads(request.data)
        self.assertEqual(set(payload), {"code","source_url","expires_at","platform_labels","scheduled_at"})
        self.assertEqual(payload["expires_at"],"2099-01-01T11:00:00+00:00")
        self.assertNotIn("FIXTURE", out)

    def test_collection_failure_sends_nothing(self):
        rc, out, err, build, _ = self.invoke(ENV, gather_error=target.PreparationError("partial source failure"))
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("partial", err)
        build.assert_not_called()

    def test_collector_subprocess_partial_output_is_discarded_and_credentials_removed(self):
        with patch.dict(target.os.environ, ENV, clear=True), patch.object(target.subprocess, "run", return_value=subprocess.CompletedProcess([],1,json.dumps([CANDIDATE]),"secret")) as run:
            with self.assertRaises(target.PreparationError):
                target.gather(SOURCE)
            self.assertNotIn("WORKER_UPLOAD_TOKEN",run.call_args.kwargs["env"])
            self.assertNotIn("CF_ACCESS_CLIENT_SECRET",run.call_args.kwargs["env"])

    def test_invalid_or_conflicting_batch_sends_nothing(self):
        for broken in (dict(CANDIDATE, code="@everyone"), dict(CANDIDATE, expires_at="2099-01-01T12:00:00"), dict(CANDIDATE, source_url="https://evil.test/ko/news/1"), dict(CANDIDATE, platform_labels=["Console @here"]), dict(CANDIDATE, platform_labels=["Epic"])):
            with self.subTest(broken=broken):
                rc, _, _, build, _ = self.invoke(ENV, [CANDIDATE, broken])
                self.assertEqual(rc, 1)
                build.assert_not_called()

    def test_empty_and_expired_skip_worker(self):
        for batch in ([], [dict(CANDIDATE, expires_at="2025-01-01T00:00:00+00:00")]):
            rc, out, err, build, _ = self.invoke(ENV, batch)
            self.assertEqual((rc, err), (0, ""))
            self.assertIn("candidates=0 inserted=0", out)
            build.assert_not_called()

    def test_no_credentials_to_wrong_host(self):
        rc, _, err, build, _ = self.invoke(dict(ENV, WORKER_BASE_URL="https://evil.test"), [CANDIDATE])
        self.assertEqual(rc, 1)
        self.assertIn("WORKER_BASE_URL", err)
        build.assert_not_called()

    def test_uncertain_worker_result_fails_without_raw_body(self):
        with patch.dict(target.os.environ, ENV, clear=True), patch.object(target, "production_slot", return_value=2000000000), patch.object(target, "build_opener") as build:
            opener = build.return_value
            opener.open.return_value = Reply(b'{"ok":true,"inserted":"SECRET_BRITTLE_RESPONSE"}')
            candidates = target.prepare([CANDIDATE],datetime.now(timezone.utc))
            with self.assertRaises(target.PreparationError) as result:
                target.upload_all(candidates,2000000000)
            self.assertNotIn("SECRET_BRITTLE_RESPONSE",str(result.exception))

if __name__ == "__main__":
    unittest.main()
