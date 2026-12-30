"""Queue imports must not create folders, open databases or start services."""
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/automation'))
import queue_server


class QueueInitializationTests(unittest.TestCase):
    def test_fresh_queue_import_has_no_storage_or_process_side_effects(self):
        script = """
import pathlib, sqlite3, subprocess, sys
from unittest import mock
sys.path.insert(0, sys.argv[1])
def forbidden(*args, **kwargs):
    raise AssertionError('Import attempted a storage or process mutation')
with mock.patch.object(pathlib.Path, 'mkdir', forbidden), \\
     mock.patch.object(sqlite3, 'connect', forbidden), \\
     mock.patch.object(subprocess, 'Popen', forbidden):
    import queue_server
print('Queue import remained read-only')
"""
        result = subprocess.run([sys.executable, '-B', '-c', script, str(ROOT/'scripts/automation')],
            capture_output=True, text=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('remained read-only', result.stdout)

    def test_explicit_initialization_is_idempotent_and_preserves_rows(self):
        with temporary_directory() as directory:
            base = Path(directory)
            with mock.patch.object(queue_server, 'STATE', base/'state'), \
                 mock.patch.object(queue_server, 'LOGS', base/'logs'):
                queue_server.initialize_database()
                with queue_server.database() as con:
                    con.execute('INSERT INTO jobs (id,kind,input,status,created) VALUES (?,?,?,?,?)',
                        ('fixture', 'text', '{}', 'completed', 'fixture'))
                queue_server.initialize_database()
                with queue_server.database() as con:
                    self.assertEqual(con.execute('SELECT id,status FROM jobs').fetchall()[0][:],
                        ('fixture', 'completed'))
                    self.assertEqual(con.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
                self.assertTrue((base/'logs').is_dir())


if __name__ == '__main__':
    unittest.main()
