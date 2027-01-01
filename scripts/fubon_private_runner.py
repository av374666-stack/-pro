"""Opt-in private Linux runner for Fubon market-only capability checking.

Not used by public CI capture or Pages. A parent enforces a single hard deadline
on all SDK activity, including login. No credentials or quotes cross the result
channel. The host must be private and the API key must be restricted to行情.
"""
import datetime as dt
import importlib.metadata
import json
import os
import platform
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile

from scripts import fubon_intraday as f
from scripts import fubon_runtime_preflight as runtime
from scripts import fugle_intraday as c

REQUIRED = ("FUBON_PERSONAL_ID", "FUBON_MARKET_API_KEY", "FUBON_CERT_PATH",
            "FUBON_CERT_PASSWORD")
ROOT = Path(__file__).resolve().parents[1]
STATES = frozenset({"disabled", "private_transport_unavailable", "invalid_watch",
    "outside_session", "bounded_stop", "completed", "authentication_denied",
    "permission_denied", "redirect_blocked", "rate_limited", "server_directed_wait",
    "private_transport_stop", "private_config_missing", "sdk_unavailable",
    "private_worker_failed", "private_worker_timeout", "unsupported_runtime",
    "sdk_version_mismatch"})
REASONS = frozenset({"outside_session", "identity_or_date", "trial_trade",
    "invalid_response", "empty_trades", "invalid_trade", "invalid_serial",
    "invalid_timestamp", "outside_trade_session", "future_trade", "stale_trade",
    "fresh", "previous_decision_cutoff", "expired_at_cutoff",
    "authentication_denied", "permission_denied", "redirect_blocked",
    "rate_limited", "server_directed_wait", "private_transport_stop",
    "http_error", "transport_unavailable"})


def _status(watch, state):
    result = c.empty_summary(f.SOURCE, watch if isinstance(watch,list) else [], 16)
    result["state"] = state
    return result


def _watch_ok(watch):
    return (isinstance(watch, list) and len(watch) == 20 and
            all(isinstance(s, str) and c.SYMBOL.fullmatch(s) for s in watch) and
            len(set(watch)) == 20)


def _permitted(env):
    return (env.get("FUBON_INTRADAY_PROBE_ALLOWED") == "true" and
            env.get("FUBON_MARKET_ONLY_KEY_CONFIRMED") == "true")


def _running_in_actions(env):
    # A caller-supplied mapping must not override the real host CI marker.
    return any(e.get("GITHUB_ACTIONS", "").strip().lower() == "true"
               for e in (os.environ, env))


def _config(env):
    if not all(isinstance(env.get(k), str) and env[k].strip() for k in REQUIRED):
        return False
    path = Path(env["FUBON_CERT_PATH"])
    if not path.is_absolute():
        return False
    try:
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_mode & 0o077 == 0)
    except (AttributeError, OSError):
        return False


def _runtime_state():
    """Require the exact documented Linux runtime and pinned SDK before secrets are used."""
    _, state = runtime.runtime_status(
        sys.platform, platform.machine(), platform.python_implementation(),
        sys.version_info, platform.libc_ver())
    if state != "linux_runtime_candidate":
        return "unsupported_runtime"
    try:
        installed = importlib.metadata.version("fubon-neo")
    except importlib.metadata.PackageNotFoundError:
        return "sdk_unavailable"
    except Exception:
        return "sdk_unavailable"
    return "runtime_ready" if installed == runtime.SDK_VERSION else "sdk_version_mismatch"


def _project(raw, watch):
    """Strict allowlist: never pass unknown fields or arbitrary SDK text."""
    fail = _status(watch, "private_worker_failed")
    if not isinstance(raw, dict) or set(raw) != set(fail):
        return fail
    if (raw.get("source") != f.SOURCE or not isinstance(raw.get("state"),str) or raw.get("state") not in STATES or
        raw.get("public_ledger_modified") is not False or
        type(raw.get("coverage_pass")) is not bool or
        any(type(raw.get(k)) is not int for k in
            ("watch_count", "minimum", "requests", "fresh_at_cutoff")) or
        raw["watch_count"] != 20 or raw["minimum"] != 16 or
        not 0 <= raw["fresh_at_cutoff"] <= raw["requests"] <= 20):
        return fail
    if raw["coverage_pass"] != (raw["state"] == "completed" and raw["fresh_at_cutoff"] >= 16):
        return fail
    reasons = raw["reasons"]
    if not isinstance(reasons, dict) or any(k not in REASONS or type(v) is not int
                                             or not 0 <= v <= 20 for k,v in reasons.items()):
        return fail
    return raw


