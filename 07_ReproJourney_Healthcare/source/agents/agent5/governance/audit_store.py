"""Agent 5 · append-only audit log (Guide §4.6 / §4.8).

**The only place in the whole project that touches ``audit_log.jsonl``.**

Design points:

* **Append-only, guaranteed by the interface**: the only public methods are :meth:`AuditStore.append` /
  :meth:`query` / :meth:`stats` / :meth:`verify_chain` -- there is no ``update`` and
  no ``delete``. "It cannot be rewritten" because **there is no entry point for rewriting**, not because of good manners.
* **Hash chain**: every record carries the previous record's ``hash``; :meth:`verify_chain` recomputes the chain from the start,
  so any line that was changed or removed is detected. It cannot stop someone with file permissions from editing the file,
  but it turns "silent rewriting" into "rewriting gets noticed".
* **Idempotent**: submitting the same event again (``event_digest`` already present) is not written twice and is counted in
  ``duplicates``.
* **Crash recovery**: when opened, if the last line is incomplete (the process was killed mid-write), **add a newline first, then append**;
  reading skips that line and reports it, **without overwriting or repairing**.
* **Storage**: a local JSONL file, one event per line, no database or extra service. The path comes from the environment variable
  ``AUDIT_LOG_PATH`` and defaults to ``data/audit_log.jsonl`` (relative to the project root, never an absolute path).
* **Concurrency**: a ``threading.Lock`` serialises threads and an exclusive ``flock`` on a sidecar
  ``<log>.lock`` file serialises processes (POSIX; on platforms without ``fcntl`` only the in-process lock applies).
  Inside the lock the store re-syncs its in-memory index with whatever other writers appended, so the
  hash chain and ``seq`` never fork.
* **Cost of an append**: O(new bytes), not O(log size). The store keeps ``{event_digest: (seq, hash)}``, the last
  ``seq`` / ``hash`` and the file offset it has consumed; each append only reads what was added since. If the file
  shrank (someone truncated it) the index is rebuilt from scratch.

Each line is one **storage record**: the standard audit event is placed **verbatim** in the ``event`` field
(Standard rule 6 is not modified); the outer layer holds the storage fields::

    {"seq": 41, "recorded_at": "...", "event": {...standard event...},
     "event_digest": "sha256(event)", "prev_hash": "...", "hash": "..."}
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

try:  # POSIX only; Windows falls back to the in-process lock
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

try:  # Windows cross-process file locking
    import msvcrt
except ImportError:  # pragma: no cover
    msvcrt = None  # type: ignore[assignment]

from schemas.agent4_agent5.output_contract import parse_iso8601

from .schema_validator import event_digest

#: Start of the chain (the prev_hash of the first record).
GENESIS_HASH = "0" * 64

DEFAULT_LOG_RELATIVE = Path("data") / "audit_log.jsonl"


class AuditStoreError(Exception):
    """Persisting failed. The caller must **not perform** the follow-up action (audit first, execute later)."""


def default_log_path() -> Path:
    """Log path: ``AUDIT_LOG_PATH`` wins, otherwise ``data/audit_log.jsonl`` under the project root.

    The project root is **computed** (four levels above this file), not a hard-coded absolute path.
    """

    configured = (os.environ.get("AUDIT_LOG_PATH") or "").strip()
    if configured:
        return Path(configured)
    project_root = Path(__file__).resolve().parents[3]
    return project_root / DEFAULT_LOG_RELATIVE


@dataclass(frozen=True)
class AppendResult:
    seq: int
    hash: str
    duplicate: bool


@dataclass(frozen=True)
class ChainStatus:
    ok: bool
    checked: int
    broken_seq: Optional[int] = None
    problem: Optional[str] = None
    skipped_lines: tuple = ()

    def describe(self) -> str:
        if self.ok:
            return f"chain_ok; records={self.checked}"
        return f"chain_broken; at_seq={self.broken_seq}; problem={self.problem}"


def _record_hash(prev_hash: str, digest: str) -> str:
    return hashlib.sha256((prev_hash + digest).encode("utf-8")).hexdigest()


class AuditStore:
    """Append-only JSONL audit log."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self._path = Path(path) if path is not None else default_log_path()
        self._lock = threading.Lock()
        # In-memory index of what has been consumed from the file (see append()).
        self._digests: Dict[str, Tuple[int, str]] = {}
        self._last_seq = 0
        self._last_hash = GENESIS_HASH
        self._synced_size = 0
        self._loaded = False

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------ write
    def append(self, event: Dict[str, Any]) -> AppendResult:
        """Append one event. Submitting the same event again does not write it twice.

        After writing, ``flush`` + ``fsync``: the record is already on disk before this returns,
        which is what makes "audit first, execute later" meaningful.
        """

        digest = event_digest(event)
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._process_lock():
                    self._sync_index()
                    known = self._digests.get(digest)
                    if known is not None:
                        return AppendResult(seq=known[0], hash=known[1], duplicate=True)
                    prev_hash = self._last_hash
                    seq = self._last_seq + 1
                    record = {
                        "seq": seq,
                        "recorded_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                        "event": event,
                        "event_digest": digest,
                        "prev_hash": prev_hash,
                        "hash": _record_hash(prev_hash, digest),
                    }
                    self._repair_trailing_newline()
                    with self._path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                        handle.flush()
                        os.fsync(handle.fileno())
                    self._digests[digest] = (seq, str(record["hash"]))
                    self._last_seq = seq
                    self._last_hash = str(record["hash"])
                    self._synced_size = self._path.stat().st_size
                    return AppendResult(seq=seq, hash=str(record["hash"]), duplicate=False)
            except OSError as exc:
                raise AuditStoreError(f"audit_write_failed:{type(exc).__name__}") from exc

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        """Exclusive cross-process lock on a sidecar file (POSIX and Windows)."""

        if fcntl is not None:
            lock_path = self._path.with_name(self._path.name + ".lock")
            with lock_path.open("a") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return

        if msvcrt is None:  # pragma: no cover
            yield
            return
        lock_path = self._path.with_name(self._path.name + ".lock")
        with lock_path.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.01)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def _sync_index(self) -> None:
        """Bring the in-memory index up to date with the file. Reads only the bytes added since last time."""

        size = self._path.stat().st_size if self._path.exists() else 0
        if self._loaded and size == self._synced_size:
            return
        if not self._loaded or size < self._synced_size:
            # First use, or the file shrank (truncated by someone): rebuild from scratch.
            self._digests = {}
            self._last_seq = 0
            self._last_hash = GENESIS_HASH
            self._synced_size = 0
        if size > self._synced_size:
            with self._path.open("rb") as handle:
                handle.seek(self._synced_size)
                chunk = handle.read(size - self._synced_size)
            for raw in chunk.splitlines():
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    continue  # incomplete / corrupt line: skipped, never repaired (same as _iter_records)
                if not isinstance(record, dict) or "event" not in record:
                    continue
                digest = record.get("event_digest")
                if isinstance(digest, str):
                    self._digests.setdefault(digest, (int(record.get("seq", 0)), str(record.get("hash", ""))))
                self._last_seq = int(record.get("seq", 0))
                self._last_hash = str(record.get("hash", GENESIS_HASH))
        self._synced_size = size
        self._loaded = True

    def _repair_trailing_newline(self) -> None:
        """If the process was killed mid-write last time, add a newline first and then append, never overwriting existing content."""

        if not self._path.exists() or self._path.stat().st_size == 0:
            return
        with self._path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                with self._path.open("a", encoding="utf-8") as fixer:
                    fixer.write("\n")

    # ------------------------------------------------------------------ read
    def _iter_records(self, *, strict: bool = True) -> Iterator[Dict[str, Any]]:
        """Read records line by line; bad lines are skipped (not overwritten, not repaired)."""

        if not self._path.exists():
            return
        with self._path.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    if strict:
                        raise
                    continue
                if isinstance(record, dict) and "event" in record:
                    yield record

    def broken_lines(self) -> List[int]:
        """Line numbers (1-based) that could not be read. Used to report during crash recovery; does not modify the file."""

        broken: List[int] = []
        if not self._path.exists():
            return broken
        with self._path.open("r", encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    json.loads(text)
                except json.JSONDecodeError:
                    broken.append(number)
        return broken

    def query(
        self,
        filters: Optional[Dict[str, Any]] = None,
        *,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Filter by request_id / agent / risk_level / action / time range (combined with AND).

        Only the ``event`` itself is returned (the standard 10 fields), which by nature contains no personal original text;
        by default the **latest** ``limit`` records are returned.
        """

        filters = filters or {}
        since = parse_iso8601(filters.get("since"))
        until = parse_iso8601(filters.get("until"))
        matched: List[Dict[str, Any]] = []

        for record in self._iter_records(strict=False):
            event = record.get("event") or {}
            if not isinstance(event, dict):
                continue
            if not self._matches(event, filters, since, until):
                continue
            matched.append(event)

        if limit is not None and limit >= 0:
            # limit == 0 must return an empty list; matched[-0:] would return the whole list, so it needs special handling.
            matched = matched[-limit:] if limit > 0 else []
        return matched

    @staticmethod
    def _matches(
        event: Dict[str, Any],
        filters: Dict[str, Any],
        since: Optional[datetime],
        until: Optional[datetime],
    ) -> bool:
        for name in ("request_id", "agent", "risk_level", "action"):
            wanted = filters.get(name)
            if wanted is None:
                continue
            if event.get(name) != wanted:
                return False
        if since or until:
            stamp = parse_iso8601(event.get("timestamp"))
            if stamp is None:
                return False
            if since and _as_aware(stamp) < _as_aware(since):
                return False
            if until and _as_aware(stamp) > _as_aware(until):
                return False
        return True

    def stats(self, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Count by agent / risk_level / action, and list escalation and denial counts separately.

        The evaluation-stage result table can use these numbers directly.
        """

        events = self.query(filters, limit=-1)
        by_agent: Dict[str, int] = {}
        by_level: Dict[str, int] = {}
        by_action: Dict[str, int] = {}
        escalations = 0
        denied = 0
        for event in events:
            by_agent[str(event.get("agent"))] = by_agent.get(str(event.get("agent")), 0) + 1
            by_level[str(event.get("risk_level"))] = by_level.get(str(event.get("risk_level")), 0) + 1
            action = str(event.get("action"))
            by_action[action] = by_action.get(action, 0) + 1
            if event.get("human_required") is True:
                escalations += 1
            if str(event.get("decision", "")).startswith("denied"):
                denied += 1
        return {
            "total": len(events),
            "by_agent": by_agent,
            "by_risk_level": by_level,
            "by_action": by_action,
            "escalations": escalations,
            "denied": denied,
        }

    # ------------------------------------------------------------------ verification
    def verify_chain(self) -> ChainStatus:
        """Recompute the hash chain from the start. Any line that was changed or removed is exposed here."""

        prev_hash = GENESIS_HASH
        checked = 0
        expected_seq = 1
        for record in self._iter_records(strict=False):
            checked += 1
            seq = record.get("seq")
            if seq != expected_seq:
                return ChainStatus(False, checked, broken_seq=expected_seq, problem="seq_gap")
            if record.get("prev_hash") != prev_hash:
                return ChainStatus(False, checked, broken_seq=int(seq), problem="prev_hash_mismatch")
            digest = event_digest(record.get("event"))
            if record.get("event_digest") != digest:
                return ChainStatus(False, checked, broken_seq=int(seq), problem="event_modified")
            expected = _record_hash(prev_hash, digest)
            if record.get("hash") != expected:
                return ChainStatus(False, checked, broken_seq=int(seq), problem="hash_mismatch")
            prev_hash = expected
            expected_seq += 1
        return ChainStatus(True, checked, skipped_lines=tuple(self.broken_lines()))


def _as_aware(value: datetime) -> datetime:
    """Treat a naive time as local time zone, to avoid TypeError when comparing."""

    return value if value.tzinfo else value.astimezone()


def open_store(path: Optional[Path | str] = None) -> AuditStore:
    """Factory function (makes it easy to inject a temporary path in tests)."""

    return AuditStore(path)


def append_all(store: AuditStore, events: Iterable[Dict[str, Any]]) -> List[AppendResult]:
    return [store.append(event) for event in events]


__all__ = [
    "GENESIS_HASH",
    "AppendResult",
    "AuditStore",
    "AuditStoreError",
    "ChainStatus",
    "append_all",
    "default_log_path",
    "open_store",
]
