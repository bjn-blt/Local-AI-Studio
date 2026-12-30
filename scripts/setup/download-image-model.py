"""Download the explicitly approved, immutable SDXL-Lightning artifact."""
import datetime
import hashlib
import json
from pathlib import Path
import shutil

from huggingface_hub import hf_hub_download, hf_hub_url, get_hf_file_metadata

ROOT = Path(r"C:\AI")
REPO = "ByteDance/SDXL-Lightning"
REVISION = "c9a24f48e1c025556787b0c58dd67a091ece2e44"
NAME = "sdxl_lightning_4step.safetensors"
SIZE = 6938040682
SHA256 = "e0d996ee0013e79d9d3561f50fcafb9a17e3ff07b780358e3b66d67932c4d490"
TARGET = ROOT / "models/image/checkpoints"
TARGET.mkdir(parents=True, exist_ok=True)
url = hf_hub_url(REPO, NAME, revision=REVISION)
metadata = get_hf_file_metadata(url, token=False)
assert metadata.size == SIZE, f"Unexpected size: {metadata.size}"
assert metadata.etag.strip('"') == SHA256, f"Unexpected ETag: {metadata.etag}"
assert metadata.commit_hash == REVISION, "Revision mismatch"
assert SIZE < 10_000_000_000
assert shutil.disk_usage(ROOT).free > 75 * 1024**3 + SIZE, "Disk reserve would be violated"
print(f"Downloading approved {REPO}@{REVISION}/{NAME}: {SIZE:,} bytes", flush=True)
path = Path(hf_hub_download(REPO, NAME, revision=REVISION, token=False, local_dir=str(TARGET)))
assert path.stat().st_size == SIZE
digest = hashlib.sha256()
with path.open("rb") as stream:
    for block in iter(lambda: stream.read(16 * 1024**2), b""):
        digest.update(block)
assert digest.hexdigest() == SHA256, "Downloaded model checksum failed"
receipt = {"completed_at":datetime.datetime.now().astimezone().isoformat(),"repo":REPO,
    "revision":REVISION,"filename":NAME,"bytes":SIZE,"sha256":SHA256,"path":str(path),
    "license":"CreativeML Open RAIL++-M", "license_approval":"User explicitly approved in chat on 2026-10-20",
    "metadata_checked":True,"sha256_verified":True}
(ROOT / "reports/sdxl-lightning-install.json").write_text(json.dumps(receipt,indent=2),encoding="utf-8")
print(json.dumps(receipt,indent=2),flush=True)
