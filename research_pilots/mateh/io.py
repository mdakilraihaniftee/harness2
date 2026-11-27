"""Content addressing and private, non-overwriting research storage."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path


def digest(value) -> str:
    data = (
        value
        if isinstance(value, bytes)
        else json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
        ).encode()
    )
    return hashlib.sha256(data).hexdigest()


def save(path: Path, value, *, exclusive: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, indent=2, sort_keys=True, default=str)
        f.write("\n")


def load(path: Path):
    return json.loads(path.read_text())


def files(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    result = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"symlink in frozen input: {p.name}")
        if p.is_file():
            result[p.relative_to(root).as_posix()] = digest(p.read_bytes())
    return result


def redact(text: str) -> str:
    text = re.sub(
        r"(?i)(bearer\s+|(?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+",
        r"\1<REDACTED>",
        text,
    )
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "<EMAIL>", text, flags=re.I)
    text = re.sub(r"/home/[^/\s]+", "$USER_HOME", text)
    text = re.sub(r"\b(?:sk-|AIza)[A-Za-z0-9_-]{12,}\b", "<SECRET>", text)
    return text
