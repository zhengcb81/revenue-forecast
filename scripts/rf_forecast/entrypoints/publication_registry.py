"""Start the publication_registry process under the RF observer."""

from rf_forecast.entrypoints.startup import observe_owner_startup

with observe_owner_startup("reporting/publication_registry.py"):
    from rf_forecast.reporting.publication_registry import console_entry as console_entry


if __name__ == "__main__":
    with observe_owner_startup("reporting/publication_registry.py"):
        raise SystemExit(console_entry())
