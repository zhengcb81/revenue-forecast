from rf_forecast.entrypoints.startup import observe_owner_startup


if __name__ == "__main__":
    with observe_owner_startup("sources/source_preparation.py"):
        from rf_forecast.sources.source_preparation import console_entry as console_entry
        raise SystemExit(console_entry())
