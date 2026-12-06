"""Start the report_catalog_cli process under the RF observer."""

from rf_forecast.entrypoints.startup import observe_owner_startup

with observe_owner_startup("cli/report_catalog_cli.py"):
    from rf_forecast.cli.report_catalog_cli import console_entry as console_entry


if __name__ == "__main__":
    with observe_owner_startup("cli/report_catalog_cli.py"):
        raise SystemExit(console_entry())
