"""Which file a result is about, and whether a new result file can be written.

    file_record.describe(path) -> {"name": "clip_r002.step", "sha256": "...", "bytes": 48213}

Every report a tool writes about one input file carries this under `input_file`, so that releases.py
can tell later whether the delivered file is the one that was checked. The same hash means the same
file. A different hash means only that it is not the same file: exporting an unchanged shape again
can change it, because a STEP holds the time it was written.

Python standard library only: the tools that run inside `cad run` import it too.
"""

import hashlib
from pathlib import Path

BLOCK = 1 << 20


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def describe(path):
    path = Path(path)
    return {"name": path.name, "sha256": sha256(path), "bytes": path.stat().st_size}


def new_file_problem(path):
    """Why a new file cannot be written at `path`, or None. Asked before the work, not after it."""
    path = Path(path)
    if path.exists():
        return (f"{path} already exists and still holds the earlier result; nothing was measured. "
                f"Give another file name")
    if not path.parent.is_dir():
        return f"the folder {path.parent} does not exist; nothing was measured. Make it, or give another file name"
    return None
