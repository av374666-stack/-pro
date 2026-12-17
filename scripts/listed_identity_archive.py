"""Append-only, losslessly compressed observed TWSE ordinary-share identity snapshots.

A current source response only establishes identity at retrieval time. Never
backdate, infer historical membership, or let a missing day become a zero.
No holding, price, financial report, forecast, or trading state is modified.
"""
import argparse
from datetime import date, datetime
import gzip
import hashlib
import json
from pathlib import Path
import re
import tempfile

from listed_universe import SOURCE, TZ, MINIMUM_ROWS, valid_isin, fetch_reference, parse_current_universe

POLICY="observed_current_identity_only_never_backfill"
FIELDS={"code","name","isin","listed_on","market","security_type","cfi","industry"}

def canonical(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")

def validate(snapshot, now, minimum=MINIMUM_ROWS):
    if not isinstance(snapshot,dict) or snapshot.get("schema_version")!=1:
        raise ValueError("Unsupported identity snapshot")
    if (snapshot.get("source")!=SOURCE or snapshot.get("scope")!="current_listed_ordinary_identity_only"
        or snapshot.get("observation_policy")!=POLICY or snapshot.get("historical_membership_verified") is not False):
        raise ValueError("Invalid source or scope")
    digest=snapshot.get("source_sha256")
    if not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("Invalid raw source digest")
    observed=datetime.fromisoformat(snapshot["retrieved_at"])
    if observed.tzinfo is None or now.tzinfo is None or observed > now:
        raise ValueError("Future or unzoned observation")
    day=observed.astimezone(TZ).date()
    if snapshot.get("observed_date")!=day.isoformat():
        raise ValueError("Observation date mismatch")
    items=snapshot["securities"]
    if not isinstance(items,list) or len(items)<minimum or type(snapshot.get("count")) is not int or snapshot["count"]!=len(items):
        raise ValueError("Incomplete identity snapshot")
    codes=set(); isins=set()
    for s in items:
        if not isinstance(s,dict) or set(s)!=FIELDS or any(not isinstance(v,str) for v in s.values()):
            raise ValueError("Malformed identity fields")
        if (not re.fullmatch("[1-9][0-9]{3}",s["code"]) or not s["name"].strip()
            or not valid_isin(s["isin"]) or s["market"]!="TWSE" or s["security_type"]!="ordinary"
            or not re.fullmatch("ES[A-Z]{4}",s["cfi"]) or date.fromisoformat(s["listed_on"])>day
            or s["code"] in codes or s["isin"] in isins):
            raise ValueError("Invalid ordinary-share identity")
        codes.add(s["code"]); isins.add(s["isin"])
    if [s["code"] for s in items]!=sorted(codes):
        raise ValueError("Unstable identity ordering")
    if snapshot.get("normalized_sha256")!=hashlib.sha256(canonical(items)).hexdigest():
        raise ValueError("Normalized identity digest mismatch")
    return day

def observed_snapshot():
    raw,html=fetch_reference()
    # Record the completed acquisition time, not a requested historical date.
    retrieved=datetime.now(TZ)
    items=parse_current_universe(html,retrieved.date())
    snapshot={"schema_version":1,"source":SOURCE,
              "retrieved_at":retrieved.isoformat(timespec="seconds"),"observed_date":retrieved.date().isoformat(),
              "scope":"current_listed_ordinary_identity_only","observation_policy":POLICY,
              "historical_membership_verified":False,"source_sha256":hashlib.sha256(raw).hexdigest(),
              "normalized_sha256":hashlib.sha256(canonical(items)).hexdigest(),"count":len(items),"securities":items}
    validate(snapshot,datetime.now(TZ))
    return snapshot

def archive_snapshot(snapshot, root, now, minimum=MINIMUM_ROWS):
    day=validate(snapshot,now,minimum)
    observed=datetime.fromisoformat(snapshot["retrieved_at"])
    if day!=now.astimezone(TZ).date() or (now-observed).total_seconds()>6*60*60:
        raise ValueError("Stale identity observation; no backfilling")
    target=root/str(day.year)/(day.strftime("%Y%m%d")+".json.gz")
    target.parent.mkdir(parents=True,exist_ok=True)
    # Every local calendar day is append-only: first actual observation retained.
    # Existing snapshots are checked rather than replaced, even if a later page changes.
    if target.exists():
        original=json.loads(gzip.decompress(target.read_bytes()))
        if validate(original,now,minimum)!=day:
            raise ValueError("Existing archive date mismatch")
        return target,False
    plain=canonical(snapshot)
    encoded=gzip.compress(plain,compresslevel=9,mtime=0)
    if gzip.decompress(encoded)!=plain:
        raise ValueError("Compression roundtrip failed")
    with tempfile.NamedTemporaryFile(dir=target.parent,prefix=".identity-",delete=False) as tmp:
        temporary=Path(tmp.name)
        tmp.write(encoded)
        tmp.flush()
    try:
        try:
            target.hardlink_to(temporary)
        except FileExistsError:
            original=json.loads(gzip.decompress(target.read_bytes()))
            if validate(original,now,minimum)!=day:
                raise ValueError("Existing archive date mismatch")
            return target,False
    finally:
        temporary.unlink(missing_ok=True)
    replay=json.loads(gzip.decompress(target.read_bytes()))
    if replay!=snapshot or validate(replay,now,minimum)!=day:
        raise ValueError("Archive roundtrip failed")
    return target,True

def self_test():
    item={"code":"2330","name":"Example","isin":"TW0002330008","listed_on":"1994-09-05",
          "market":"TWSE","security_type":"ordinary","cfi":"ESVUFR","industry":"example"}
    now=datetime.fromisoformat("2026-12-17T14:00:00+08:00")
    snapshot={"schema_version":1,"source":SOURCE,"scope":"current_listed_ordinary_identity_only",
              "observation_policy":POLICY,"historical_membership_verified":False,
              "retrieved_at":"2026-12-17T13:00:00+08:00","observed_date":"2026-12-17",
              "source_sha256":"a"*64,"count":1,"securities":[item],
              "normalized_sha256":hashlib.sha256(canonical([item])).hexdigest()}
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        p,created=archive_snapshot(snapshot,root,now,1)
        assert created and p.name=="20261217.json.gz" and json.loads(gzip.decompress(p.read_bytes()))==snapshot
        saved=p.read_bytes()
        later=dict(snapshot,retrieved_at="2026-12-17T13:30:00+08:00",source_sha256="b"*64)
        assert archive_snapshot(later,root,now,1)==(p,False) and saved==p.read_bytes()
        for bad in (dict(snapshot,observed_date="2026-12-16"),dict(snapshot,retrieved_at="2026-12-17T15:00:00+08:00"),
                    dict(snapshot,normalized_sha256="c"*64),dict(snapshot,historical_membership_verified=True),
                    dict(snapshot,observed_date="2026-12-16",retrieved_at="2026-12-16T13:00:00+08:00")):
            try: archive_snapshot(bad,root,now,1)
            except ValueError: pass
            else: raise AssertionError("Unverified snapshot accepted")
        assert list(root.rglob("*.json.gz"))==[p]
        p.write_bytes(b"invalid")
        try: archive_snapshot(snapshot,root,now,1)
        except (OSError,ValueError): pass
        else: raise AssertionError("Corrupt existing snapshot overwritten")
        assert p.read_bytes()==b"invalid"
    print("Observed identity scope, no backfill, append-only, digest and gzip round-trip tests passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--capture",type=Path)
    p.add_argument("--input",type=Path)
    p.add_argument("--archive",type=Path)
    a=p.parse_args()
    if a.self_test:
        self_test();return
    if a.capture and not a.input and not a.archive:
        snapshot=observed_snapshot()
        a.capture.write_bytes(canonical(snapshot))
        print(json.dumps({k:v for k,v in snapshot.items() if k!="securities"},ensure_ascii=False))
    elif a.input and a.archive and not a.capture:
        snapshot=json.loads(a.input.read_bytes())
        target,created=archive_snapshot(snapshot,a.archive,datetime.now(TZ))
        archived=json.loads(gzip.decompress(target.read_bytes()))
        print(json.dumps({"path":str(target),"created":created,"observed_count":snapshot["count"],"archived_count":archived["count"],
                          "archive_sha256":hashlib.sha256(target.read_bytes()).hexdigest(),
                          "historical_membership_verified":False},ensure_ascii=False))
    else:
        p.error("Use --self-test, --capture, or --input with --archive")
if __name__=="__main__":
    main()
