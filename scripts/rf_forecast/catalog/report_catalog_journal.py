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

from rf_forecast.common.jsonl_chain import JsonlChainError, verify_chain_line
from rf_forecast.catalog.report_catalog_artifacts import CatalogArtifactStore
from rf_forecast.catalog.report_catalog_common import (
    SCHEMA_VERSION,
    CatalogError,
    clean_id,
    normalize_ticker,
)
from rf_forecast.catalog.report_catalog_common import require as _require

INDEX_SCHEMA_VERSION = "3"
_TAIL_HASH_BYTES = 4096
_EMPTY_REVISION = "0" * 64
_MANAGED_CATALOG_PREFIX = "artifacts/report_catalog/"
_EMPTY_NATURAL_KEY: tuple[str, str, str | None] = ("", "", None)


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _natural_key_from_evidence(evidence: Any) -> tuple[str, str, str | None]:
    """Extract ``(market, security_code, normalized_ticker)`` from one identity proof."""
    if not isinstance(evidence, dict):
        return _EMPTY_NATURAL_KEY
    # Shape 1: direct top-level coordinates (rf-composite-source-identity-proof/1).
    market = evidence.get("source_market")
    code = evidence.get("source_security_id")
    if isinstance(market, str) and market.strip() and isinstance(code, str) and code.strip():
        return (market.strip().upper(), code.strip(), normalize_ticker(market, code))
    # Shape 2: nested StockWiki source_binding (rf-source-bound-identity/1 and
    # research-publication evidence).  Prefer ticker/ticker_raw over security_id
    # because StockWiki source_binding.security_id can carry an internal SEC_ UUID.
    binding = evidence.get("source_binding")
    if isinstance(binding, dict):
        b_market = binding.get("market")
        b_code: Any = None
        for candidate_key in ("ticker", "ticker_raw", "security_id"):
            candidate = binding.get(candidate_key)
            if isinstance(candidate, str) and candidate.strip():
                b_code = candidate
                break
        if isinstance(b_market, str) and b_market.strip() and isinstance(b_code, str) and b_code.strip():
            return (b_market.strip().upper(), b_code.strip(), normalize_ticker(b_market, b_code))
    return _EMPTY_NATURAL_KEY


def _read_confined_source_evidence(
    source_evidence: dict[str, Any],
    *,
    root: Path | None,
    artifacts: CatalogArtifactStore | None,
    catalog_dir: Path | None,
) -> dict[str, Any] | None:
    """Read-only, byte-SHA-verified, path-confined read of run source_evidence."""
    relative = source_evidence.get("relative_path")
    if not isinstance(relative, str) or not relative.strip():
        return None
    store = artifacts if artifacts is not None else (CatalogArtifactStore(root.resolve()) if root is not None else None)
    if store is not None:
        try:
            return store.read_json(source_evidence)
        except CatalogError as exc:
            if exc.code != "artifact_unavailable":
                return None
    if catalog_dir is not None and relative.startswith(_MANAGED_CATALOG_PREFIX):
        stripped = relative[len(_MANAGED_CATALOG_PREFIX):]
        if stripped:
            try:
                return CatalogArtifactStore(catalog_dir.resolve()).read_json(
                    {**source_evidence, "relative_path": stripped}
                )
            except CatalogError:
                return None
    return None


def _natural_key_from_source_evidence(
    record: dict,
    *,
    root: Path | None = None,
    artifacts: CatalogArtifactStore | None = None,
    catalog_dir: Path | None = None,
) -> tuple[str, str, str | None]:
    """Shape 3: resolve coordinates from verified confined run source_evidence."""
    source_evidence = record.get("source_evidence")
    if not isinstance(source_evidence, dict):
        return _EMPTY_NATURAL_KEY
    doc = _read_confined_source_evidence(
        source_evidence, root=root, artifacts=artifacts, catalog_dir=catalog_dir,
    )
    if not isinstance(doc, dict):
        return _EMPTY_NATURAL_KEY
    run_id = record.get("run_id")
    doc_run_id = doc.get("run_id")
    if isinstance(run_id, str) and isinstance(doc_run_id, str) and doc_run_id != run_id:
        return _EMPTY_NATURAL_KEY
    company = record.get("company")
    run_entity = company.get("entity_id") if isinstance(company, dict) else None
    run_listing = company.get("listing_id") if isinstance(company, dict) else None
    for field in ("source_identity_binding", "source_bound_identity_evidence"):
        evidence = doc.get(field)
        if not isinstance(evidence, dict):
            continue
        ev_entity = evidence.get("entity_id")
        if isinstance(run_entity, str) and isinstance(ev_entity, str) and ev_entity != run_entity:
            continue
        ev_listing = evidence.get("listing_id")
        if isinstance(run_listing, str) and isinstance(ev_listing, str) and ev_listing != run_listing:
            continue
        key = _natural_key_from_evidence(evidence)
        if key[0]:
            return key
    return _EMPTY_NATURAL_KEY


