"""Configure and load the sole trusted Ed25519 public-key set."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

from rf_forecast.common.runtime_layout import runtime_directory


def trusted_signer_public_keys() -> dict[str, bytes]:
    """Load the trusted Ed25519 signer key set (fail closed on absence/corruption).

    Source: ``REVENUE_TRUSTED_SIGNER_PUBLIC_KEYS`` env (JSON file path) or the
    repo default ``config/trusted_signer_public_keys.json``.  A missing file
    means *no* trusted signer — any signature is rejected.
    """
    env = os.environ.get("REVENUE_TRUSTED_SIGNER_PUBLIC_KEYS")
    path = (
        Path(env).expanduser()
        if env
        else runtime_directory() / "config" / "trusted_signer_public_keys.json"
    )
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        keys: dict[str, bytes] = {}
        for item in data.get("public_keys", []):
            public_bytes = base64.b64decode(item["public_key"])
            keys[item.get("fingerprint", hashlib.sha256(public_bytes).hexdigest()[:32])] = (
                public_bytes
            )
        return keys
    except (OSError, ValueError, KeyError, TypeError):
        return {}
