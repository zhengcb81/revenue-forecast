"""Persist and read the RF owner job inventory as an ordered append-only index."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Generator
from contextlib import closing
from pathlib import Path
from typing import TypeGuard

from rf_forecast.common.owner_atomic_io import open_regular_file, separate_partial_line

_OWNER_JOB_ID = re.compile(r"rfjob-[A-Za-z0-9_-]{1,96}")


def is_owner_job_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _OWNER_JOB_ID.fullmatch(value) is not None


class JobInventoryIndex:
    """Own JSONL framing while the caller holds the store's creation lock."""

    def __init__(self, path: Path) -> None:
        self.__path = path

    def append(self, owner_job_id: str, created_at: str) -> None:
        row = {"owner_job_id": owner_job_id, "created_at": created_at}
        line = json.dumps(row, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
        self.__path.parent.mkdir(parents=True, exist_ok=True)
        with open_regular_file(self.__path, append=True) as stream:
            separate_partial_line(stream)
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())

    def contains(self, owner_job_id: str) -> bool:
        with closing(self._iter_ids()) as ids:
            return owner_job_id in ids

    def read_ids(self) -> list[str]:
        return list(dict.fromkeys(self._iter_ids()))

    def _iter_ids(self) -> Generator[str, None, None]:
        try:
            stream = open_regular_file(self.__path)
        except FileNotFoundError:
            return
        with stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    # A torn row (even within a UTF-8 character) has no job identity.
                    continue
                if isinstance(record, dict) and is_owner_job_id(job_id := record.get("owner_job_id")):
                    yield job_id
