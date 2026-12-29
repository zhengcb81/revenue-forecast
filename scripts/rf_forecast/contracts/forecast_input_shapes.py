"""Read typed fiscal period and list fields of the input document."""

from typing import Any

from rf_forecast.contracts.evidence import require


def parse_fiscal_year(value: str) -> int | None:
    """Parse 'FYyyyy' or 'yyyy' to integer year, or return None."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("FY") and len(value) == 6:
        try:
            return int(value[2:])
        except ValueError:
            return None
    if value.isdigit() and len(value) == 4:
        return int(value)
    return None


def validated_string_list(
    value: Any, field: str, minimum: int = 1, maximum: int | None = None
) -> list[str]:
    require(isinstance(value, list), f"{field} must be a list")
    if maximum is None:
        require(
            len(value) >= minimum,
            f"{field} must contain at least {minimum} item(s)",
        )
    else:
        require(
            minimum <= len(value) <= maximum,
            f"{field} must contain {minimum}-{maximum} items",
        )
    require(
        all(isinstance(item, str) and item.strip() for item in value),
        f"{field} must contain non-empty strings",
    )
    normalized = [item.strip() for item in value]
    require(
        len(normalized) == len(set(normalized)), f"{field} must not contain duplicates"
    )
    return normalized
