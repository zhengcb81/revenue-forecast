"""Machine response rules at the verified identity bridge."""

import re
from typing import Any


_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/(?:Users|home|tmp|var)/)")


class IdentityBridgeError(Exception):
    """A named fail-closed refusal from the trusted identity seam."""

    def __init__(self, error_code: str, detail: str = "") -> None:
        self.error_code = error_code
        self.detail = detail
        super().__init__(f"{error_code}: {detail}" if detail else error_code)


def require_pathless_identity_response(value: Any) -> None:
    if isinstance(value, dict):
        for child in value.values():
            require_pathless_identity_response(child)
    elif isinstance(value, list):
        for child in value:
            require_pathless_identity_response(child)
    elif isinstance(value, str) and _PATH_RE.search(value):
        raise IdentityBridgeError("bridge_path_leak", "bridge response contains a physical locator")
