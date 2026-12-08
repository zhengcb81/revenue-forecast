"""Compatibility command for the archived FC-505 replay."""

import sys

from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import cli_bootstrap
else:
    try:
        from rf_owner_runtime import cli_bootstrap
    except ModuleNotFoundError:
        # Isolated fixtures copy this tool on its own, with no RF runtime beside it.
        from contextlib import contextmanager

        @contextmanager
        def cli_bootstrap(source):
            print(f"note: RF runtime unavailable; {source} runs without diagnostics", file=sys.stderr)
            yield


def main() -> int:
    print(
        "FC-505 replay retired (fc505_replay_retired). "
        "See assurance/fc/FC-505/11_implementer_receipt.json for the historical result.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    with cli_bootstrap(__file__):
        raise SystemExit(main())
