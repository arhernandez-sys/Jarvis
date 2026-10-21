"""Download the Kokoro TTS model files into models/kokoro and verify their checksums.

Run with:  uv run python scripts/download_models.py
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

DEST = Path(__file__).resolve().parent.parent / "models" / "kokoro"
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
# SHA-256 digests published on the GitHub release (model-files-v1.1).
FILES = {
    "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = DEST / name
        if target.exists() and sha256(target) == digest:
            print(f"ok      {name}")
            continue
        print(f"fetch   {name} ...", flush=True)
        tmp = target.with_suffix(target.suffix + ".part")
        urllib.request.urlretrieve(f"{BASE}/{name}", tmp)
        actual = sha256(tmp)
        if actual != digest:
            tmp.unlink()
            print(f"FAILED  {name}: checksum mismatch ({actual}); file discarded")
            return 1
        tmp.replace(target)
        print(f"ok      {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
