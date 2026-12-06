from rf_forecast.entrypoints.startup import observe_owner_startup


if __name__ == "__main__":
    with observe_owner_startup("cli/report_catalog_cli.py"):
        from rf_forecast.cli.report_catalog_cli import console_entry as console_entry
        raise SystemExit(console_entry())
