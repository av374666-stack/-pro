"""Temporary metadata-only resolver for the initial lock discovery."""
import json
import re
from pathlib import Path
import sys
from urllib.parse import urlparse

ALLOWED = {"fubon-neo", "fugle-marketdata", "requests", "websocket-client",
           "pyee", "orjson", "certifi", "charset-normalizer", "idna",
           "urllib3", "typing-extensions"}
PINNED = {
    "fubon-neo": ("2.5.0", {"eba2b632b0c963d806b77dc06b4996fd4478435a7f61cc4c2dbd0fb1daa0c4c6",
                           "43b0a4400df24553ae10a91fbd9eccaac428ddfad5487ef02257a012f68b788e"}),
    "fugle-marketdata": ("2.8.0", {"6cc8765fe1bfc34e62ebb7f9b59840583f23a12a243b283a17fba80994e81a9d"})
}
report = json.loads(Path(sys.argv[1]).read_text())
lock = {}
for entry in report["install"]:
    meta = entry["metadata"]
    name = re.sub(r"[-_.]+", "-", meta["name"]).lower()
    version = meta["version"]
    info = entry["download_info"]
    url = urlparse(info["url"])
    sha = info["archive_info"]["hashes"]["sha256"]
    if (name not in ALLOWED or name in lock or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version)
        or url.scheme != "https" or url.hostname != "files.pythonhosted.org"
        or url.username or url.password or not url.path.endswith(".whl")
        or not re.fullmatch(r"[0-9a-f]{64}", sha)):
        raise SystemExit("Unexpected dependency metadata")
    if name in PINNED and (version != PINNED[name][0] or sha not in PINNED[name][1]):
        raise SystemExit("Pinned public wheel mismatch")
    lock[name] = f"{name}=={version} --hash=sha256:{sha}"
if set(lock) != ALLOWED:
    raise SystemExit("Unexpected dependency list")
for name in sorted(lock):
    print("LOCK", lock[name])
Path(sys.argv[2]).write_text("\n".join(lock[n] for n in sorted(lock))+"\n")
