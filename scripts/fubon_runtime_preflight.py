"""Credential-free platform/import diagnostic for the pinned public Fubon SDK.

This is not the private market-data runner. It never constructs an SDK object,
logs in, loads a certificate, requests a quote, or turns on market permissions.
A compatible Linux userland is only a candidate, not Android certification.
"""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import tempfile

SDK_VERSION = "2.5.0"
IMPORT_TIMEOUT = 20
WORKER_STATES = frozenset({"sdk_missing", "sdk_version_mismatch",
                           "sdk_import_failed", "sdk_api_missing", "sdk_import_ok"})


def runtime_status(system, machine, implementation, version, libc):
    arch = {"aarch64": "arm64", "arm64": "arm64",
            "x86_64": "x86_64", "amd64": "x86_64"}.get(machine.lower(), "unsupported")
    if system != "linux" or arch == "unsupported":
        return arch, "unsupported_platform"
    if implementation != "CPython" or not (3, 8) <= tuple(version[:2]) <= (3, 13):
        return arch, "unsupported_python"
    name, release = libc
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)?", release)
    if name != "glibc" or not match or tuple(map(int, match.groups())) < (2, 17):
        return arch, "unsupported_libc"
    return arch, "linux_runtime_candidate"


def _import_state():
    try:
        installed = importlib.metadata.version("fubon-neo")
    except importlib.metadata.PackageNotFoundError:
        return "sdk_missing"
    except Exception:
        return "sdk_import_failed"
    if installed != SDK_VERSION:
        return "sdk_version_mismatch"
    try:
        from fubon_neo.sdk import FubonSDK
        # No SDK instance: even constructors and native initializers are out
        # of scope beyond unavoidable module import initialization.
        if not all(callable(getattr(FubonSDK, attr, None))
                   for attr in ("apikey_login", "init_realtime")):
            return "sdk_api_missing"
    except Exception:
        return "sdk_import_failed"
    return "sdk_import_ok"


def _worker():
    # This entry point is internal; do not import from a normal shell.
    if not sys.flags.isolated or set(os.environ) - {"HOME", "TMPDIR", "LANG", "LC_CTYPE"}:
        return 2
    # Suppress Python and native SDK output; emit a fixed state only.
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    fd = os.dup(1)
    try:
        with open(os.devnull, "wb") as null:
            os.dup2(null.fileno(), 1)
            os.dup2(null.fileno(), 2)
        os.write(fd, _import_state().encode("ascii"))
        return 0
    finally:
        os.close(fd)


def _isolated_import(timeout=IMPORT_TIMEOUT):
    # No inherited secrets, environment injection, user-site or current dir.
    # A network-isolated clean host is needed for a real SDK import. Its native
    # code is not sandboxed by this function alone.
    try:
        with tempfile.TemporaryDirectory(prefix="fubon-sdk-check-") as work:
            env = {"HOME": work, "TMPDIR": work, "LANG": "C.UTF-8"}
            command = [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"]
            with tempfile.TemporaryFile(dir=work) as output:
                proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=subprocess.DEVNULL,
                                        env=env, cwd=work, start_new_session=True)
                try:
                    code = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                    return "sdk_import_timeout"
                output.seek(0)
                result = output.read(64)
                try:
                    state = result.decode("ascii")
                except UnicodeError:
                    return "sdk_import_failed"
                return state if code == 0 and state in WORKER_STATES else "sdk_import_failed"
    except (OSError, ValueError):
        return "sdk_import_failed"


def preflight(*, import_sdk=False, expect_arch=None):
    arch, state = runtime_status(sys.platform, platform.machine(),
                                 platform.python_implementation(),
                                 sys.version_info, platform.libc_ver())
    if expect_arch is not None and arch != expect_arch:
        state = "architecture_mismatch"
    if state == "linux_runtime_candidate" and import_sdk:
        state = _isolated_import()
    return {"schema": 1, "architecture": arch, "state": state,
            "sdk_version": SDK_VERSION if state == "sdk_import_ok" else None,
            "sdk_import_ok": state == "sdk_import_ok", "login_attempted": False,
            "quote_requests": 0, "production_eligible": False,
            "android_device_verified": False}


def main(argv=None):
    if argv == ["--worker"]:
        return _worker()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-sdk", action="store_true",
                        help="import verified SDK on a clean network-isolated host")
    parser.add_argument("--expect-arch", choices=("arm64", "x86_64"))
    args = parser.parse_args(argv)
    result = preflight(import_sdk=args.import_sdk, expect_arch=args.expect_arch)
    print(json.dumps(result, sort_keys=True))
    expected = "sdk_import_ok" if args.import_sdk else "linux_runtime_candidate"
    return 0 if result["state"] == expected else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