def natural_key_of(
    record: dict,
    *,
    root: Path | None = None,
    artifacts: CatalogArtifactStore | None = None,
    catalog_dir: Path | None = None,
) -> tuple[str, str, str | None]:
    """Card 3A natural key of a run: ``(market, security_code, normalized_ticker)``.

    Supports all three live catalog proof shapes:
    1. Direct ``source_bound_identity_evidence["source_market" / "source_security_id"]``.
    2. Nested ``source_bound_identity_evidence["source_binding"]["market" / "ticker" / "security_id"]``.
    3. Verified, root-confined ``source_evidence`` JSON carrying ``source_identity_binding``.
    """
    direct = _natural_key_from_evidence(record.get("source_bound_identity_evidence"))
    if direct[0]:
        return direct
    return _natural_key_from_source_evidence(
        record, root=root, artifacts=artifacts, catalog_dir=catalog_dir,
    )


def _entity_listing_pair(run: dict) -> tuple[str, str] | None:
    """Return exact ``(entity_id, listing_id)`` for resolved runs only."""
    company = run.get("company")
    if not isinstance(company, dict) or company.get("resolution_status") != "resolved":
        return None
    entity_id = company.get("entity_id")
    listing_id = company.get("listing_id")
    if (
        isinstance(entity_id, str)
        and entity_id.strip()
        and isinstance(listing_id, str)
        and listing_id.strip()
    ):
        return (entity_id.strip(), listing_id.strip())
    return None


def resolve_run_natural_keys(
    runs: dict[str, dict],
    *,
    root: Path | None = None,
    artifacts: CatalogArtifactStore | None = None,
    catalog_dir: Path | None = None,
) -> dict[str, tuple[str, str, str | None]]:
    """Resolve natural keys for every verified run in a catalog snapshot.

    Direct resolution (Shapes 1–3) runs first.  Runs still without a key
    inherit the unique key of verified runs sharing the exact same
    ``(entity_id, listing_id)`` in the same catalog when unambiguous.
    """
    keys: dict[str, tuple[str, str, str | None]] = {}
    by_listing: dict[tuple[str, str], set[tuple[str, str, str | None]]] = {}
    for run_id, run in runs.items():
        key = natural_key_of(run, root=root, artifacts=artifacts, catalog_dir=catalog_dir)
        keys[run_id] = key
        if key[0]:
            pair = _entity_listing_pair(run)
            if pair is not None:
                by_listing.setdefault(pair, set()).add(key)
    for run_id, run in runs.items():
        if keys[run_id][0]:
            continue
        pair = _entity_listing_pair(run)
        if pair is None:
            continue
        candidates = by_listing.get(pair)
        if candidates is not None and len(candidates) == 1:
            keys[run_id] = next(iter(candidates))
    return keys


