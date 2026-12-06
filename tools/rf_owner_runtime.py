"""Compose RF's source-tree runtime for the published direct tool scripts."""

from contextlib import contextmanager
from pathlib import Path
import sys

# These tools also run before installation from a checkout. One composition
# point owns the existing scripts directory entry until package migration.
_SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from rf_forecast.observability.rf_cli_feedback import (  # noqa: E402
    DiagnosticParser as DiagnosticParser,
    Invocation as Invocation,
    exit_cli as exit_cli,
    observed_entry as observed_entry,
    observe_startup as observe_startup,
)
from rf_forecast.observability.rf_local_diagnostics import (  # noqa: E402
    child_traceback_facts as child_traceback_facts,
    record_local_error as record_local_error,
    traceback_facts as traceback_facts,
    warn_local_failure as warn_local_failure,
)


@contextmanager
def cli_bootstrap(source):
    """Install the owner's pre-import diagnostic boundary for one tool CLI run.

    Every published tool entry runs under this wrapper, so a failure while the
    business modules are being resolved still reaches RF's local diagnostics and
    the returning failure keeps its native code instead of surfacing as a bare
    traceback before any tool code exists.
    """
    with observe_startup(str(Path(source).resolve()), native_entry=True):
        yield

