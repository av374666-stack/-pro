"""Read-only release gate: a PR tests its merge candidate and current public code.

A bot's data-only commits can legitimately be ahead of the deployed app. Never
pretend that an unpublished revision is live. Any intervening code change,
nonancestor revision, truncated comparison, or ambiguous reference fails closed.
"""
import argparse
import json
import os
import re
import sys
import time
from urllib.request import Request, urlopen

SHA = re.compile(r"^[0-9a-f]{40}$")
HASH = re.compile(r"^[0-9a-f]{64}$")
REPOSITORY = "av374666-stack/-pro"
PUBLIC = "https://av374666-stack.github.io/-pro/release-version.json"
MAX_BYTES = 8_000_000

def manifest_sha(manifest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("sha"), str) or not SHA.fullmatch(manifest["sha"]):
        raise ValueError("Malformed public revision")
    if not isinstance(manifest.get("index_sha256"), str) or not HASH.fullmatch(manifest["index_sha256"]):
        raise ValueError("Malformed public homepage checksum")
    return manifest["sha"]

def allowed_data_path(path):
    return isinstance(path, str) and path.startswith("data/") and all(
        x not in ("", ".", "..") for x in path.split("/")
    )

def checked_public_base(manifest, base, comparison=None):
    live = manifest_sha(manifest)
    if not isinstance(base, str) or not SHA.fullmatch(base):
        raise ValueError("Malformed PR base")
    if live == base:
        return live
    if not isinstance(comparison, dict) or comparison.get("status") != "ahead":
        raise ValueError("Public revision is not an ancestor of PR base")
    if comparison.get("base_commit", {}).get("sha") != live or comparison.get("merge_base_commit", {}).get("sha") != live:
        raise ValueError("Comparison ancestry mismatch")
    files = comparison.get("files")
    if not isinstance(files, list) or not 0 < len(files) < 300:
        raise ValueError("Empty or potentially truncated file comparison")
    for f in files:
        if not isinstance(f, dict) or not allowed_data_path(f.get("filename")):
            raise ValueError("Unpublished application code differs from PR base")
        if "previous_filename" in f and not allowed_data_path(f["previous_filename"]):
            raise ValueError("Rename crosses application/data boundary")
    return live

def read_json(url, headers=None):
    # No token for public Pages; GitHub token only for its fixed API URL.
    for attempt in range(3):
        try:
            req = Request(url, headers={"Cache-Control":"no-cache", **(headers or {})})
            with urlopen(req, timeout=25) as response:
                if response.geturl() != url:
                    raise ValueError("Unexpected release evidence redirect")
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise ValueError("Oversized evidence response")
                return json.loads(data)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3*(attempt+1))

def current_public():
    return read_json(PUBLIC)

def check(base, token):
    manifest = current_public()
    live = manifest_sha(manifest)
    if live == base:
        return live
    if not SHA.fullmatch(base) or not token:
        raise ValueError("Missing authenticated comparison prerequisites")
    url = f"https://api.github.com/repos/{REPOSITORY}/compare/{live}...{base}"
    comparison = read_json(url, {"Authorization": "Bearer "+token, "Accept":"application/vnd.github+json"})
    return checked_public_base(manifest, base, comparison)

def self_test():
    live, base = "a"*40, "b"*40
    m = {"sha":live, "index_sha256":"c"*64}
    def compare(files, status="ahead", merge=live):
        return {"status":status, "base_commit":{"sha":live}, "merge_base_commit":{"sha":merge}, "files":files}
    assert checked_public_base(m, live) == live
    good = [{"filename":"data/indices.json"},{"filename":"data/backtest/raw/twse/20261216.json"}]
    assert checked_public_base(m, base, compare(good)) == live
    failures = [compare([{"filename":"index.html"}]), compare(good,"diverged"),
                compare(good,merge=base), compare([]), compare(good*150),
                compare([{"filename":"data/quotes.json","previous_filename":"scripts/quote.js"}]),
                compare([{"filename":"data/../index.html"}])]
    for bad in failures:
        try:
            checked_public_base(m,base,bad)
        except ValueError:
            pass
        else:
            raise AssertionError("Unsafe public revision accepted")
    print("Release ancestry/data-only gate tests passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--base")
    p.add_argument("--public-sha",action="store_true")
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test()
    elif a.public_sha:
        print(manifest_sha(current_public()))
    elif a.base:
        print(check(a.base,os.environ.get("GH_TOKEN","")))
    else:
        p.error("select a mode")
if __name__ == "__main__":
    main()
