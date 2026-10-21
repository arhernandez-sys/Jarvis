"""Download Jarvis's model files into models/ and verify their checksums.

Run with:  uv run python scripts/download_models.py
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "models"

# (subdirectory, base URL, {file: sha256})
SOURCES = [
    (
        # Kokoro TTS. Digests are the ones published on the GitHub release.
        "kokoro",
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1",
        {
            "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
            "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
        },
    ),
    (
        # openWakeWord feature models + "hey jarvis". This release publishes no digests, so
        # these were recorded on first download (2026-10-21) to detect any later change.
        # Pretrained wake-word models are CC BY-NC-SA 4.0: personal/non-commercial use only.
        "openwakeword",
        "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1",
        {
            "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
            "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
            "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
        },
    ),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    for subdir, base, files in SOURCES:
        dest = MODELS / subdir
        dest.mkdir(parents=True, exist_ok=True)
        for name, digest in files.items():
            target = dest / name
            if target.exists() and sha256(target) == digest:
                print(f"ok      {subdir}/{name}")
                continue
            print(f"fetch   {subdir}/{name} ...", flush=True)
            tmp = target.with_suffix(target.suffix + ".part")
            urllib.request.urlretrieve(f"{base}/{name}", tmp)
            actual = sha256(tmp)
            if actual != digest:
                tmp.unlink()
                print(f"FAILED  {subdir}/{name}: checksum mismatch ({actual}); file discarded")
                return 1
            tmp.replace(target)
            print(f"ok      {subdir}/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
