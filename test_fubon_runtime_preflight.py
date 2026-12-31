import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from scripts import fubon_runtime_preflight as p


class RuntimePreflightTests(unittest.TestCase):
    def test_supported_linux_architectures(self):
        for machine, expected in (("aarch64", "arm64"), ("x86_64", "x86_64")):
            self.assertEqual(p.runtime_status("linux", machine, "CPython", (3, 12),
                                             ("glibc", "2.17")),
                             (expected, "linux_runtime_candidate"))

    def test_android_bionic_and_unsupported_platforms_fail_closed(self):
        cases = [("android", "aarch64", "CPython", (3, 12), ("glibc", "2.36")),
                 ("linux", "aarch64", "CPython", (3, 12), ("", "")),
                 ("linux", "aarch64", "CPython", (3, 12), ("glibc", "2.16")),
                 ("linux", "aarch64", "CPython", (3, 14), ("glibc", "2.36")),
                 ("linux", "aarch64", "PyPy", (3, 12), ("glibc", "2.36")),
                 ("linux", "armv7l", "CPython", (3, 12), ("glibc", "2.36"))]
        for args in cases:
            self.assertNotEqual(p.runtime_status(*args)[1], "linux_runtime_candidate")

    @patch.object(p, "_isolated_import")
    @patch.object(p, "runtime_status", return_value=("arm64", "linux_runtime_candidate"))
    def test_no_import_by_default_and_wrong_arch(self, runtime, worker):
        self.assertEqual(p.preflight()["state"], "linux_runtime_candidate")
        self.assertEqual(p.preflight(import_sdk=True, expect_arch="x86_64")["state"],
                         "architecture_mismatch")
        worker.assert_not_called()

    @patch.object(p, "_isolated_import", return_value="sdk_import_ok")
    @patch.object(p, "runtime_status", return_value=("arm64", "linux_runtime_candidate"))
    def test_import_success_is_not_login_or_android_readiness(self, runtime, worker):
        result = p.preflight(import_sdk=True, expect_arch="arm64")
        self.assertTrue(result["sdk_import_ok"])
        self.assertFalse(result["login_attempted"])
        self.assertFalse(result["production_eligible"])
        self.assertFalse(result["android_device_verified"])
        self.assertEqual(result["quote_requests"], 0)

    @patch.object(p.importlib.metadata, "version", return_value="1.0.0")
    def test_wrong_sdk_version_not_imported(self, version):
        self.assertEqual(p._import_state(), "sdk_version_mismatch")

    @patch.object(p.importlib.metadata, "version", side_effect=p.importlib.metadata.PackageNotFoundError)
    def test_missing_sdk(self, version):
        self.assertEqual(p._import_state(), "sdk_missing")

    def test_import_child_uses_only_minimal_environment(self):
        def mock_run(command, **kwargs):
            self.assertEqual(command[1], "-I")
            self.assertEqual(set(kwargs["env"]), {"HOME", "TMPDIR", "LANG"})
            self.assertNotIn("fixture-secret", str(kwargs["env"]))
            self.assertTrue(kwargs["start_new_session"])
            kwargs["stdout"].write(b"sdk_import_ok")
            kwargs["stdout"].flush()
            proc = Mock()
            proc.wait.return_value = 0
            return proc
        with patch.dict(os.environ, {"FUBON_MARKET_API_KEY": "fixture-secret",
                                     "PYTHONPATH": "fixture-secret"}), \
             patch.object(p.subprocess, "Popen", side_effect=mock_run):
            self.assertEqual(p._isolated_import(), "sdk_import_ok")

    def test_unrecognized_child_output_is_rejected(self):
        def mock_run(command, **kwargs):
            kwargs["stdout"].write(b"fixture-secret")
            kwargs["stdout"].flush()
            proc = Mock()
            proc.wait.return_value = 0
            return proc
        with patch.object(p.subprocess, "Popen", side_effect=mock_run):
            self.assertEqual(p._isolated_import(), "sdk_import_failed")

    def test_direct_worker_with_normal_environment_is_rejected(self):
        with patch.dict(os.environ, {"FUBON_MARKET_API_KEY": "fixture-secret"}), \
             patch.object(p, "_import_state") as sdk:
            self.assertEqual(p._worker(), 2)
            sdk.assert_not_called()

    def test_child_timeout_kills_process_group(self):
        proc = Mock(pid=12345)
        proc.wait.side_effect = [subprocess.TimeoutExpired("test", 0.1), 0]
        with patch.object(p.subprocess, "Popen", return_value=proc), \
             patch.object(p.os, "killpg") as kill:
            self.assertEqual(p._isolated_import(timeout=0.1), "sdk_import_timeout")
            kill.assert_called_once_with(12345, p.signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