def sdk_worker(watch, previous, env, *, factory=None, clock=None):
    """Run only in the isolated worker. Never logs SDK account/result objects."""
    clock = clock or (lambda: dt.datetime.now(c.TZ))
    if not _watch_ok(watch):
        return _status(watch, "invalid_watch")
    if not _permitted(env) or _running_in_actions(env):
        return _status(watch, "disabled")
    runtime_state = _runtime_state()
    if runtime_state != "runtime_ready":
        return _status(watch, runtime_state)
    if not c.session(clock()):
        return _status(watch, "outside_session")
    if previous is not None and (not isinstance(previous,dt.datetime) or previous.tzinfo is None):
        return _status(watch, "invalid_watch")
    if not _config(env):
        return _status(watch, "private_config_missing")
    if factory is None:
        try:
            from fubon_neo.sdk import FubonSDK
            factory = FubonSDK
        except Exception:
            return _status(watch, "sdk_unavailable")
    try:
        sdk = factory()
        login = sdk.apikey_login(*(env[k] for k in REQUIRED))
        if getattr(login, "is_success", False) is not True:
            return _status(watch, "authentication_denied")
        sdk.init_realtime()
        stock = sdk.marketdata.rest_client.stock
        return f.probe(watch, allowed=True, previous=previous, clock=clock,
                       fetch=lambda symbol, _timeout: f.sdk_trade_request(stock, symbol))
    except Exception:
        return _status(watch, "private_transport_stop")


def _run_child(command, payload, env, cwd, timeout):
    # No shell. Kill the process group on timeout, including SDK descendants.
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env, cwd=cwd,
                          start_new_session=True) as proc:
        try:
            out, _ = proc.communicate(payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            return None, "private_worker_timeout"
        if proc.returncode != 0 or len(out) > 4096:
            return None, "private_worker_failed"
        try:
            return json.loads(out), "completed"
        except (ValueError, TypeError):
            return None, "private_worker_failed"


def probe_private(watch, *, previous=None, environ=None, clock=None):
    """Private host API; all credentials come from an approved secret store.

    Direct invocation on GitHub-hosted Actions is deliberately rejected, even
    if a secret is accidentally configured there.
    """
    env = os.environ if environ is None else environ
    clock = clock or (lambda: dt.datetime.now(c.TZ))
    if not _watch_ok(watch):
        return _status(watch, "invalid_watch")
    if not _permitted(env) or _running_in_actions(env):
        return _status(watch, "disabled")
    runtime_state = _runtime_state()
    if runtime_state != "runtime_ready":
        return _status(watch, runtime_state)
    if not c.session(clock()):
        return _status(watch, "outside_session")
    if previous is not None and (not isinstance(previous,dt.datetime) or previous.tzinfo is None):
        return _status(watch, "invalid_watch")
    if not _config(env):
        return _status(watch, "private_config_missing")
    try:
        with tempfile.TemporaryDirectory(prefix="fubon-private-") as work:
            # Only explicitly required SDK data, and minimal process config.
            childenv = {k: env[k] for k in REQUIRED}
            childenv.update({"FUBON_INTRADAY_PROBE_ALLOWED":"true",
                             "FUBON_MARKET_ONLY_KEY_CONFIRMED":"true",
                             "PYTHONPATH":str(ROOT), "HOME":work,
                             "TMPDIR":work, "LANG":"C.UTF-8"})
            payload = json.dumps({"watch":watch,"previous":previous.isoformat() if previous else None}).encode()
            result, state = _run_child([sys.executable,"-m","scripts.fubon_private_runner","--worker"],
                                       payload, childenv, work, c.MAX_SECONDS)
    except (OSError, ValueError):
        return _status(watch,"private_worker_failed")
    return _project(result, watch) if state == "completed" else _status(watch,state)


def _worker_entry():
    # Keep a dedicated result FD; suppress native SDK output before import.
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    fd = os.dup(1)
    try:
        with open(os.devnull, "wb") as null:
            os.dup2(null.fileno(), 1)
            os.dup2(null.fileno(), 2)
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            return 1
        obj = json.loads(raw)
        watch = obj["watch"]
        prev = dt.datetime.fromisoformat(obj["previous"]) if obj.get("previous") else None
        result = sdk_worker(watch, prev, os.environ)
        data = json.dumps(_project(result, watch), allow_nan=False).encode()
        os.write(fd,data)
        return 0
    except Exception:
        return 1
    finally:
        os.close(fd)


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit(2)
    raise SystemExit(_worker_entry())
