"""Attach the existing RF observer before resolving a business CLI."""

from rf_forecast.common.runtime_layout import package_directory
from rf_forecast.observability.rf_cli_feedback import observe_startup


def observe_owner_startup(relative_source: str, *, machine_stderr: bool = False):
    return observe_startup(
        str(package_directory() / relative_source), native_entry=True, machine_stderr=machine_stderr,
    )
