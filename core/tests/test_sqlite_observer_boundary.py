"""Observer filesystem boundary: real SQLite writers, no external write fence."""
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from ruby.runtime_status import open_readonly
from observer_probe import CONFINEMENT_ONLY_ON_DARWIN, DARWIN


def fingerprint(root):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()}


class ObserverBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / 'ruby.db'
        self.writer = sqlite3.connect(self.path)
        self.writer.execute('PRAGMA journal_mode=WAL')
        self.writer.execute('CREATE TABLE marker(id INTEGER PRIMARY KEY, value, payload)')
        self.writer.commit()
        self.writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.writer.execute("INSERT INTO marker VALUES (7, 'current', ?)", (b'\x00\xff',))
        self.writer.commit()

    def tearDown(self):
        self.writer.close()
        self.tmp.cleanup()

    def test_last_writer_close_between_stat_and_open_cannot_create_sidecars(self):
        shm = str(self.path) + '-shm'
        original = Path.is_file
        closed = []
        def exists(p):
            result = original(p)
            if str(p) == shm and result and not closed:
                # Guard first: fingerprint() calls is_file() again, and Apple's
                # SQLite keeps the closed writer's sidecars on disk.
                closed.append(None)
                self.writer.close()
                closed[0] = fingerprint(self.root)
            return result
        conn = None
        with patch.object(Path, 'is_file', exists):
            try:
                conn = open_readonly(self.path)
            except sqlite3.OperationalError:
                pass  # truthful unavailable is allowed, observer writes are not
        try:
            self.assertEqual(len(closed), 1, 'writer-close interleaving must execute')
            self.assertEqual(fingerprint(self.root), closed[0])
        finally:
            if conn is not None:
                conn.close()
        self.assertEqual(fingerprint(self.root), closed[0])

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_stable_wal_reads_uncheckpointed_commit_and_pins_snapshot(self):
        before = fingerprint(self.root)
        conn = open_readonly(self.path)
        assert conn is not None
        try:
            self.assertEqual(tuple(conn.execute('SELECT * FROM marker').fetchone()), (7, 'current', b'\x00\xff'))
            self.assertEqual(fingerprint(self.root), before)
            self.writer.execute("UPDATE marker SET value='new' WHERE id=7")
            self.writer.commit()
            after_write = fingerprint(self.root)
            self.assertEqual(conn.execute('SELECT value FROM marker').fetchone()[0], 'current')
            self.assertEqual(fingerprint(self.root), after_write)
        finally:
            conn.close()
        self.assertEqual(fingerprint(self.root), after_write)
        conn = open_readonly(self.path)
        assert conn is not None
        try:
            self.assertEqual(conn.execute('SELECT value FROM marker').fetchone()[0], 'new')
        finally:
            conn.close()

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_last_writer_close_after_reader_open_does_not_change_snapshot(self):
        conn = open_readonly(self.path)
        assert conn is not None
        try:
            self.writer.close()
            before = fingerprint(self.root)
            self.assertEqual(conn.execute('SELECT value FROM marker').fetchone()[0], 'current')
            self.assertEqual(fingerprint(self.root), before)
        finally:
            conn.close()
        self.assertEqual(fingerprint(self.root), before)

    def test_closed_wal_without_shm_is_unavailable_and_unchanged(self):
        self.writer.close()
        # Apple's SQLite may persist empty sidecars even after the last close.
        # Build the unsupported missing-SHM fixture only AFTER every writer closed;
        # never discard committed WAL data or unlink an active writer's sidecar.
        wal = Path(str(self.path) + '-wal')
        shm = Path(str(self.path) + '-shm')
        if wal.exists():
            self.assertEqual(wal.stat().st_size, 0)
            wal.unlink()
        if shm.exists():
            shm.unlink()
        before = fingerprint(self.root)
        self.assertNotIn('ruby.db-shm', before)
        with self.assertRaises(sqlite3.OperationalError):
            open_readonly(self.path)
        self.assertEqual(fingerprint(self.root), before)

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_rollback_journal_reads_and_denies_all_sql_writes(self):
        self.writer.close()
        db = self.root / 'rollback.db'
        writer = sqlite3.connect(db)
        writer.execute('CREATE TABLE sample(n)')
        writer.execute('INSERT INTO sample VALUES (42)')
        writer.commit()
        before = fingerprint(self.root)
        conn = None
        try:  # the writer is closed even if the open fails, so teardown can remove the file on Windows
            conn = open_readonly(db)
            assert conn is not None
            self.assertEqual(conn.execute('SELECT n FROM sample').fetchone()[0], 42)
            for sql in ['CREATE TABLE forbidden(n)', 'UPDATE sample SET n=0', 'PRAGMA journal_mode=WAL',
                        "ATTACH DATABASE ':memory:' AS other", 'VACUUM', 'PRAGMA query_only=OFF']:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    conn.execute(sql)
            self.assertEqual(fingerprint(self.root), before)
        finally:
            if conn is not None:
                conn.close()
            writer.close()
        self.assertEqual(fingerprint(self.root), before)

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_typed_rows_names_rowids_and_schema_metadata_are_preserved(self):
        before = fingerprint(self.root)
        conn = open_readonly(self.path)
        assert conn is not None
        try:
            self.assertEqual(tuple(conn.execute('SELECT rowid, value, payload FROM marker').fetchone()), (7, 'current', b'\x00\xff'))
            self.assertEqual(tuple(conn.execute('SELECT :text, :blob, :number, :nothing',
                             {'text': 'a\x00b', 'blob': b'\x00\xff', 'number': 1.5, 'nothing': None}).fetchone()),
                             ('a\x00b', b'\x00\xff', 1.5, None))
            self.assertEqual([r[1] for r in conn.execute('PRAGMA table_info(marker)')], ['id', 'value', 'payload'])
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 0)
        finally:
            conn.close()
        self.assertEqual(fingerprint(self.root), before)

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_query_instruction_and_output_limits_fail_closed(self):
        before = fingerprint(self.root)
        for sql in ["SELECT zeroblob(10000000)",
                    "WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n) SELECT sum(x) FROM n"]:
            conn = open_readonly(self.path)
            assert conn is not None
            try:
                with self.assertRaises(sqlite3.Error):
                    conn.execute(sql)
            finally:
                conn.close()
            self.assertEqual(fingerprint(self.root), before)

    @unittest.skipUnless(DARWIN, CONFINEMENT_ONLY_ON_DARWIN)
    def test_worker_lifetime_is_bounded_and_close_reaps_it(self):
        import time
        before = fingerprint(self.root)
        conn = open_readonly(self.path)
        assert conn is not None
        time.sleep(5.2)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute('SELECT 1')
        finally:
            conn.close()
        self.assertEqual(fingerprint(self.root), before)

    def test_missing_and_corrupt_are_not_created_or_repaired(self):
        missing = self.root / 'missing.db'
        before = fingerprint(self.root)
        self.assertIsNone(open_readonly(missing))
        self.assertEqual(fingerprint(self.root), before)
        corrupt = self.root / 'corrupt.db'
        corrupt.write_bytes(b'not a database')
        before = fingerprint(self.root)
        with self.assertRaises(sqlite3.DatabaseError):
            open_readonly(corrupt)
        self.assertEqual(fingerprint(self.root), before)


if __name__ == '__main__':
    unittest.main()