def _query_selector(
    entity_id: str | None,
    market: str | None,
    security_id: str | None,
    ticker: str | None,
) -> dict[str, str | None]:
    """Validate the Card 3A query selector: exact entity_id or the natural key.

    ``entity_id`` and the natural key are mutually exclusive; the natural key
    requires ``market`` plus at least one of ``security_id``/``ticker``.  The
    returned dict carries the entity selector or the normalized coordinates.
    """
    if entity_id is not None:
        if market is not None or security_id is not None or ticker is not None:
            raise CatalogError(
                "invalid_request",
                "query by entity_id or by (market, security_id/ticker), not both",
            )
        return {"entity_id": entity_id, "market": None, "security_id": None, "ticker": None}
    if not isinstance(market, str) or not market.strip() or (
            security_id is None and ticker is None):
        raise CatalogError(
            "invalid_request",
            "natural-key query requires market and security_id or ticker",
        )
    clean_market = market.strip().upper()
    if security_id is not None and (not isinstance(security_id, str) or not security_id.strip()):
        raise CatalogError("invalid_id", "security_id must be an opaque natural-key token")
    normalized = normalize_ticker(clean_market, ticker) if ticker is not None else None
    if ticker is not None and normalized is None:
        raise CatalogError("invalid_id", "ticker must be an opaque natural-key token")
    return {
        "entity_id": None,
        "market": clean_market,
        "security_id": security_id.strip() if security_id is not None else None,
        "ticker": normalized,
    }


def _natural_key_matches(selector: dict[str, str | None], key: tuple[str, str, str | None]) -> bool:
    if key[0] != selector["market"]:
        return False
    if selector["security_id"] is not None and key[1] != selector["security_id"]:
        return False
    if selector["ticker"] is not None and (key[2] is None or key[2] != selector["ticker"]):
        return False
    return True


def _natural_key_clauses(selector: dict[str, str | None]) -> tuple[list[str], list[Any]]:
    """Bound-parameter WHERE clauses for the selector (entity_id or natural key)."""
    if selector["entity_id"] is not None:
        return ["entity_id = ?"], [selector["entity_id"]]
    clauses = ["market = ?"]
    params: list[Any] = [selector["market"]]
    if selector["security_id"] is not None:
        clauses.append("security_id = ?")
        params.append(selector["security_id"])
    if selector["ticker"] is not None:
        clauses.append("normalized_ticker = ?")
        params.append(selector["ticker"])
    return clauses, params


