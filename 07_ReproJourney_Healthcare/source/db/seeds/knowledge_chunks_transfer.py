"""Stream the existing knowledge_chunks table to/from a compressed CSV archive.

This uses the project's DATABASE_URL from .env and psycopg, so PostgreSQL CLI
binaries are not required. Run from the project root. For the checked-in team
backup, import can auto-select knowledge/backups/knowledge_chunks.csv.gz:

    python db/seeds/knowledge_chunks_transfer.py export --file backups/knowledge_chunks.csv.gz
    python db/seeds/knowledge_chunks_transfer.py import

Import requires an already-created, empty knowledge_chunks table with a
compatible schema. It does not re-chunk or re-embed any content.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

import psycopg
from config import settings


CHUNK_SIZE = 1024 * 1024
COLUMNS = (
    "chunk_id, source_doc, section, page, content, embedding, "
    "token_count, metadata, created_at, updated_at"
)
COLUMN_NAMES = tuple(column.strip() for column in COLUMNS.split(","))
DEFAULT_BACKUP = PROJECT_ROOT / "knowledge" / "backups" / "knowledge_chunks.csv.gz"
PLAIN_BACKUP = PROJECT_ROOT / "knowledge" / "backups" / "knowledge_chunks.csv"


def open_backup(path: Path, mode: str):
    """Open a .csv or .csv.gz file in text/binary mode as requested."""
    if path.suffix.lower() == ".gz":
        return gzip.open(path, mode)
    return path.open(mode)


def export_table(path: Path) -> None:
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing backup: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)

    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM public.knowledge_chunks")
            expected_rows = cursor.fetchone()[0]
            cursor.execute(
                """SELECT vector_dims(embedding), COUNT(*)
                   FROM public.knowledge_chunks
                   GROUP BY vector_dims(embedding)
                   ORDER BY vector_dims(embedding)"""
            )
            dimensions = cursor.fetchall()
            if dimensions and any(dim != settings.embedding_dim for dim, _ in dimensions):
                raise ValueError(
                    f"Stored vector dimensions {dimensions} do not match "
                    f"EMBEDDING_DIM={settings.embedding_dim}; refusing export."
                )

            query = (
                f"COPY (SELECT {COLUMNS} FROM public.knowledge_chunks "
                "ORDER BY chunk_id) TO STDOUT WITH (FORMAT CSV, HEADER TRUE)"
            )
            with open_backup(path, "xb") as archive:
                with cursor.copy(query) as copy:
                    while data := copy.read(CHUNK_SIZE):
                        archive.write(data)

    print(f"Exported {expected_rows} chunks to {path}")
    print(f"Stored vector dimensions: {dimensions or 'no rows'}")


def detect_encoding(path: Path) -> str:
    """Pick the text encoding of a backup from its BOM (UTF-16 or UTF-8).

    The team's backup is UTF-16 LE with a BOM (PowerShell/pgAdmin export);
    backups written by this script's export are plain UTF-8. BOM-less input is
    treated as UTF-8 and fails loudly during streaming if it is not.
    """
    with open_backup(path, "rb") as raw:
        head = raw.read(4)
    if head.startswith(b"\xff\xfe\x00\x00") or head.startswith(b"\x00\x00\xfe\xff"):
        raise ValueError("UTF-32 backups are not supported; re-export as UTF-8 or UTF-16.")
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"  # codec consumes the BOM and honours its byte order
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    return "utf-8"


def parse_header(line: str) -> list[str]:
    """Validate the CSV header row and return its column order."""
    try:
        header = next(csv.reader([line.rstrip("\r\n")]))
    except csv.Error as exc:
        raise ValueError("Backup header is not valid CSV.") from exc
    if len(header) != len(set(header)) or set(header) != set(COLUMN_NAMES):
        raise ValueError(
            "Backup CSV must contain each knowledge_chunks column exactly once: "
            + ", ".join(COLUMN_NAMES)
        )
    return header


def iter_utf8_chunks(text_stream, size: int | None = None):
    """Yield the remaining decoded text as UTF-8 bytes, without loading the file."""
    size = size or CHUNK_SIZE
    while chunk := text_stream.read(size):
        yield chunk.encode("utf-8")


def import_table(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Backup not found: {path}")

    encoding = detect_encoding(path)

    # CSV exports from pgAdmin commonly use a different column order. COPY's
    # HEADER option skips the names, so explicitly map the supplied order.
    # newline="" keeps quoted multi-line cells byte-for-byte for COPY's CSV parser.
    with open_backup(path, "rb") as raw_archive, io.TextIOWrapper(
        raw_archive, encoding=encoding, newline=""
    ) as text_stream:
        try:
            header = parse_header(text_stream.readline())
        except UnicodeDecodeError as exc:
            raise ValueError(f"Backup is not valid {encoding} text.") from exc

        # The transaction rolls back the entire COPY if any row/schema check fails.
        with psycopg.connect(settings.database_url) as conn:
            with conn.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM public.knowledge_chunks")
                existing_rows = cursor.fetchone()[0]
                if existing_rows:
                    raise RuntimeError(
                        f"Target knowledge_chunks has {existing_rows} rows; "
                        "import requires an empty table to avoid overwriting data."
                    )

                cursor.execute(
                    """SELECT format_type(a.atttypid, a.atttypmod)
                       FROM pg_attribute a
                       WHERE a.attrelid = 'public.knowledge_chunks'::regclass
                         AND a.attname = 'embedding'
                         AND NOT a.attisdropped"""
                )
                embedding_type = cursor.fetchone()
                expected_type = f"vector({settings.embedding_dim})"
                if not embedding_type or embedding_type[0] != expected_type:
                    raise RuntimeError(
                        f"Target embedding column is {embedding_type[0] if embedding_type else 'missing'}; "
                        f"expected {expected_type}. Apply the project's schema first."
                    )

                ordered_columns = ", ".join(header)
                # The header row was already consumed above, so HEADER is off.
                copy_sql = (
                    f"COPY public.knowledge_chunks ({ordered_columns}) "
                    "FROM STDIN WITH (FORMAT CSV, ENCODING 'UTF8')"
                )
                with cursor.copy(copy_sql) as copy:
                    try:
                        for data in iter_utf8_chunks(text_stream):
                            copy.write(data)
                    except UnicodeDecodeError as exc:
                        raise ValueError(f"Backup is not valid {encoding} text.") from exc

                cursor.execute("SELECT COUNT(*) FROM public.knowledge_chunks")
                imported_rows = cursor.fetchone()[0]
                cursor.execute(
                    """SELECT vector_dims(embedding), COUNT(*)
                       FROM public.knowledge_chunks
                       GROUP BY vector_dims(embedding)
                       ORDER BY vector_dims(embedding)"""
                )
                dimensions = cursor.fetchall()

    print(f"Imported {imported_rows} chunks from {path}")
    print(f"Stored vector dimensions: {dimensions or 'no rows'}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export/restore ingested knowledge chunks without pg_dump or re-ingestion"
    )
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument(
        "--file",
        type=Path,
        help=".csv or .csv.gz archive; import defaults to knowledge/backups/knowledge_chunks.csv.gz",
    )
    args = parser.parse_args()

    if args.action == "export":
        if args.file is None:
            parser.error("export requires --file PATH")
        if args.file.suffix.lower() not in (".csv", ".gz"):
            parser.error("--file must end in .csv or .csv.gz")
        export_table(args.file)
    else:
        backup = args.file or (DEFAULT_BACKUP if DEFAULT_BACKUP.is_file() else PLAIN_BACKUP)
        import_table(backup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
