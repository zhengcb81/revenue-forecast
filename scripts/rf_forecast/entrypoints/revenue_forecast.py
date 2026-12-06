"""Start the revenue_forecast process under the RF observer."""

from rf_forecast.entrypoints.startup import observe_owner_startup

with observe_owner_startup("cli/revenue_forecast.py"):
    from rf_forecast.cli.revenue_forecast import console_entry as console_entry


if __name__ == "__main__":
    with observe_owner_startup("cli/revenue_forecast.py"):
        raise SystemExit(console_entry())
