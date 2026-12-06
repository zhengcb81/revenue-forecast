"""Stable checkout and skill entry for narrative_source_preparation."""

from rf_forecast.observability.rf_cli_feedback import observe_startup


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True,
                     machine_stderr=True):
        from rf_forecast.cli.narrative_source_preparation import console_entry
        raise SystemExit(console_entry())
