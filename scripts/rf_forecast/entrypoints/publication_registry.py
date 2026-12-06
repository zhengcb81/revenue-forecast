from rf_forecast.entrypoints.startup import observe_owner_startup


if __name__ == "__main__":
    with observe_owner_startup("reporting/publication_registry.py"):
        from rf_forecast.reporting.publication_registry import console_entry as console_entry
        raise SystemExit(console_entry())
