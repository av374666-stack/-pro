"""Lossless current TWSE normalized projection for mobile; never rewrites the source archive."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import tempfile

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")

def project(raw):
    source=json.loads(raw)
    rows=source.get("normalized") if isinstance(source,dict) else None
    if not isinstance(rows,list):
        raise ValueError("Missing normalized financial rows")
    listed=[row for row in rows if isinstance(row,dict) and isinstance(row.get("market"),str) and row["market"].upper()=="TWSE"]
    if not listed:
        raise ValueError("No current TWSE normalized financial rows")
    # Preserve every field, row, and original order, including conflicting rows.
    # The downstream duplicate gate, not the projection, decides eligibility.
    encoded=canonical(listed)
    digest=hashlib.sha256(encoded).hexdigest()
    result={"schema_version":1,"scope":"current_twse_normalized_projection_only",
            "source_sha256":hashlib.sha256(raw).hexdigest(),
            "normalized_sha256":digest,"source_normalized_count":len(rows),
            "listed_count":len(listed),"excluded_count":len(rows)-len(listed),
            "normalized":listed}
    restored=json.loads(canonical(result))
    if len(restored["normalized"])!=len(listed) or canonical(restored["normalized"])!=encoded:
        raise ValueError("Projection field/record integrity failure")
    return result

def write_projection(source,destination):
    if source.resolve()==destination.resolve():
        raise ValueError("Refusing to overwrite the financial archive")
    raw=source.read_bytes()
    projected=project(raw)
    payload=canonical(projected)
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=destination.name+".",suffix=".tmp",dir=destination.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(payload)
        if Path(tmp).read_bytes()!=payload or hashlib.sha256(source.read_bytes()).hexdigest()!=projected["source_sha256"]:
            raise ValueError("Source or projection changed during write")
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return {k:v for k,v in projected.items() if k!="normalized"}|{"source_bytes":len(raw),"projection_bytes":len(payload)}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(write_projection(args.source,args.output),ensure_ascii=False))
