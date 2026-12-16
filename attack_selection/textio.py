"""Read a text file that may be stored gzipped.

Large files in this repo (step stores, prediction files) are committed as ``<name>.gz``.
``open_text("x.jsonl")`` opens ``x.jsonl`` if it exists and ``x.jsonl.gz`` otherwise, so
callers always use the plain name.
"""

from __future__ import annotations

import gzip
import os


def exists(path: str) -> bool:
    return os.path.exists(path) or os.path.exists(path + ".gz")


def open_text(path: str):
    if not os.path.exists(path) and os.path.exists(path + ".gz"):
        return gzip.open(path + ".gz", "rt", encoding="utf-8")
    return open(path, encoding="utf-8")
