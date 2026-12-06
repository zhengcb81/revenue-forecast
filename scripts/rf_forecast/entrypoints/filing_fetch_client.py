from rf_forecast.entrypoints.startup import observe_owner_startup


if __name__ == "__main__":
    with observe_owner_startup("sources/filing_fetch_client.py"):
        from rf_forecast.sources.filing_fetch_client import console_entry as console_entry
        raise SystemExit(console_entry())
