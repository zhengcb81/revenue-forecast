"""Machine response rules at the verified identity bridge."""

from typing import Any

from rf_forecast.common.pathless import PHYSICAL_LOCATOR_RE, PathLeakError, check_pathless

_PATH_RE = PHYSICAL_LOCATOR_RE


class IdentityBridgeError(Exception):
    """A named fail-closed refusal from the trusted identity seam."""

    def __init__(self, error_code: str, detail: str = "") -> None:
        self.error_code = error_code
        self.detail = detail
        super().__init__(f"{error_code}: {detail}" if detail else error_code)


def require_pathless_identity_response(value: Any) -> None:
    try:
        check_pathless(value, forbidden_keys=(), check_string_values=True)
    except PathLeakError as exc:
        raise IdentityBridgeError("bridge_path_leak", "bridge response contains a physical locator") from exc
