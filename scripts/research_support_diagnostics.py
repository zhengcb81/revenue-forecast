"""Stable checkout and skill entry for research_support_diagnostics."""

from rf_forecast.observability.rf_cli_feedback import observe_startup


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        from rf_forecast.cli.research_support_diagnostics import console_entry
        raise SystemExit(console_entry())
