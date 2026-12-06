from rf_forecast.entrypoints.startup import observe_owner_startup


if __name__ == "__main__":
    with observe_owner_startup("observability/rf_job_feedback.py"):
        from rf_forecast.observability.rf_job_feedback import console_entry as console_entry
        raise SystemExit(console_entry())
