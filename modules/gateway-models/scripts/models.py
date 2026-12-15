"""Download the locked offline embedding snapshot. Python 3.12, stdlib only."""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

MODULE = Path(__file__).resolve().parents[1]
LOCK = json.loads((MODULE / "models.lock").read_text())
DEST = MODULE.parents[1] / "models" / LOCK["revision"]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(destination, *, check=False):
    base = f"https://huggingface.co/{LOCK['model']}/resolve/{LOCK['revision']}"
    for name, expected in LOCK["sha256"].items():
        target = destination / name
        if target.is_file() and digest(target) == expected:
            continue
        if check:
            raise ValueError(f"Missing or invalid file: {name}")
        print(f"Fetching {name}", flush=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            tmp = Path(folder) / "download"
            with urlopen(f"{base}/{name}", timeout=120) as response, tmp.open("wb") as out:
                shutil.copyfileobj(response, out)
            if digest(tmp) != expected:
                raise ValueError(f"SHA-256 mismatch: {name}")
            tmp.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify only, offline")
    try:
        prepare(DEST, check=parser.parse_args().check)
    except (OSError, URLError, ValueError) as exc:
        sys.exit(f"Model verification failed ({type(exc).__name__}). Check disk and network, then retry.")
    print(f"Verified {LOCK['model']} @ {LOCK['revision']}")
