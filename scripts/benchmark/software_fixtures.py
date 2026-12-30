"""Disposable software-test storage independent of a workstation installation."""
import os
from pathlib import Path
import tempfile

SOURCE_ROOT = Path(__file__).resolve().parents[2]
TEST_CACHE = SOURCE_ROOT/'cache/testing'


def temporary_directory(*args, **kwargs):
    """Keep fixtures local and canonical on Windows and POSIX filesystems."""
    TEST_CACHE.mkdir(parents=True, exist_ok=True)
    kwargs.setdefault('dir', TEST_CACHE)
    return tempfile.TemporaryDirectory(*args, **kwargs)


def rewrite_fixture(path, data):
    """Simulate a later edit even when both writes land in one filesystem tick."""
    before = path.stat()
    path.write_bytes(data)
    if path.stat().st_mtime_ns == before.st_mtime_ns:
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
