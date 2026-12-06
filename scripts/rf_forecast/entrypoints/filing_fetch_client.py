"""Start the filing_fetch_client process under the RF observer."""

from rf_forecast.entrypoints.startup import observe_owner_startup

with observe_owner_startup("sources/filing_fetch_client.py"):
    from rf_forecast.sources.filing_fetch_client import console_entry as console_entry


if __name__ == "__main__":
    with observe_owner_startup("sources/filing_fetch_client.py"):
        raise SystemExit(console_entry())
