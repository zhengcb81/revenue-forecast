"""Stable checkout and skill entry for report_catalog_verified_compare_cli."""

from rf_forecast.observability.rf_cli_feedback import observe_startup

with observe_startup(__file__, native_entry=__name__ == "__main__",
                     machine_stderr=True):
    from rf_forecast.cli.report_catalog_verified_compare_cli import console_entry


if __name__ == "__main__":
    raise SystemExit(console_entry())
