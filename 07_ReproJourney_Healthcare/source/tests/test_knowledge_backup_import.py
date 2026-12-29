"""Encoding/streaming behaviour of db/seeds/knowledge_chunks_transfer.py (no database needed).

The team's backup is UTF-16 LE with a BOM; older exports are UTF-8. A fake
psycopg connection records exactly what would be sent to COPY.
"""
from __future__ import annotations

import contextlib
import csv
import gzip
import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "knowledge_chunks_transfer", ROOT / "db" / "seeds" / "knowledge_chunks_transfer.py"
)
transfer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transfer)

# Different column order than COLUMNS (as the real backup has), multi-line quoted
# cell, commas, CJK and a non-BMP character (surrogate pair in UTF-16).
HEADER = ["chunk_id", "source_doc", "section", "page", "content", "token_count",
          "metadata", "created_at", "updated_at", "embedding"]
ROWS = [
    ["doc_0", "Guide.md", "Intro", "1", 'Line one,\n"quoted" line two\r\nline three', "12",
     '{"k": "v"}', "2026-01-01 00:00:00+00", "2026-01-01 00:00:00+00", "[0.1,0.2,0.3]"],
    ["doc_1", "指南.md", "第二节", "", "孕期检查 🤰 and more, text", "7",
     "{}", "2026-01-01 00:00:00+00", "2026-01-01 00:00:00+00", "[0.4,0.5,0.6]"],
]


def csv_text(header=HEADER, rows=ROWS) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue()


def encode(text: str, kind: str) -> bytes:
    if kind == "utf16le":
        return b"\xff\xfe" + text.encode("utf-16-le")
    if kind == "utf16be":
        return b"\xfe\xff" + text.encode("utf-16-be")
    if kind == "utf8bom":
        return b"\xef\xbb\xbf" + text.encode("utf-8")
    return text.encode("utf-8")


class FakeCopy:
    def __init__(self, sink, fail_after=None):
        self.sink, self.fail_after = sink, fail_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def write(self, data):
        assert isinstance(data, bytes)
        self.sink.append(data)
        if self.fail_after is not None and len(self.sink) >= self.fail_after:
            raise RuntimeError("simulated COPY failure")


class FakeCursor:
    def __init__(self, conn):
        self.conn, self._result = conn, None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if "COUNT(*)" in s and "GROUP BY" not in s:
            self._result = [(self.conn.existing_rows,)] if not self.conn.copied else [(2,)]
        elif "format_type" in s:
            self._result = [(self.conn.embedding_type,)]
        else:
            self._result = [(768, 2)]

    def fetchone(self):
        return self._result[0]

    def fetchall(self):
        return self._result

    def copy(self, sql):
        self.conn.copy_sql = " ".join(sql.split())
        self.conn.copied = True
        return FakeCopy(self.conn.sink, self.conn.fail_after)


class FakeConn:
    def __init__(self, existing_rows=0, embedding_type="vector(768)", fail_after=None):
        self.existing_rows, self.embedding_type = existing_rows, embedding_type
        self.fail_after, self.sink = fail_after, []
        self.copy_sql, self.copied = None, False
        self.committed = self.rolled_back = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False

    def cursor(self):
        return FakeCursor(self)


class EncodingDetectionTests(unittest.TestCase):
    def _detect(self, raw: bytes, gz=False) -> str:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ("b.csv.gz" if gz else "b.csv")
            if gz:
                with gzip.open(path, "wb") as f:
                    f.write(raw)
            else:
                path.write_bytes(raw)
            return transfer.detect_encoding(path)

    def test_boms(self):
        self.assertEqual(self._detect(encode("a,b\n", "utf16le")), "utf-16")
        self.assertEqual(self._detect(encode("a,b\n", "utf16be")), "utf-16")
        self.assertEqual(self._detect(encode("a,b\n", "utf8bom")), "utf-8-sig")
        self.assertEqual(self._detect(encode("a,b\n", "utf8")), "utf-8")

    def test_gzip_is_detected_through_decompression(self):
        self.assertEqual(self._detect(encode("a,b\n", "utf16le"), gz=True), "utf-16")

    def test_utf32_is_refused(self):
        with self.assertRaises(ValueError):
            self._detect(b"\xff\xfe\x00\x00a\x00\x00\x00")


