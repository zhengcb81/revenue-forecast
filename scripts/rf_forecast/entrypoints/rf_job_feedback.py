"""Start the rf_job_feedback process under the RF observer."""

from rf_forecast.entrypoints.startup import observe_owner_startup

with observe_owner_startup("observability/rf_job_feedback.py"):
    from rf_forecast.observability.rf_job_feedback import console_entry as console_entry


if __name__ == "__main__":
    with observe_owner_startup("observability/rf_job_feedback.py"):
        raise SystemExit(console_entry())
