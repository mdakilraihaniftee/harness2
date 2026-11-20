"""Verify a pinned HF snapshot: every LFS file's SHA-256 must match the hub's metadata.

Run with the serving env: ``python -I verify_download.py REPO REVISION DIR``.  Writes
``DIR/.harness2_verified.json`` on success.  Stdlib only (urllib + hashlib).
"""

import hashlib
import json
import sys
import urllib.request
from pathlib import Path


def main() -> int:
    repo, revision, dest = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    url = f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true"
    with urllib.request.urlopen(url, timeout=60) as r:
        meta = json.load(r)
    if meta.get("sha") != revision:
        print(f"FAIL: hub resolved revision {meta.get('sha')} != pinned {revision}")
        return 1
    checked, bad = 0, []
    for sib in meta.get("siblings", []):
        lfs = sib.get("lfs") or {}
        path = dest / sib["rfilename"]
        if not lfs:
            if not path.is_file():
                bad.append(f"missing {sib['rfilename']}")
            continue
        if not path.is_file() or path.stat().st_size != lfs.get("size"):
            bad.append(f"size mismatch/missing {sib['rfilename']}")
            continue
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 24), b""):
                h.update(chunk)
        if h.hexdigest() != lfs.get("sha256"):
            bad.append(f"sha256 mismatch {sib['rfilename']}")
        checked += 1
    if bad:
        print("FAIL:", *bad, sep="\n  ")
        return 1
    (dest / ".harness2_verified.json").write_text(
        json.dumps({"repo": repo, "revision": revision, "lfs_files_sha256_verified": checked}) + "\n"
    )
    print(f"VERIFIED {repo}@{revision}: {checked} LFS files sha256 OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