class ImportStreamingTests(unittest.TestCase):
    def _run(self, raw: bytes, gz=False, conn=None, chunk=None):
        conn = conn or FakeConn()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ("b.csv.gz" if gz else "b.csv")
            if gz:
                with gzip.open(path, "wb") as f:
                    f.write(raw)
            else:
                path.write_bytes(raw)
            patches = [mock.patch.object(transfer.psycopg, "connect", return_value=conn)]
            if chunk:
                patches.append(mock.patch.object(transfer, "CHUNK_SIZE", chunk))
            for p in patches:
                p.start()
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    transfer.import_table(path)
            finally:
                for p in reversed(patches):
                    p.stop()
        return conn

    def _assert_rows(self, conn):
        body = b"".join(conn.sink).decode("utf-8")
        self.assertEqual(list(csv.reader(io.StringIO(body, newline=""))), ROWS)
        self.assertTrue(conn.committed)
        self.assertIn("(" + ", ".join(HEADER) + ")", conn.copy_sql)
        self.assertNotIn("HEADER", conn.copy_sql)  # header row already consumed

    def test_utf16_le_backup_imports_identically(self):
        self._assert_rows(self._run(encode(csv_text(), "utf16le")))

    def test_utf16_be_and_utf8_variants_import_identically(self):
        for kind in ("utf16be", "utf8bom", "utf8"):
            with self.subTest(kind=kind):
                self._assert_rows(self._run(encode(csv_text(), kind)))

    def test_gzip_backup_and_tiny_chunks_keep_surrogate_pairs_intact(self):
        self._assert_rows(self._run(encode(csv_text(), "utf16le"), gz=True, chunk=3))

    def test_nonempty_table_is_refused_without_copy(self):
        conn = FakeConn(existing_rows=5)
        with self.assertRaises(RuntimeError):
            self._run(encode(csv_text(), "utf16le"), conn=conn)
        self.assertFalse(conn.copied)
        self.assertTrue(conn.rolled_back)

    def test_wrong_vector_dimension_is_refused(self):
        conn = FakeConn(embedding_type="vector(1536)")
        with self.assertRaises(RuntimeError):
            self._run(encode(csv_text(), "utf16le"), conn=conn)
        self.assertFalse(conn.copied)

    def test_copy_failure_rolls_back(self):
        conn = FakeConn(fail_after=1)
        with self.assertRaises(RuntimeError):
            self._run(encode(csv_text(), "utf16le"), conn=conn)
        self.assertTrue(conn.rolled_back)
        self.assertFalse(conn.committed)

    def test_bad_header_fails_before_connecting(self):
        bad = csv_text(header=HEADER[:-1], rows=[r[:-1] for r in ROWS])
        with mock.patch.object(transfer.psycopg, "connect") as connect:
            with self.assertRaises(ValueError):
                with tempfile.TemporaryDirectory() as d:
                    p = Path(d) / "b.csv"
                    p.write_bytes(encode(bad, "utf16le"))
                    transfer.import_table(p)
            connect.assert_not_called()

    def test_corrupt_utf16_rolls_back_with_clear_error(self):
        raw = encode(csv_text(), "utf16le") + b"\x00\xd8"  # lone high surrogate
        conn = FakeConn()
        with self.assertRaises(ValueError) as ctx:
            self._run(raw, conn=conn)
        self.assertIn("not valid", str(ctx.exception))
        self.assertTrue(conn.rolled_back)
        self.assertFalse(conn.committed)


class RealBackupHeaderTests(unittest.TestCase):
    """Reads only the beginning of the real team backup (skipped if absent)."""

    def test_real_backup_parses_and_has_768_dim_vectors(self):
        path = ROOT / "knowledge" / "backups" / "knowledge_chunks.csv.gz"
        if not path.is_file():
            self.skipTest("knowledge backup not present")
        encoding = transfer.detect_encoding(path)
        with transfer.open_backup(path, "rb") as raw, io.TextIOWrapper(
            raw, encoding=encoding, newline=""
        ) as text:
            header = transfer.parse_header(text.readline())
            rows = []
            for row in csv.reader(text):
                rows.append(dict(zip(header, row)))
                if len(rows) == 5:
                    break
        self.assertEqual(encoding, "utf-16")
        self.assertEqual(len(rows), 5)
        for r in rows:
            dim = len(r["embedding"].strip("[]").split(","))
            self.assertEqual(dim, 768)
            self.assertTrue(r["content"])


if __name__ == "__main__":
    unittest.main()
