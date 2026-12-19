"""Own the hash-chained RF report catalog journal and rebuildable WAL SQLite read index."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.catalog.report_catalog_common import SCHEMA_VERSION, CatalogError, clean_id
from rf_forecast.catalog.report_catalog_common import require as _require

INDEX_SCHEMA_VERSION = "1"
_TAIL_HASH_BYTES = 4096
_EMPTY_REVISION = "0" * 64


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class CatalogJournal:
    def __init__(self, file: Path) -> None:
        self.__file = file
        self.__index_file = (
            file.with_name("catalog_index.sqlite")
            if file.name == "catalog.jsonl"
            else file.with_name(f"{file.stem}_index.sqlite")
        )
        self.__mem_cache: tuple[
            tuple[int, int, str],
            dict[str, dict],
            dict[tuple[str, str], dict],
            dict[str, dict],
            str,
        ] | None = None

    @property
    def index_file(self) -> Path:
        return self.__index_file

    def read_bytes(self) -> bytes:
        try:
            return self.__file.read_bytes()
        except FileNotFoundError:
            return b""
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog cannot be read") from exc

    def _fingerprint(self) -> tuple[int, int, str] | None:
        try:
            st = self.__file.stat()
            size = st.st_size
            mtime_ns = st.st_mtime_ns
            with self.__file.open("rb") as handle:
                if size > _TAIL_HASH_BYTES:
                    handle.seek(size - _TAIL_HASH_BYTES)
                tail = handle.read(_TAIL_HASH_BYTES)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog cannot be read") from exc
        return (size, mtime_ns, hashlib.sha256(tail).hexdigest())

    def _open_valid_sqlite(
        self, fingerprint: tuple[int, int, str],
    ) -> tuple[sqlite3.Connection, str] | None:
        index_path = self.__index_file
        try:
            if not index_path.is_file():
                return None
            wal_exists = index_path.with_name(index_path.name + "-wal").exists()
            uri = index_path.as_uri() + ("?mode=ro" if wal_exists else "?mode=ro&immutable=1")
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        except (OSError, sqlite3.Error, ValueError):
            return None
        try:
            rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            if (
                rows.get("index_schema_version") == INDEX_SCHEMA_VERSION
                and rows.get("jsonl_size") == str(fingerprint[0])
                and rows.get("jsonl_mtime_ns") == str(fingerprint[1])
                and rows.get("jsonl_tail_sha256") == fingerprint[2]
                and isinstance(rows.get("catalog_revision"), str)
                and len(rows["catalog_revision"]) == 64
            ):
                return conn, rows["catalog_revision"]
        except (sqlite3.Error, ValueError, TypeError):
            pass
        try:
            conn.close()
        except sqlite3.Error:
            pass
        return None

    def _write_sqlite_index(
        self,
        fingerprint: tuple[int, int, str],
        runs: dict[str, dict],
        attempts: dict[tuple[str, str], dict],
        reports: dict[str, dict],
        revision: str,
    ) -> bool:
        index_path = self.__index_file
        tmp_path = index_path.with_name(
            f".{index_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(tmp_path), timeout=5.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(
                """
                CREATE TABLE meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE runs (
                    run_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    analysis_subject_id TEXT,
                    source_as_of TEXT,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX idx_runs_entity
                    ON runs (entity_id, created_at DESC, run_id DESC);
                CREATE TABLE attempts (
                    run_id TEXT NOT NULL,
                    attempt_id TEXT NOT NULL,
                    started_at TEXT,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, attempt_id)
                );
                CREATE TABLE reports (
                    report_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    attempt_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    analysis_subject_id TEXT,
                    information_as_of TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX idx_reports_entity
                    ON reports (entity_id, created_at DESC, report_id DESC);
                CREATE INDEX idx_reports_run_attempt
                    ON reports (run_id, attempt_id);
                """
            )
            conn.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [
                    ("index_schema_version", INDEX_SCHEMA_VERSION),
                    ("jsonl_size", str(fingerprint[0])),
                    ("jsonl_mtime_ns", str(fingerprint[1])),
                    ("jsonl_tail_sha256", fingerprint[2]),
                    ("catalog_revision", revision),
                ],
            )
            conn.executemany(
                "INSERT INTO runs (run_id, entity_id, analysis_subject_id, source_as_of, created_at, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        (run.get("company") or {}).get("entity_id") or ""
                        if isinstance(run.get("company"), dict)
                        else "",
                        (run.get("company") or {}).get("analysis_subject_id")
                        if isinstance(run.get("company"), dict)
                        else None,
                        run.get("source_as_of"),
                        run.get("created_at") or "",
                        _encode_json(run),
                    )
                    for run_id, run in runs.items()
                ],
            )
            conn.executemany(
                "INSERT INTO attempts (run_id, attempt_id, started_at, payload_json) VALUES (?, ?, ?, ?)",
                [
                    (
                        run_id,
                        attempt_id,
                        attempt.get("started_at") or "",
                        _encode_json(attempt),
                    )
                    for (run_id, attempt_id), attempt in attempts.items()
                ],
            )
            conn.executemany(
                "INSERT INTO reports (report_id, run_id, attempt_id, entity_id, analysis_subject_id, "
                "information_as_of, created_at, status, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        report_id,
                        report.get("run_id") or "",
                        report.get("attempt_id") or "",
                        (report.get("company") or {}).get("entity_id") or ""
                        if isinstance(report.get("company"), dict)
                        else "",
                        (report.get("company") or {}).get("analysis_subject_id")
                        if isinstance(report.get("company"), dict)
                        else None,
                        report.get("information_as_of"),
                        report.get("created_at") or "",
                        report.get("status") or "",
                        _encode_json(report),
                    )
                    for report_id, report in reports.items()
                ],
            )
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.close()
            conn = None
            for suffix in ("-wal", "-shm"):
                sidecar = tmp_path.with_name(tmp_path.name + suffix)
                try:
                    if sidecar.exists():
                        sidecar.unlink()
                except OSError:
                    pass
            os.replace(tmp_path, index_path)
            return True
        except (OSError, sqlite3.Error, ValueError):
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            for candidate in (
                tmp_path,
                tmp_path.with_name(tmp_path.name + "-wal"),
                tmp_path.with_name(tmp_path.name + "-shm"),
            ):
                try:
                    if candidate.exists():
                        candidate.unlink()
                except OSError:
                    pass
            return False

    def sync_index_from_snapshot(
        self,
        runs: dict[str, dict],
        attempts: dict[tuple[str, str], dict],
        reports: dict[str, dict],
        revision: str,
    ) -> None:
        """Persist the rebuildable read index right after a verified catalog write."""
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return
        self.__mem_cache = (
            fingerprint,
            copy.deepcopy(runs),
            copy.deepcopy(attempts),
            copy.deepcopy(reports),
            revision,
        )
        self._write_sqlite_index(fingerprint, runs, attempts, reports, revision)

    def _rebuild_from_jsonl(
        self,
    ) -> tuple[
        tuple[int, int, str],
        dict[str, dict],
        dict[tuple[str, str], dict],
        dict[str, dict],
        str,
    ]:
        try:
            before = self.__file.stat()
            raw_bytes = self.__file.read_bytes()
            after = self.__file.stat()
        except FileNotFoundError:
            self.__mem_cache = None
            return ((0, 0, hashlib.sha256(b"").hexdigest()), {}, {}, {}, _EMPTY_REVISION)
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog cannot be read") from exc
        tail = raw_bytes[-_TAIL_HASH_BYTES:] if len(raw_bytes) > _TAIL_HASH_BYTES else raw_bytes
        fingerprint = (len(raw_bytes), after.st_mtime_ns, hashlib.sha256(tail).hexdigest())
        try:
            entries = self.registered_entries(raw_bytes)
            runs, attempts, reports, revision = self.snapshot_from_entries(entries)
        except Exception:
            self.__mem_cache = None
            raise
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            self.__mem_cache = (
                fingerprint,
                copy.deepcopy(runs),
                copy.deepcopy(attempts),
                copy.deepcopy(reports),
                revision,
            )
            self._write_sqlite_index(fingerprint, runs, attempts, reports, revision)
        return fingerprint, runs, attempts, reports, revision

    def registered_entries(self, raw_bytes: bytes | None = None) -> list[dict[str, Any]]:
        data = self.read_bytes() if raw_bytes is None else raw_bytes
        try:
            lines = data.decode("utf-8").splitlines()
        except UnicodeError as exc:
            raise CatalogError("catalog_corrupt", "catalog is not UTF-8") from exc
        entries: list[dict[str, Any]] = []
        previous: str | None = None
        for number, raw in enumerate(lines, 1):
            _require(bool(raw), "catalog_corrupt", f"blank catalog line {number}")
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise CatalogError("catalog_corrupt", f"invalid catalog line {number}") from exc
            _require(isinstance(entry, dict), "catalog_corrupt", f"invalid catalog line {number}")
            claimed = entry.get("line_sha256")
            payload = {key: value for key, value in entry.items() if key != "line_sha256"}
            _require(canonical_sha256(payload) == claimed, "catalog_corrupt",
                     f"catalog line {number} hash mismatch")
            _require(entry.get("prev_line_sha256") == previous, "catalog_corrupt",
                     f"catalog line {number} chain mismatch")
            _require(entry.get("schema_version") == SCHEMA_VERSION, "catalog_incompatible",
                     f"catalog line {number} schema unsupported")
            previous = claimed
            entries.append(entry)
        return entries

    def verify_journal(
        self,
    ) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        """Explicit full cryptographic hash-chain replay from catalog.jsonl."""
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return {}, {}, {}, _EMPTY_REVISION
        _, runs, attempts, reports, revision = self._rebuild_from_jsonl()
        return runs, attempts, reports, revision

    def registered_snapshot(self) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return {}, {}, {}, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, attempts, reports, revision = self.__mem_cache
            return (
                copy.deepcopy(runs),
                copy.deepcopy(attempts),
                copy.deepcopy(reports),
                revision,
            )
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                runs = {
                    run_id: json.loads(payload)
                    for run_id, payload in conn.execute("SELECT run_id, payload_json FROM runs")
                }
                attempts = {
                    (run_id, attempt_id): json.loads(payload)
                    for run_id, attempt_id, payload in conn.execute(
                        "SELECT run_id, attempt_id, payload_json FROM attempts"
                    )
                }
                reports = {
                    report_id: json.loads(payload)
                    for report_id, payload in conn.execute("SELECT report_id, payload_json FROM reports")
                }
                self.__mem_cache = (
                    fingerprint,
                    copy.deepcopy(runs),
                    copy.deepcopy(attempts),
                    copy.deepcopy(reports),
                    revision,
                )
                return runs, attempts, reports, revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, runs, attempts, reports, revision = self._rebuild_from_jsonl()
        return runs, attempts, reports, revision

    def get_report_record(self, report_id: str) -> tuple[dict | None, str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, _, _, reports, revision = self.__mem_cache
            record = reports.get(report_id)
            return (copy.deepcopy(record) if record is not None else None), revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                row = conn.execute(
                    "SELECT payload_json FROM reports WHERE report_id = ?", (report_id,)
                ).fetchone()
                return (json.loads(row[0]) if row is not None else None), revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, _, _, reports, revision = self._rebuild_from_jsonl()
        record = reports.get(report_id)
        return (copy.deepcopy(record) if record is not None else None), revision

    def get_run_record(self, run_id: str) -> tuple[dict | None, str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, _, _, revision = self.__mem_cache
            record = runs.get(run_id)
            return (copy.deepcopy(record) if record is not None else None), revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                row = conn.execute(
                    "SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                return (json.loads(row[0]) if row is not None else None), revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, runs, _, _, revision = self._rebuild_from_jsonl()
        record = runs.get(run_id)
        return (copy.deepcopy(record) if record is not None else None), revision

    def get_run_bundle(
        self, run_id: str,
    ) -> tuple[dict | None, list[dict], dict[str, list[str]], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, [], {}, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, attempts, reports, revision = self.__mem_cache
            run = runs.get(run_id)
            if run is None:
                return None, [], {}, revision
            run_attempts = [
                copy.deepcopy(a) for (rid, _), a in attempts.items() if rid == run_id
            ]
            run_attempts.sort(key=lambda row: (row.get("started_at") or "", row["attempt_id"]))
            linked: dict[str, list[str]] = {}
            for report in reports.values():
                if report.get("run_id") == run_id:
                    linked.setdefault(report["attempt_id"], []).append(report["report_id"])
            for ids in linked.values():
                ids.sort()
            return copy.deepcopy(run), run_attempts, linked, revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                row = conn.execute(
                    "SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                if row is None:
                    return None, [], {}, revision
                run = json.loads(row[0])
                attempt_rows = conn.execute(
                    "SELECT payload_json FROM attempts WHERE run_id = ? ORDER BY started_at ASC, attempt_id ASC",
                    (run_id,),
                ).fetchall()
                run_attempts = [json.loads(item[0]) for item in attempt_rows]
                linked_rows = conn.execute(
                    "SELECT attempt_id, report_id FROM reports WHERE run_id = ? ORDER BY report_id ASC",
                    (run_id,),
                ).fetchall()
                linked = {}
                for attempt_id, report_id in linked_rows:
                    linked.setdefault(attempt_id, []).append(report_id)
                return run, run_attempts, linked, revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, runs, attempts, reports, revision = self._rebuild_from_jsonl()
        run = runs.get(run_id)
        if run is None:
            return None, [], {}, revision
        run_attempts = [copy.deepcopy(a) for (rid, _), a in attempts.items() if rid == run_id]
        run_attempts.sort(key=lambda row: (row.get("started_at") or "", row["attempt_id"]))
        linked = {}
        for report in reports.values():
            if report.get("run_id") == run_id:
                linked.setdefault(report["attempt_id"], []).append(report["report_id"])
        for ids in linked.values():
            ids.sort()
        return copy.deepcopy(run), run_attempts, linked, revision

    def get_attempt_bundle(
        self, run_id: str, attempt_id: str,
    ) -> tuple[dict | None, list[str], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, [], _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, _, attempts, reports, revision = self.__mem_cache
            attempt = attempts.get((run_id, attempt_id))
            if attempt is None:
                return None, [], revision
            linked = sorted(
                r["report_id"]
                for r in reports.values()
                if r.get("run_id") == run_id and r.get("attempt_id") == attempt_id
            )
            return copy.deepcopy(attempt), linked, revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                row = conn.execute(
                    "SELECT payload_json FROM attempts WHERE run_id = ? AND attempt_id = ?",
                    (run_id, attempt_id),
                ).fetchone()
                if row is None:
                    return None, [], revision
                linked_rows = conn.execute(
                    "SELECT report_id FROM reports WHERE run_id = ? AND attempt_id = ? ORDER BY report_id ASC",
                    (run_id, attempt_id),
                ).fetchall()
                return json.loads(row[0]), [item[0] for item in linked_rows], revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, _, attempts, reports, revision = self._rebuild_from_jsonl()
        attempt = attempts.get((run_id, attempt_id))
        if attempt is None:
            return None, [], revision
        linked = sorted(
            r["report_id"]
            for r in reports.values()
            if r.get("run_id") == run_id and r.get("attempt_id") == attempt_id
        )
        return copy.deepcopy(attempt), linked, revision

    def query_reports(
        self,
        entity_id: str,
        *,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
    ) -> tuple[list[dict], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return [], _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, _, _, reports, revision = self.__mem_cache
            rows = [
                copy.deepcopy(report)
                for report in reports.values()
                if isinstance(report.get("company"), dict)
                and report["company"].get("entity_id") == entity_id
                and (
                    analysis_subject_id is None
                    or report["company"].get("analysis_subject_id") == analysis_subject_id
                )
                and (
                    information_as_of is None
                    or report.get("information_as_of") == information_as_of
                )
            ]
            rows.sort(key=lambda row: (row["created_at"], row["report_id"]), reverse=True)
            return rows, revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                clauses = ["entity_id = ?"]
                params: list[Any] = [entity_id]
                if analysis_subject_id is not None:
                    clauses.append("analysis_subject_id = ?")
                    params.append(analysis_subject_id)
                if information_as_of is not None:
                    clauses.append("information_as_of = ?")
                    params.append(information_as_of)
                sql = (
                    "SELECT payload_json FROM reports WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY created_at DESC, report_id DESC"
                )
                return [json.loads(item[0]) for item in conn.execute(sql, params).fetchall()], revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, _, _, reports, revision = self._rebuild_from_jsonl()
        rows = [
            copy.deepcopy(report)
            for report in reports.values()
            if isinstance(report.get("company"), dict)
            and report["company"].get("entity_id") == entity_id
            and (
                analysis_subject_id is None
                or report["company"].get("analysis_subject_id") == analysis_subject_id
            )
            and (
                information_as_of is None
                or report.get("information_as_of") == information_as_of
            )
        ]
        rows.sort(key=lambda row: (row["created_at"], row["report_id"]), reverse=True)
        return rows, revision

    def query_runs(
        self,
        entity_id: str,
        *,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
    ) -> tuple[list[tuple[dict, list[dict], dict[str, list[str]]]], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return [], _EMPTY_REVISION

        def _from_maps(
            runs: dict[str, dict],
            attempts: dict[tuple[str, str], dict],
            reports: dict[str, dict],
        ) -> list[tuple[dict, list[dict], dict[str, list[str]]]]:
            matched = [
                run
                for run in runs.values()
                if isinstance(run.get("company"), dict)
                and run["company"].get("entity_id") == entity_id
                and (
                    analysis_subject_id is None
                    or run["company"].get("analysis_subject_id") == analysis_subject_id
                )
                and (
                    information_as_of is None
                    or run.get("source_as_of") == information_as_of
                )
            ]
            matched.sort(key=lambda row: (row["created_at"], row["run_id"]), reverse=True)
            bundles: list[tuple[dict, list[dict], dict[str, list[str]]]] = []
            for run in matched:
                rid = run["run_id"]
                run_attempts = [
                    copy.deepcopy(a) for (a_rid, _), a in attempts.items() if a_rid == rid
                ]
                run_attempts.sort(key=lambda row: (row.get("started_at") or "", row["attempt_id"]))
                linked: dict[str, list[str]] = {}
                for report in reports.values():
                    if report.get("run_id") == rid:
                        linked.setdefault(report["attempt_id"], []).append(report["report_id"])
                for ids in linked.values():
                    ids.sort()
                bundles.append((copy.deepcopy(run), run_attempts, linked))
            return bundles

        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, attempts, reports, revision = self.__mem_cache
            return _from_maps(runs, attempts, reports), revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                clauses = ["entity_id = ?"]
                params: list[Any] = [entity_id]
                if analysis_subject_id is not None:
                    clauses.append("analysis_subject_id = ?")
                    params.append(analysis_subject_id)
                if information_as_of is not None:
                    clauses.append("source_as_of = ?")
                    params.append(information_as_of)
                sql = (
                    "SELECT run_id, payload_json FROM runs WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY created_at DESC, run_id DESC"
                )
                run_rows = conn.execute(sql, params).fetchall()
                bundles: list[tuple[dict, list[dict], dict[str, list[str]]]] = []
                for rid, run_json in run_rows:
                    attempt_rows = conn.execute(
                        "SELECT payload_json FROM attempts WHERE run_id = ? ORDER BY started_at ASC, attempt_id ASC",
                        (rid,),
                    ).fetchall()
                    linked_rows = conn.execute(
                        "SELECT attempt_id, report_id FROM reports WHERE run_id = ? ORDER BY report_id ASC",
                        (rid,),
                    ).fetchall()
                    linked: dict[str, list[str]] = {}
                    for aid, rep_id in linked_rows:
                        linked.setdefault(aid, []).append(rep_id)
                    bundles.append((json.loads(run_json), [json.loads(a[0]) for a in attempt_rows], linked))
                return bundles, revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, runs, attempts, reports, revision = self._rebuild_from_jsonl()
        return _from_maps(runs, attempts, reports), revision

    def snapshot_from_entries(self, entries: list[dict[str, Any]]) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        runs: dict[str, dict] = {}
        attempts: dict[tuple[str, str], dict] = {}
        reports: dict[str, dict] = {}
        for entry in entries:
            for run in entry.get("runs", []):
                run_id = clean_id(run.get("run_id"), "run_id")
                _require(run_id not in runs, "catalog_corrupt", "duplicate run ID in catalog")
                runs[run_id] = run
            for attempt in entry.get("attempts", []):
                key = (clean_id(attempt.get("run_id"), "run_id"),
                       clean_id(attempt.get("attempt_id"), "attempt_id"))
                _require(key not in attempts, "catalog_corrupt", "duplicate attempt ID in catalog")
                attempts[key] = attempt
            for report in entry.get("reports", []):
                report_id = clean_id(report.get("report_id"), "report_id")
                _require(report_id not in reports, "catalog_corrupt", "duplicate report ID in catalog")
                reports[report_id] = report
        for (run_id, _), attempt in attempts.items():
            _require(run_id in runs, "catalog_corrupt", "attempt has no catalog run")
            _require(attempt.get("status") in {"queued", "running", "succeeded", "failed", "cancelled", "unknown"},
                     "catalog_corrupt", "attempt status invalid")
        for report in reports.values():
            report_run_id = clean_id(report.get("run_id"), "run_id")
            report_attempt_id = clean_id(report.get("attempt_id"), "attempt_id")
            _require(report_run_id in runs, "catalog_corrupt", "report has no catalog run")
            _require((report_run_id, report_attempt_id) in attempts, "catalog_corrupt",
                     "report has no catalog attempt")
        self.verify_attempt_report_links(attempts, reports, code="catalog_corrupt")
        return runs, attempts, reports, entries[-1]["line_sha256"] if entries else _EMPTY_REVISION

    @staticmethod
    def verify_attempt_report_links(attempts: dict[tuple[str, str], dict],
                                     reports: dict[str, dict], *, code: str) -> None:
        linked: dict[tuple[str, str], set[str]] = {key: set() for key in attempts}
        for report_id, report in reports.items():
            key = (clean_id(report.get("run_id"), "run_id"),
                   clean_id(report.get("attempt_id"), "attempt_id"))
            _require(key in linked, code, "report has no matching attempt")
            linked[key].add(report_id)
        for key, attempt in attempts.items():
            declared = attempt.get("report_ids")
            _require(isinstance(declared, list) and
                     all(isinstance(value, str) for value in declared) and
                     len(declared) == len(set(declared)) and
                     set(declared) == linked[key],
                     code, "attempt report IDs disagree with catalog reports")
