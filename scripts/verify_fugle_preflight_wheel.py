"""Verify public Fugle dependency wheel content before installing test SDK."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

MANIFEST = Path(__file__).resolve().parents[1] / "fugle-preflight-source.json"

def verify(wheel, manifest):
    data = wheel.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest["wheel_sha256"]:
        raise ValueError("Fugle wheel hash mismatch")
    with zipfile.ZipFile(wheel) as archive:
        names = [item.filename for item in archive.infolist() if not item.is_dir()]
        if len(names) != len(set(names)):
            raise ValueError("duplicate wheel entry")
        expected = manifest["git_blobs"]
        code = {n for n in names if n.startswith("fugle_marketdata/")}
        if code != set(expected):
            raise ValueError("Fugle code paths mismatch")
        for name in names:
            if name not in code:
                # The known pure-Python wheel may only have packaging metadata.
                if not name.startswith("fugle_marketdata-2.8.0.dist-info/") or ".." in name.split("/") or name.endswith((".py", ".pth", ".so")):
                    raise ValueError("unexpected wheel entry")
                continue
            content = archive.read(name)
            blob = hashlib.sha1(("blob %d\0" % len(content)).encode("ascii") + content).hexdigest()
            if blob != expected[name]:
                raise ValueError("Fugle source mismatch")
    return len(code)

if __name__ == "__main__":
    try:
        count = verify(Path(sys.argv[1]), json.loads(MANIFEST.read_text()))
    except (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile):
        print("Fugle source verification failed")
        raise SystemExit(1)
    print("Fugle upstream source blobs verified:", count)
