"""Stable checkout and skill entry for report_catalog_identity_resolver."""

from rf_forecast.observability.rf_cli_feedback import observe_startup


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        from rf_forecast.catalog.report_catalog_identity_resolver import console_entry
        raise SystemExit(console_entry())
