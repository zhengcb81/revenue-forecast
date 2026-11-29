"""Stable checkout and skill entry for generate_input_template."""

from rf_forecast.observability.rf_cli_feedback import observe_startup

with observe_startup(__file__, native_entry=__name__ == "__main__"):
    from rf_forecast.cli.generate_input_template import console_entry


if __name__ == "__main__":
    raise SystemExit(console_entry())
