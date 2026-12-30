"""Resume only explicitly approved, pinned music/video artifacts; verify every hash."""
import datetime
import hashlib
import json
from pathlib import Path
import shutil
from huggingface_hub import get_hf_file_metadata, hf_hub_download, hf_hub_url

ROOT = Path(r"C:\AI")
manifest = json.loads((ROOT / "configs/advanced-model-downloads.json").read_text(encoding="utf-8-sig"))
assert manifest["approval_status"].startswith("User explicitly approved")
assert shutil.disk_usage(ROOT).free - manifest["combined_bytes"] > 75 * 1024**3

def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024**2), b""):
            result.update(chunk)
    return result.hexdigest()

for modality in ("video", "music"):
    receipt = ROOT / f"reports/{modality}-model-install.json"
    result = json.loads(receipt.read_text(encoding="utf-8")) if receipt.exists() else {
        "started": datetime.datetime.now().astimezone().isoformat(),
        "approval": manifest["approval_status"], "files": [], "verified": False,
        "expected_bytes": manifest[modality]["total_bytes"], "inferenceTested": False}
    try:
        for spec in manifest[modality]["files"]:
            target = ROOT / spec["target"]
            assert target.resolve().is_relative_to((ROOT / "models" / modality).resolve())
            assert spec["bytes"] < 10_000_000_000
            if target.exists():
                assert target.stat().st_size == spec["bytes"] and digest(target) == spec["sha256"], f"Existing file mismatch: {target}"
                print(f"Existing verified: {target}", flush=True)
            else:
                url = hf_hub_url(spec["repo"], spec["file"], revision=spec["revision"])
                meta = get_hf_file_metadata(url, token=False)
                assert (meta.size, meta.commit_hash, meta.etag) == (spec["bytes"], spec["revision"], spec["sha256"]), "Pinned metadata mismatch"
                target.parent.mkdir(parents=True, exist_ok=True)
                print(f"Downloading {modality}: {spec['file']} ({spec['bytes']} bytes)", flush=True)
                # Match the repository subfolder in a staging tree, then move on the same volume.
                staged = Path(hf_hub_download(spec["repo"], spec["file"], revision=spec["revision"], token=False,
                    local_dir=ROOT / "downloads" / f"{modality}-models"))
                assert staged.stat().st_size == spec["bytes"] and digest(staged) == spec["sha256"], "Downloaded checksum mismatch"
                staged.rename(target)
            entry = {**spec, "path": str(target), "verified": True}
            if not any(item["target"] == spec["target"] for item in result["files"]):
                result["files"].append(entry)
            result.pop("error", None)
            receipt.write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(f"Verified {target.name}", flush=True)
        result["verified"] = True
    except Exception as exc:
        result["error"] = str(exc)
        raise
    finally:
        result["updated"] = datetime.datetime.now().astimezone().isoformat()
        receipt.write_text(json.dumps(result, indent=2), encoding="utf-8")
