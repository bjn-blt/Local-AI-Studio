"""Atomic JSON snapshots with bounded retries for Windows sharing conflicts."""
import json
import os
from pathlib import Path
import tempfile
import time


def save_json(path, value, *, retry_seconds=0.75):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Serialize before opening a file; each writer owns its temporary file.
    payload = json.dumps(value, indent=2, ensure_ascii=False)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(payload)
        deadline = time.monotonic() + retry_seconds
        delay = 0.01
        while True:
            try:
                temporary.replace(path)
                return
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if (not isinstance(exc, PermissionError) and getattr(exc, 'winerror', None) not in (5, 32, 33)) or remaining <= 0:
                    raise
                time.sleep(min(delay, remaining))
                delay = min(delay * 2, 0.1)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass  # Never hide the original storage error during cleanup.
