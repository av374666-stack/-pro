import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import fubon_private_runner as r
from scripts import fugle_intraday as c


class PrivateRunnerTests(unittest.TestCase):
    def setUp(self):
        # Mock a private host for positive fixtures, even when CI runs tests.
        ci = patch.dict(os.environ, {"GITHUB_ACTIONS": "false"})
        ci.start()
        self.addCleanup(ci.stop)
        self.now = dt.datetime(2026,12,30,10,0,tzinfo=c.TZ)
        self.watch = [str(s) for s in range(1000,1020)]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cert = Path(self.tmp.name)/"fixture.cert"
        cert.write_text("not a real certificate")
        cert.chmod(0o600)
        runtime = patch.object(r, "_runtime_state", return_value="runtime_ready")
        runtime.start()
        self.addCleanup(runtime.stop)
        self.env = dict(FUBON_INTRADAY_PROBE_ALLOWED="true",
                        FUBON_MARKET_ONLY_KEY_CONFIRMED="true",
                        FUBON_PERSONAL_ID="fixture-id", FUBON_MARKET_API_KEY="fixture-key",
                        FUBON_CERT_PATH=str(cert), FUBON_CERT_PASSWORD="fixture-password")

    def test_certificate_must_be_private_regular_owned_file(self):
        cert = Path(self.env["FUBON_CERT_PATH"])
        cert.chmod(0o644)
        self.assertFalse(r._config(self.env))
        cert.chmod(0o600)
        link = cert.with_name("fixture-link.cert")
        link.symlink_to(cert)
        linked = dict(self.env, FUBON_CERT_PATH=str(link))
        self.assertFalse(r._config(linked))
        self.assertTrue(r._config(self.env))

    def test_default_and_actions_closed(self):
        with patch.object(r,"_run_child") as child:
            for env in ({},dict(self.env,GITHUB_ACTIONS="true"),dict(self.env,FUBON_MARKET_ONLY_KEY_CONFIRMED="false")):
                self.assertEqual(r.probe_private(self.watch,environ=env,clock=lambda:self.now)["state"],"disabled")
            self.assertEqual(r.probe_private(self.watch,environ=self.env,clock=lambda:self.now.replace(hour=18))["state"],"outside_session")
            child.assert_not_called()

    def test_real_actions_marker_cannot_be_overridden_by_injected_env(self):
        sdk = Mock()
        with patch.dict(os.environ, {"GITHUB_ACTIONS": " TRUE "}), patch.object(r, "_run_child") as child:
            for env in (self.env, dict(self.env, GITHUB_ACTIONS="false")):
                self.assertEqual(r.probe_private(self.watch, environ=env, clock=lambda:self.now)["state"], "disabled")
                self.assertEqual(r.sdk_worker(self.watch, None, env, factory=sdk, clock=lambda:self.now)["state"], "disabled")
            child.assert_not_called()
            sdk.assert_not_called()

    def test_runtime_gate_rejects_unsupported_host_and_sdk_before_child_or_login(self):
        sdk = Mock()
        for state in ("unsupported_runtime", "sdk_version_mismatch", "sdk_unavailable"):
            with self.subTest(state=state), patch.object(r, "_runtime_state", return_value=state), \
                 patch.object(r, "_run_child") as child:
                self.assertEqual(r.probe_private(self.watch, environ=self.env,
                                                 clock=lambda:self.now)["state"], state)
                self.assertEqual(r.sdk_worker(self.watch, None, self.env,
                                              factory=sdk, clock=lambda:self.now)["state"], state)
                child.assert_not_called()
        sdk.assert_not_called()

    def test_private_child_is_bounded_and_minimal(self):
        env = dict(self.env, UNRELATED_SECRET="must not be forwarded")
        value = r._status(self.watch,"completed")
        with patch.object(r,"_run_child",return_value=(value,"completed")) as child:
            self.assertEqual(r.probe_private(self.watch,environ=env,clock=lambda:self.now),value)
            command,payload,childenv,cwd,timeout = child.call_args.args
            self.assertEqual(timeout,40)
            self.assertNotIn("fixture-key",str(command)+str(payload))
            self.assertNotIn("UNRELATED_SECRET",childenv)
            self.assertNotIn("GITHUB_ACTIONS",childenv)

    def test_unknown_worker_fields_are_not_forwarded(self):
        for field,val in (("private","private-value"),("state","private-value"),("reasons",{"private-value":1})):
            raw = r._status(self.watch,"completed")
            raw[field]=val
            result=r._project(raw,self.watch)
            self.assertEqual(result["state"],"private_worker_failed")
            self.assertNotIn("private-value",str(result))

    def test_real_subprocess_hard_timeout(self):
        data,state=r._run_child([sys.executable,"-c","import time; time.sleep(10)"],b"",{},self.tmp.name,0.1)
        self.assertIsNone(data)
        self.assertEqual(state,"private_worker_timeout")

    def test_only_api_key_login_and_market_calls(self):
        sdk=Mock()
        sdk.apikey_login.return_value.is_success=True
        def quote(symbol,**_):
            return {"date":self.now.date().isoformat(),"type":"EQUITY",
                    "exchange":"TWSE","market":"TSE","symbol":symbol,
                    "data":[{"price":123.45,"size":1,"volume":2,"serial":123,
                             "time":(self.now-c.EPOCH)//dt.timedelta(microseconds=1)}]}
        sdk.marketdata.rest_client.stock.intraday.trades.side_effect=quote
        result=r.sdk_worker(self.watch,None,self.env,factory=lambda:sdk,clock=lambda:self.now)
        self.assertTrue(result["coverage_pass"])
        self.assertNotIn("123.45",str(result))
        self.assertEqual(sdk.marketdata.rest_client.stock.intraday.trades.call_count,20)
        sdk.login.assert_not_called()
        sdk.stock.place_order.assert_not_called()
        sdk.apikey_login.assert_called_once()
        sdk.init_realtime.assert_called_once()

    def test_denied_login_never_requests(self):
        sdk=Mock()
        sdk.apikey_login.return_value.is_success=False
        result=r.sdk_worker(self.watch,None,self.env,factory=lambda:sdk,clock=lambda:self.now)
        self.assertEqual(result["state"],"authentication_denied")
        sdk.init_realtime.assert_not_called()


if __name__=="__main__":
    unittest.main()
