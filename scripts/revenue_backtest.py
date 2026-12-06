"""Stable checkout and skill entry for revenue_backtest."""

from rf_forecast.observability.rf_cli_feedback import observe_startup


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        from rf_forecast.reporting.revenue_backtest import console_entry
        raise SystemExit(console_entry())