class CatalogJournal:
    def __init__(
        self,
        file: Path,
        *,
        root: Path | None = None,
        artifacts: CatalogArtifactStore | None = None,
    ) -> None:
        self.__file = file
        self.__catalog_dir = file.parent.resolve()
        if root is None and artifacts is None:
            if (
                self.__catalog_dir.name == "report_catalog"
                and self.__catalog_dir.parent.name == "artifacts"
            ):
                root = self.__catalog_dir.parent.parent.resolve()
        self.__root = root.resolve() if root is not None else None
        self.__artifacts = (
            artifacts
            if artifacts is not None
            else (CatalogArtifactStore(self.__root) if self.__root is not None else None)
        )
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
            dict[str, tuple[str, str, str | None]],
        ] | None = None

    def _resolve_run_keys(
        self, runs: dict[str, dict],
    ) -> dict[str, tuple[str, str, str | None]]:
        return resolve_run_natural_keys(
            runs,
            root=self.__root,
            artifacts=self.__artifacts,
            catalog_dir=self.__catalog_dir,
        )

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
        run_keys: dict[str, tuple[str, str, str | None]] | None = None,
    ) -> bool:
        resolved_keys = self._resolve_run_keys(runs) if run_keys is None else run_keys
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
                    market TEXT NOT NULL DEFAULT '',
                    security_id TEXT NOT NULL DEFAULT '',
                    normalized_ticker TEXT,
                    source_as_of TEXT,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX idx_runs_entity
                    ON runs (entity_id, created_at DESC, run_id DESC);
                CREATE INDEX idx_runs_natural_key
                    ON runs (market, security_id, normalized_ticker);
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
                    market TEXT NOT NULL DEFAULT '',
                    security_id TEXT NOT NULL DEFAULT '',
                    normalized_ticker TEXT,
                    information_as_of TEXT,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX idx_reports_entity
                    ON reports (entity_id, created_at DESC, report_id DESC);
                CREATE INDEX idx_reports_run_attempt
                    ON reports (run_id, attempt_id);
                CREATE INDEX idx_reports_natural_key
                    ON reports (market, security_id, normalized_ticker);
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
                "INSERT INTO runs (run_id, entity_id, analysis_subject_id, market, security_id, "
                "normalized_ticker, source_as_of, created_at, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        (run.get("company") or {}).get("entity_id") or ""
                        if isinstance(run.get("company"), dict)
                        else "",
                        (run.get("company") or {}).get("analysis_subject_id")
                        if isinstance(run.get("company"), dict)
                        else None,
                        run_market,
                        run_security,
                        run_ticker,
                        run.get("source_as_of"),
                        run.get("created_at") or "",
                        _encode_json(run),
                    )
                    for run_id, run in runs.items()
                    for (run_market, run_security, run_ticker) in (
                        resolved_keys.get(run_id, _EMPTY_NATURAL_KEY),
                    )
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
                "market, security_id, normalized_ticker, information_as_of, created_at, status, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                        report_market,
                        report_security,
                        report_ticker,
                        report.get("information_as_of"),
                        report.get("created_at") or "",
                        report.get("status") or "",
                        _encode_json(report),
                    )
                    for report_id, report in reports.items()
                    # A report inherits its run's resolved natural key coordinates.
                    for (report_market, report_security, report_ticker)
                    in (resolved_keys.get(report.get("run_id") or "", _EMPTY_NATURAL_KEY),)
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
        run_keys = self._resolve_run_keys(runs)
        self.__mem_cache = (
            fingerprint,
            copy.deepcopy(runs),
            copy.deepcopy(attempts),
            copy.deepcopy(reports),
            revision,
            dict(run_keys),
        )
        self._write_sqlite_index(fingerprint, runs, attempts, reports, revision, run_keys)

    def _rebuild_from_jsonl(
        self,
    ) -> tuple[
        tuple[int, int, str],
        dict[str, dict],
        dict[tuple[str, str], dict],
        dict[str, dict],
        str,
        dict[str, tuple[str, str, str | None]],
    ]:
        try:
            before = self.__file.stat()
            raw_bytes = self.__file.read_bytes()
            after = self.__file.stat()
        except FileNotFoundError:
            self.__mem_cache = None
            return ((0, 0, hashlib.sha256(b"").hexdigest()), {}, {}, {}, _EMPTY_REVISION, {})
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog cannot be read") from exc
        tail = raw_bytes[-_TAIL_HASH_BYTES:] if len(raw_bytes) > _TAIL_HASH_BYTES else raw_bytes
        fingerprint = (len(raw_bytes), after.st_mtime_ns, hashlib.sha256(tail).hexdigest())
        try:
            entries = self.registered_entries(raw_bytes)
            runs, attempts, reports, revision = self.snapshot_from_entries(entries)
            run_keys = self._resolve_run_keys(runs)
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
                dict(run_keys),
            )
            self._write_sqlite_index(fingerprint, runs, attempts, reports, revision, run_keys)
        return fingerprint, runs, attempts, reports, revision, run_keys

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
            try:
                claimed = verify_chain_line(entry, previous)
            except JsonlChainError as exc:
                detail = (
                    "hash mismatch" if exc.code == "hash_mismatch"
                    else "chain mismatch" if exc.code == "chain_mismatch"
                    else "invalid line"
                )
                raise CatalogError("catalog_corrupt", f"catalog line {number} {detail}") from exc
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
        _, runs, attempts, reports, revision, _ = self._rebuild_from_jsonl()
        return runs, attempts, reports, revision

    def registered_snapshot(self) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return {}, {}, {}, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, attempts, reports, revision, _ = self.__mem_cache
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
                loaded_runs: dict[str, dict] = {}
                run_keys: dict[str, tuple[str, str, str | None]] = {}
                for run_id, market, security_id, normalized_ticker, payload in conn.execute(
                    "SELECT run_id, market, security_id, normalized_ticker, payload_json FROM runs"
                ):
                    loaded_runs[run_id] = json.loads(payload)
                    run_keys[run_id] = (market or "", security_id or "", normalized_ticker)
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
                    copy.deepcopy(loaded_runs),
                    copy.deepcopy(attempts),
                    copy.deepcopy(reports),
                    revision,
                    dict(run_keys),
                )
                return loaded_runs, attempts, reports, revision
            except (sqlite3.Error, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        _, runs, attempts, reports, revision, _ = self._rebuild_from_jsonl()
        return runs, attempts, reports, revision

    def get_report_record(self, report_id: str) -> tuple[dict | None, str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, _, _, reports, revision, _ = self.__mem_cache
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
        _, _, _, reports, revision, _ = self._rebuild_from_jsonl()
        record = reports.get(report_id)
        return (copy.deepcopy(record) if record is not None else None), revision

    def get_run_record(self, run_id: str) -> tuple[dict | None, str]:
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return None, _EMPTY_REVISION
        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, runs, _, _, revision, _ = self.__mem_cache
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
        _, runs, _, _, revision, _ = self._rebuild_from_jsonl()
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
            _, runs, attempts, reports, revision, _ = self.__mem_cache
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
        _, runs, attempts, reports, revision, _ = self._rebuild_from_jsonl()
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
            _, _, attempts, reports, revision, _ = self.__mem_cache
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
        _, _, attempts, reports, revision, _ = self._rebuild_from_jsonl()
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
        entity_id: str | None = None,
        *,
        market: str | None = None,
        security_id: str | None = None,
        ticker: str | None = None,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
    ) -> tuple[list[dict], str]:
        selector = _query_selector(entity_id, market, security_id, ticker)
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return [], _EMPTY_REVISION

        def _matches(
            report: dict,
            run_keys: dict[str, tuple[str, str, str | None]],
        ) -> bool:
            company = report.get("company")
            if not isinstance(company, dict):
                return False
            if selector["entity_id"] is not None:
                if company.get("entity_id") != selector["entity_id"]:
                    return False
            else:
                key = run_keys.get(report.get("run_id") or "", _EMPTY_NATURAL_KEY)
                if not _natural_key_matches(selector, key):
                    return False
            return (
                analysis_subject_id is None
                or company.get("analysis_subject_id") == analysis_subject_id
            ) and (
                information_as_of is None
                or report.get("information_as_of") == information_as_of
            )

        if self.__mem_cache is not None and self.__mem_cache[0] == fingerprint:
            _, _, _, reports, revision, run_keys = self.__mem_cache
            rows = [
                copy.deepcopy(report)
                for report in reports.values()
                if _matches(report, run_keys)
            ]
            rows.sort(key=lambda row: (row["created_at"], row["report_id"]), reverse=True)
            return rows, revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                clauses, params = _natural_key_clauses(selector)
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
        _, _, _, reports, revision, run_keys = self._rebuild_from_jsonl()
        rows = [
            copy.deepcopy(report)
            for report in reports.values()
            if _matches(report, run_keys)
        ]
        rows.sort(key=lambda row: (row["created_at"], row["report_id"]), reverse=True)
        return rows, revision

    def query_runs(
        self,
        entity_id: str | None = None,
        *,
        market: str | None = None,
        security_id: str | None = None,
        ticker: str | None = None,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
    ) -> tuple[list[tuple[dict, list[dict], dict[str, list[str]]]], str]:
        selector = _query_selector(entity_id, market, security_id, ticker)
        fingerprint = self._fingerprint()
        if fingerprint is None:
            self.__mem_cache = None
            return [], _EMPTY_REVISION

        def _from_maps(
            runs: dict[str, dict],
            attempts: dict[tuple[str, str], dict],
            reports: dict[str, dict],
            run_keys: dict[str, tuple[str, str, str | None]],
        ) -> list[tuple[dict, list[dict], dict[str, list[str]]]]:
            matched = [
                run
                for run in runs.values()
                if isinstance(run.get("company"), dict)
                and (
                    run["company"].get("entity_id") == selector["entity_id"]
                    if selector["entity_id"] is not None
                    else _natural_key_matches(
                        selector, run_keys.get(run.get("run_id") or "", _EMPTY_NATURAL_KEY)
                    )
                )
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
            _, runs, attempts, reports, revision, run_keys = self.__mem_cache
            return _from_maps(runs, attempts, reports, run_keys), revision
        opened = self._open_valid_sqlite(fingerprint)
        if opened is not None:
            conn, revision = opened
            try:
                clauses, params = _natural_key_clauses(selector)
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
        _, runs, attempts, reports, revision, run_keys = self._rebuild_from_jsonl()
        return _from_maps(runs, attempts, reports, run_keys), revision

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
