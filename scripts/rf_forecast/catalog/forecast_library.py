"""Read-only, pathless auto-indexer over ALL revenue-forecast publications.

Automatically discovers and indexes every validated formal forecast under:
  1. ``<owner_root>/output/<run_dir>/forecast.json`` (with optional
     ``snapshot.json`` and ``forecast.md``), and
  2. ``<owner_root>/artifacts/report_catalog/catalog.jsonl`` (historical
     catalog-admitted runs, deduplicated by ``result_sha256``).

Cached by directory/file ``(rel_path, size, mtime_ns)`` signature so repeated
reads take <2 ms while newly completed forecasts appear automatically on the
next request with zero manual registration or server restart.

Never executes forecast calculations, writes files, or leaks filesystem paths.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from pathlib import Path
from typing import Any, Mapping

from rf_forecast.catalog.report_catalog import ReportCatalog
from rf_forecast.catalog.report_catalog_common import CatalogError, assert_pathless

LIBRARY_SCHEMA_VERSION = "rf-forecast-library/1"
LIBRARY_DETAIL_SCHEMA_VERSION = "rf-forecast-library-detail/1"

_FALLBACK_MODELS = frozenset({"direct_growth", "direct_revenue"})

_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s,;\"'<>()\[\]{}]+")
_UNC_PATH_RE = re.compile(r"\\\\[^\s,;\"'<>()\[\]{}]*")
_FILE_URI_RE = re.compile(r"\bfile://[^\s,;\"'<>()\[\]{}]+", re.IGNORECASE)
_POSIX_ABS_RE = re.compile(
    r"/(?:Users|home|tmp|var|opt|etc|mnt|private|root|srv|Volumes)/[^\s,;\"'<>()\[\]{}]+"
)

_TICKER_SUFFIX_RE = re.compile(r"\b(\d{6}\.(?:SH|SZ|BJ)|\d{4,5}\.HK|[A-Z]{1,6}\.(?:L|PA|DE|AS|SW|MI|MC|TO|T))\b", re.IGNORECASE)
_EXCHANGE_TICKER_RE = re.compile(
    r"\b(NYSE|NASDAQ|LSE|XETRA|Euronext(?:\s+Paris)?|HKEX|SSE|SZSE|TSE)\s*:\s*([A-Z0-9][A-Z0-9.\-]{0,11})\b",
    re.IGNORECASE,
)
_SLUG_CN_RE = re.compile(r"(?:^|-)(\d{6})(sh|sz|bj)(?:-|$)", re.IGNORECASE)
_SLUG_HK_RE = re.compile(r"(?:^|-)(\d{4,5})hk(?:-|$)", re.IGNORECASE)
_SLUG_US_PREFIX_RE = re.compile(r"^([a-z]{1,5})-20\d{2}-\d{2}-\d{2}", re.IGNORECASE)
_SYNTHETIC_RE = re.compile(r"\b(?:synthetic|fixture|smoke|e2e|demo[-_]?company|test[-_]?company)\b", re.IGNORECASE)
_QUEUE_ROW_RE = re.compile(
    r"^\|\s*(\d+)\s*\|\s*\[[xX ]\]\s*\|\s*#?\d+\s*\|\s*`([^`]+)`\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([0-9.]+)\s*\|"
)

_MARKET_LABELS: dict[str, str] = {
    "US": "美股",
    "CN": "A股",
    "HK": "港股",
    "EU_GLOBAL": "欧亚全球",
    "OTHER": "其他",
}

_MARKET_FROM_QUEUE: dict[str, str] = {
    "美股": "US",
    "A股": "CN",
    "港股": "HK",
    "欧亚全球": "EU_GLOBAL",
}

_EXPLICIT_SLUG_TICKERS: dict[str, tuple[str, str]] = {
    "visa": ("V", "US"),
    "wise": ("WSE", "EU_GLOBAL"),
}


def _as_map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    return num if math.isfinite(num) else None


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _sanitize_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = _FILE_URI_RE.sub("[redacted-path]", value)
    text = _WIN_PATH_RE.sub("[redacted-path]", text)
    text = _UNC_PATH_RE.sub("[redacted-path]", text)
    text = _POSIX_ABS_RE.sub("[redacted-path]", text)
    text = text.replace("\\\\", "/")
    return text.strip()


def _sanitize_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    out: list[str] = []
    for item in values:
        cleaned = _sanitize_text(item)
        if cleaned:
            out.append(cleaned)
    return out


def _safe_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if cleaned.lower().startswith(("https://", "http://")):
        return cleaned
    return None


def _normalize_currency(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "UNKNOWN"
    code = value.strip().upper()
    if code == "RMB":
        return "CNY"
    return code


def _normalize_ticker_key(ticker: str) -> str:
    return ticker.strip().upper()


def _parse_planning_queue(owner_root: Path) -> dict[str, dict[str, Any]]:
    """Optionally enrich summaries with P0-P3 queue metadata from PLANNING_STATUS.md."""
    queue_file = owner_root / "PLANNING_STATUS.md"
    if not queue_file.is_file():
        return {}
    try:
        text = queue_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    current_tier: str | None = None
    mapping: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("### P0"):
            current_tier = "P0"
            continue
        if stripped.startswith("### P1"):
            current_tier = "P1"
            continue
        if stripped.startswith("### P2"):
            current_tier = "P2"
            continue
        if stripped.startswith("### P3"):
            current_tier = "P3"
            continue
        match = _QUEUE_ROW_RE.match(stripped)
        if not match:
            continue
        rank_num = int(match.group(1))
        raw_ticker = match.group(2).strip().upper()
        zh_name = match.group(3).strip()
        market_zh = match.group(4).strip()
        iqs_tier = match.group(5).strip()
        iqs_quality = _finite(float(match.group(6)))
        entry = {
            "queue_rank": rank_num,
            "queue_tier": current_tier,
            "display_name_zh": zh_name,
            "queue_market": _MARKET_FROM_QUEUE.get(market_zh),
            "iqs_tier": iqs_tier,
            "iqs_quality_score": iqs_quality,
            "queue_ticker": raw_ticker,
        }
        mapping[raw_ticker] = entry
        base_token = raw_ticker.split(".")[0]
        if base_token and base_token not in mapping:
            mapping[base_token] = entry
        if zh_name and zh_name not in mapping:
            mapping[zh_name] = entry
    # Alias Wise NASDAQ WSE <-> LSE WISE.L if WISE.L is in queue
    if "WISE.L" in mapping and "WSE" not in mapping:
        mapping["WSE"] = mapping["WISE.L"]
    return mapping


def _infer_ticker_and_market(
    company_name: str,
    folder_slug: str | None,
    currency: str,
    sources: list[Any],
    catalog_meta: Mapping[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Deterministically infer canonical ticker and market group."""
    # 1. Explicit catalog identity binding if present
    if catalog_meta:
        sbie = catalog_meta.get("source_bound_identity_evidence")
        if isinstance(sbie, Mapping):
            src_mkt = sbie.get("source_market") or (
                sbie.get("source_binding", {}).get("market")
                if isinstance(sbie.get("source_binding"), Mapping)
                else None
            )
            src_sec = sbie.get("source_security_id") or (
                sbie.get("source_binding", {}).get("ticker")
                if isinstance(sbie.get("source_binding"), Mapping)
                else None
            )
            if isinstance(src_sec, str) and src_sec.strip():
                sec = src_sec.strip().upper()
                if src_mkt == "CN":
                    suffix = ".SH" if sec.startswith(("6", "9")) else (".BJ" if sec.startswith(("4", "8")) else ".SZ")
                    ticker = sec if "." in sec else f"{sec}{suffix}"
                    return ticker, "CN"
                if src_mkt == "HK":
                    ticker = sec if "." in sec else f"{sec.zfill(5)}.HK"
                    return ticker, "HK"
                if src_mkt == "US":
                    return sec, "US"

    # 2. Folder slug explicit CN/HK code takes precedence for dual-listed stocks (e.g. fuyao-03606hk, yumc-09987hk)
    if folder_slug:
        m_cn = _SLUG_CN_RE.search(folder_slug)
        if m_cn:
            return f"{m_cn.group(1)}.{m_cn.group(2).upper()}", "CN"
        m_hk = _SLUG_HK_RE.search(folder_slug)
        if m_hk:
            return f"{m_hk.group(1).zfill(5)}.HK", "HK"

    # 3. Explicit suffixed ticker in company_name (e.g. 600989.SH, 01651.HK, DSY.PA, EUZ.DE)
    m_suf = _TICKER_SUFFIX_RE.search(company_name)
    if m_suf:
        tok = m_suf.group(1).upper()
        if tok.endswith((".SH", ".SZ", ".BJ")):
            return tok, "CN"
        if tok.endswith(".HK"):
            code = tok[:-3].zfill(5)
            return f"{code}.HK", "HK"
        return tok, "EU_GLOBAL"

    # 4. Explicit Exchange: Ticker in company_name (e.g. NYSE: V, NASDAQ: MSFT, LSE: LSEG)
    m_ex = _EXCHANGE_TICKER_RE.search(company_name)
    if m_ex:
        exch = m_ex.group(1).upper()
        tok = m_ex.group(2).upper()
        if exch in {"NYSE", "NASDAQ"}:
            return tok, "US"
        if exch == "LSE":
            return (tok if tok.endswith(".L") else f"{tok}.L"), "EU_GLOBAL"
        if exch in {"XETRA"} or exch.startswith("EURONEXT") or exch == "TSE":
            return tok, "EU_GLOBAL"
        if exch == "HKEX":
            return (tok if tok.endswith(".HK") else f"{tok.zfill(5)}.HK"), "HK"
        if exch in {"SSE", "SZSE"}:
            return tok, "CN"

    # 5. Folder slug prefix (e.g. isrg-2026-12-28-v1 -> ISRG, spgi-... -> SPGI, visa-... -> V, wise-... -> WSE)
    if folder_slug:
        m_us = _SLUG_US_PREFIX_RE.match(folder_slug)
        if m_us:
            prefix = m_us.group(1).lower()
            if prefix in _EXPLICIT_SLUG_TICKERS:
                return _EXPLICIT_SLUG_TICKERS[prefix]
            # Infer market from source URLs or currency
            market = _infer_market_from_sources_or_currency(sources, currency)
            return prefix.upper(), market

    return None, _infer_market_from_sources_or_currency(sources, currency)


def _infer_market_from_sources_or_currency(sources: list[Any], currency: str) -> str:
    urls = " ".join(
        str(src.get("url", "")) for src in sources if isinstance(src, Mapping)
    ).lower()
    if "cninfo.com.cn" in urls or "sse.com.cn" in urls or "szse.cn" in urls:
        return "CN"
    if "hkexnews.hk" in urls:
        return "HK"
    if "sec.gov" in urls:
        return "US"
    if currency in {"EUR", "GBP", "CHF", "JPY", "DKK", "SEK", "NOK"}:
        return "EU_GLOBAL"
    if currency == "HKD":
        return "HK"
    if currency in {"CNY", "RMB"}:
        return "CN"
    if currency == "USD":
        return "US"
    return "OTHER"


def _growth_tier(cagr: float | None) -> str:
    if cagr is None:
        return "unknown"
    if cagr >= 0.15:
        return "high"
    if cagr >= 0.08:
        return "solid"
    if cagr >= 0.03:
        return "moderate"
    return "low"


def _explicit_model_stats(fc: Mapping[str, Any]) -> tuple[float, list[str]]:
    segments = fc.get("segments")
    if not isinstance(segments, list) or not segments:
        return 0.0, []
    total_term = 0.0
    explicit_term = 0.0
    models: set[str] = set()
    for seg in segments:
        if not isinstance(seg, Mapping):
            continue
        base_sc = seg.get("scenarios", {}).get("base") if isinstance(seg.get("scenarios"), Mapping) else None
        if not isinstance(base_sc, Mapping):
            continue
        model = str(base_sc.get("model") or "")
        rev_map = base_sc.get("effective_revenue") or base_sc.get("recognized_revenue") or {}
        if isinstance(rev_map, Mapping) and rev_map:
            last_val = _finite(list(rev_map.values())[-1])
        else:
            last_val = _finite(seg.get("base_revenue"))
        weight = abs(last_val) if last_val is not None else 0.0
        total_term += weight
        if model and model not in _FALLBACK_MODELS:
            explicit_term += weight
            models.add(model)
    share = 0.0 if total_term == 0.0 else explicit_term / total_term
    return round(share, 6), sorted(models)


def _extract_scenario_block(sc_data: Any) -> dict[str, Any]:
    if not isinstance(sc_data, Mapping):
        return {
            "annual_revenue": {},
            "annual_growth": {},
            "terminal_revenue": None,
            "cagr": None,
            "incremental_revenue": None,
            "adjustment_total": {},
        }
    ann_rev = {
        str(k): _finite(v)
        for k, v in (sc_data.get("annual_revenue") or {}).items()
    } if isinstance(sc_data.get("annual_revenue"), Mapping) else {}
    ann_gro = {
        str(k): _finite(v)
        for k, v in (sc_data.get("annual_growth") or {}).items()
    } if isinstance(sc_data.get("annual_growth"), Mapping) else {}
    adj_tot = {
        str(k): _finite(v)
        for k, v in (sc_data.get("adjustment_total") or {}).items()
    } if isinstance(sc_data.get("adjustment_total"), Mapping) else {}
    term = _finite(sc_data.get("terminal_revenue"))
    if term is None and ann_rev:
        vals = [v for v in ann_rev.values() if v is not None]
        term = vals[-1] if vals else None
    return {
        "annual_revenue": ann_rev,
        "annual_growth": ann_gro,
        "terminal_revenue": term,
        "cagr": _finite(sc_data.get("cagr")),
        "incremental_revenue": _finite(sc_data.get("incremental_revenue")),
        "adjustment_total": adj_tot,
    }


def _build_summary(
    fc: Mapping[str, Any],
    *,
    report_id: str,
    source_origin: str,
    folder_slug: str | None,
    has_snapshot: bool,
    snapshot_id: str | None,
    has_markdown: bool,
    queue_map: Mapping[str, Mapping[str, Any]],
    catalog_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    raw_company = _sanitize_text(fc.get("company_name")) or "Unknown Company"
    currency = _normalize_currency(fc.get("currency"))
    unit = _sanitize_text(fc.get("unit")) or "million"
    sources = _as_list(fc.get("sources"))
    ticker, market = _infer_ticker_and_market(
        raw_company, folder_slug, currency, sources, catalog_meta=catalog_meta,
    )

    queue_info: Mapping[str, Any] | None = None
    if ticker:
        queue_info = queue_map.get(_normalize_ticker_key(ticker)) or queue_map.get(
            _normalize_ticker_key(ticker.split(".")[0])
        )
    if queue_info is None:
        queue_info = queue_map.get(raw_company.strip())
        if queue_info is None:
            for _q_key, q_val in queue_map.items():
                zh_cand = q_val.get("display_name_zh")
                if isinstance(zh_cand, str) and len(zh_cand) >= 2 and zh_cand in raw_company:
                    queue_info = q_val
                    break
    if queue_info is not None:
        if not ticker and isinstance(queue_info.get("queue_ticker"), str):
            ticker = str(queue_info["queue_ticker"])
        if isinstance(queue_info.get("queue_market"), str):
            market = str(queue_info["queue_market"])

    display_name = raw_company
    if queue_info and isinstance(queue_info.get("display_name_zh"), str):
        zh = str(queue_info["display_name_zh"])
        if zh:
            display_name = zh

    forecast_years = [
        y for y in _as_list(fc.get("forecast_years"))
        if isinstance(y, int) and not isinstance(y, bool)
    ]
    horizon_label = (
        f"FY{forecast_years[0]}-{forecast_years[-1]}"
        if forecast_years
        else "未知"
    )
    base_year = _opt_int(fc.get("base_year"))
    base_revenue = _finite(fc.get("base_revenue"))

    cf = _as_map(fc.get("consolidated_forecast"))
    low_sc = _extract_scenario_block(cf.get("low"))
    base_sc = _extract_scenario_block(cf.get("base"))
    high_sc = _extract_scenario_block(cf.get("high"))

    low_cagr = low_sc["cagr"]
    base_cagr = base_sc["cagr"]
    high_cagr = high_sc["cagr"]
    spread = (
        round(high_cagr - low_cagr, 6)
        if high_cagr is not None and low_cagr is not None
        else None
    )

    base_y1_growth: float | None = None
    if forecast_years and str(forecast_years[0]) in base_sc["annual_growth"]:
        base_y1_growth = base_sc["annual_growth"][str(forecast_years[0])]

    explicit_share, explicit_models = _explicit_model_stats(fc)

    conf = _as_map(fc.get("confidence"))
    conf_score = _finite(conf.get("score"))
    conf_rating = _sanitize_text(conf.get("rating"))

    gda = _as_map(fc.get("growth_driver_analysis"))
    top_drivers = _as_list(gda.get("top_drivers"))
    headwinds = _as_list(gda.get("headwinds"))
    all_drivers = _as_list(gda.get("drivers"))
    top_driver_title = (
        _sanitize_text(top_drivers[0].get("title"))
        if top_drivers and isinstance(top_drivers[0], Mapping)
        else (
            _sanitize_text(all_drivers[0].get("title"))
            if all_drivers and isinstance(all_drivers[0], Mapping)
            else None
        )
    )
    top_headwind_title = (
        _sanitize_text(headwinds[0].get("title"))
        if headwinds and isinstance(headwinds[0], Mapping)
        else None
    )

    mtc = _as_map(fc.get("management_target_coverage"))
    targets = _as_list(mtc.get("targets"))

    sens = _as_list(fc.get("sensitivities"))
    sorted_sens = sorted(
        [s for s in sens if isinstance(s, Mapping)],
        key=lambda s: _finite(s.get("max_absolute_terminal_impact")) or 0.0,
        reverse=True,
    )
    top_sens_name = _sanitize_text(sorted_sens[0].get("name")) if sorted_sens else None
    top_sens_pct = _finite(sorted_sens[0].get("max_relative_terminal_impact")) if sorted_sens else None

    data_gaps = _as_list(fc.get("data_gaps"))
    segments = _as_list(fc.get("segments"))

    synth_haystack = " ".join(
        filter(None, [raw_company, folder_slug, _sanitize_text(fc.get("forecast_version"))])
    )
    is_synthetic = bool(_SYNTHETIC_RE.search(synth_haystack))

    entity_id: str | None = None
    if catalog_meta:
        comp_meta = _as_map(catalog_meta.get("company"))
        raw_eid = comp_meta.get("entity_id")
        if isinstance(raw_eid, str) and raw_eid.strip():
            entity_id = raw_eid.strip()

    wcr = _as_map(fc.get("workflow_compliance_receipt"))
    formal_mode = _sanitize_text(wcr.get("formal_output_mode")) or "formal"

    return {
        "report_id": report_id,
        "source_origin": source_origin,
        "entity_id": entity_id,
        "company_name": raw_company,
        "display_name": display_name,
        "ticker": ticker,
        "market": market,
        "market_label": _MARKET_LABELS.get(market, "其他"),
        "currency": currency,
        "unit": unit,
        "fiscal_year_end": _sanitize_text(fc.get("fiscal_year_end")),
        "as_of_date": _sanitize_text(fc.get("as_of_date")),
        "forecast_version": _sanitize_text(fc.get("forecast_version")),
        "schema_version": _sanitize_text(fc.get("schema_version")),
        "engine_version": _sanitize_text(fc.get("engine_version")),
        "result_sha256": _sanitize_text(fc.get("result_sha256")),
        "snapshot_id": snapshot_id,
        "has_snapshot": has_snapshot,
        "has_markdown": has_markdown,
        "formal_output_mode": formal_mode,
        "is_synthetic": is_synthetic,
        "base_year": base_year,
        "forecast_years": forecast_years,
        "horizon_label": horizon_label,
        "base_revenue": base_revenue,
        "low_terminal_revenue": low_sc["terminal_revenue"],
        "base_terminal_revenue": base_sc["terminal_revenue"],
        "high_terminal_revenue": high_sc["terminal_revenue"],
        "base_incremental_revenue": base_sc["incremental_revenue"],
        "low_cagr": low_cagr,
        "base_cagr": base_cagr,
        "high_cagr": high_cagr,
        "scenario_spread_cagr": spread,
        "base_y1_growth": base_y1_growth,
        "growth_tier": _growth_tier(base_cagr),
        "segment_count": len(segments),
        "explicit_model_share": explicit_share,
        "explicit_models": explicit_models,
        "confidence_score": conf_score,
        "confidence_rating": conf_rating,
        "driver_count": len(all_drivers),
        "positive_driver_count": len(top_drivers),
        "headwind_count": len(headwinds),
        "top_driver_title": top_driver_title,
        "top_headwind_title": top_headwind_title,
        "target_count": len(targets),
        "sensitivity_count": len(sorted_sens),
        "top_sensitivity_name": top_sens_name,
        "top_sensitivity_pct": top_sens_pct,
        "data_gap_count": len(data_gaps),
        "queue_tier": str(queue_info["queue_tier"]) if queue_info and queue_info.get("queue_tier") else None,
        "queue_rank": _opt_int(queue_info.get("queue_rank")) if queue_info else None,
        "iqs_tier": str(queue_info["iqs_tier"]) if queue_info and queue_info.get("iqs_tier") else None,
        "iqs_quality_score": _finite(queue_info.get("iqs_quality_score")) if queue_info else None,
    }


def _build_detail(
    fc: Mapping[str, Any],
    summary: dict[str, Any],
    markdown: str | None,
) -> dict[str, Any]:
    # 1. Historical revenue
    hist_raw = _as_list(fc.get("historical_revenue"))
    hist_sorted = sorted(
        [h for h in hist_raw if isinstance(h, Mapping) and _opt_int(h.get("year")) is not None],
        key=lambda h: int(h["year"]),
    )
    historical: list[dict[str, Any]] = []
    prev_val: float | None = None
    for row in hist_sorted:
        yr = int(row["year"])
        val = _finite(row.get("value"))
        yoy = (
            (val - prev_val) / abs(prev_val)
            if val is not None and prev_val is not None and prev_val != 0
            else None
        )
        historical.append({"year": yr, "revenue": val, "yoy_growth": yoy})
        prev_val = val

    # 2. Consolidated scenarios
    cf = _as_map(fc.get("consolidated_forecast"))
    consolidated_scenarios = {
        sc: _extract_scenario_block(cf.get(sc)) for sc in ("low", "base", "high")
    }
    base_term_total = consolidated_scenarios["base"]["terminal_revenue"]

    # 3. Segments
    segments_out: list[dict[str, Any]] = []
    for seg in _as_list(fc.get("segments")):
        if not isinstance(seg, Mapping):
            continue
        sc_map = _as_map(seg.get("scenarios"))
        base_seg = _as_map(sc_map.get("base"))
        low_seg = _as_map(sc_map.get("low"))
        high_seg = _as_map(sc_map.get("high"))
        model = _sanitize_text(base_seg.get("model")) or "unknown"

        def _seg_path(block: Mapping[str, Any]) -> dict[str, float | None]:
            raw_map = block.get("effective_revenue") or block.get("recognized_revenue") or {}
            if not isinstance(raw_map, Mapping):
                return {}
            return {str(k): _finite(v) for k, v in raw_map.items()}

        low_path = _seg_path(low_seg)
        base_path = _seg_path(base_seg)
        high_path = _seg_path(high_seg)
        seg_base_rev = _finite(seg.get("base_revenue"))
        base_vals = [v for v in base_path.values() if v is not None]
        seg_base_term = base_vals[-1] if base_vals else None
        seg_base_inc = (
            seg_base_term - seg_base_rev
            if seg_base_term is not None and seg_base_rev is not None
            else None
        )
        n_years = len(base_path)
        seg_base_cagr: float | None = None
        if (
            n_years > 0
            and seg_base_rev is not None
            and seg_base_rev > 0
            and seg_base_term is not None
            and seg_base_term > 0
        ):
            seg_base_cagr = (seg_base_term / seg_base_rev) ** (1.0 / n_years) - 1.0
        seg_share = (
            seg_base_term / base_term_total
            if seg_base_term is not None and base_term_total is not None and base_term_total != 0
            else None
        )
        recog = _as_map(seg.get("recognition"))
        segments_out.append({
            "name": _sanitize_text(seg.get("name")) or "Segment",
            "model": model,
            "is_explicit": model not in _FALLBACK_MODELS and model != "unknown",
            "base_revenue": seg_base_rev,
            "recognition_timing": _sanitize_text(recog.get("timing")),
            "recognition_presentation": _sanitize_text(recog.get("presentation")),
            "low_annual": low_path,
            "base_annual": base_path,
            "high_annual": high_path,
            "base_terminal": seg_base_term,
            "base_increment": seg_base_inc,
            "base_cagr": seg_base_cagr,
            "base_terminal_share": seg_share,
        })

    # 4. Company-level adjustments (base scenario bridge)
    adjustments_out: list[dict[str, Any]] = []
    base_cf = _as_map(cf.get("base"))
    for adj in _as_list(base_cf.get("adjustment_bridge")):
        if not isinstance(adj, Mapping):
            continue
        ann = adj.get("annual_revenue") or adj.get("annual_amount") or {}
        adjustments_out.append({
            "name": _sanitize_text(adj.get("name") or adj.get("adjustment_id")) or "Adjustment",
            "kind": _sanitize_text(adj.get("kind") or adj.get("adjustment_type")),
            "annual_amount": (
                {str(k): _finite(v) for k, v in ann.items()}
                if isinstance(ann, Mapping)
                else {}
            ),
        })

    # 5. Growth drivers (positive + headwinds)
    gda = _as_map(fc.get("growth_driver_analysis"))
    drivers_out: list[dict[str, Any]] = []
    for drv in _as_list(gda.get("drivers")):
        if not isinstance(drv, Mapping):
            continue
        est_inc = _finite(drv.get("estimated_base_terminal_increment"))
        direction = "headwind" if est_inc is not None and est_inc < 0 else "positive"
        contrary = [
            _sanitize_text(node.get("conclusion"))
            for node in _as_list(drv.get("evidence_nodes"))
            if isinstance(node, Mapping) and node.get("inference_distance") == "contrary"
        ]
        drivers_out.append({
            "driver_id": _sanitize_text(drv.get("driver_id")) or "driver",
            "title": _sanitize_text(drv.get("title")) or "Driver",
            "thesis": _sanitize_text(drv.get("thesis")) or "",
            "direction": direction,
            "persistence": _sanitize_text(drv.get("persistence")),
            "evidence_status": _sanitize_text(drv.get("evidence_status")),
            "estimated_base_terminal_increment": est_inc,
            "share_of_positive_driver_increment": _finite(drv.get("share_of_positive_driver_increment")),
            "causal_chain": _sanitize_str_list(drv.get("causal_chain")),
            "leading_indicators": _sanitize_str_list(drv.get("leading_indicators")),
            "falsifiers": _sanitize_str_list(drv.get("falsifiers")),
            "contrary_conclusions": [c for c in contrary if c],
        })
    drivers_out.sort(
        key=lambda d: (
            0 if d["direction"] == "positive" else 1,
            -(abs(d["estimated_base_terminal_increment"]) if d["estimated_base_terminal_increment"] is not None else 0.0),
        )
    )

    # 6. Management targets & official communication coverage
    mtc = _as_map(fc.get("management_target_coverage"))
    targets_out: list[dict[str, Any]] = []
    for tgt in _as_list(mtc.get("targets")):
        if not isinstance(tgt, Mapping):
            continue
        sc_comp = _as_map(tgt.get("scenario_comparison"))
        attainment: dict[str, dict[str, Any]] = {}
        for sc_name in ("low", "base", "high"):
            row_sc = sc_comp.get(sc_name)
            if isinstance(row_sc, Mapping):
                attainment[sc_name] = {
                    "modeled_value": _finite(row_sc.get("modeled_value")),
                    "target_value": _finite(row_sc.get("target_value")),
                    "attainment_ratio": _finite(row_sc.get("attainment_ratio")),
                    "meets_target": row_sc.get("meets_target") if isinstance(row_sc.get("meets_target"), bool) else None,
                }
        targets_out.append({
            "target_id": _sanitize_text(tgt.get("target_id")) or "target",
            "statement": _sanitize_text(tgt.get("statement")) or "",
            "metric_name": _sanitize_text(tgt.get("metric_name")),
            "target_period": _sanitize_text(tgt.get("target_period")),
            "treatment": _sanitize_text(tgt.get("treatment")),
            "commitment_strength": _sanitize_text(tgt.get("commitment_strength")),
            "comparison": _sanitize_text(tgt.get("comparison")),
            "comparison_value": _finite(tgt.get("comparison_value")),
            "perimeter_status": _sanitize_text(tgt.get("perimeter_status")),
            "rationale": _sanitize_text(tgt.get("rationale")),
            "scenario_attainment": attainment,
        })

    comms_out: list[dict[str, Any]] = []
    for comm in _as_list(mtc.get("communications")):
        if not isinstance(comm, Mapping):
            continue
        comms_out.append({
            "category": _sanitize_text(comm.get("category")) or "unknown",
            "status": _sanitize_text(comm.get("status")) or "unknown",
            "notes": _sanitize_text(comm.get("notes") or comm.get("reason") or comm.get("summary")),
        })

    # 7. Sensitivities
    sens_out: list[dict[str, Any]] = []
    for item in _as_list(fc.get("sensitivities")):
        if not isinstance(item, Mapping):
            continue
        base_rev = _finite(item.get("baseline_terminal_revenue"))
        down_rev = _finite(item.get("down_terminal_revenue"))
        up_rev = _finite(item.get("up_terminal_revenue"))
        down_delta = (down_rev - base_rev) if (down_rev is not None and base_rev is not None) else None
        up_delta = (up_rev - base_rev) if (up_rev is not None and base_rev is not None) else None
        down_pct = (down_delta / base_rev) if (down_delta is not None and base_rev is not None and base_rev != 0.0) else None
        up_pct = (up_delta / base_rev) if (up_delta is not None and base_rev is not None and base_rev != 0.0) else None
        sens_out.append({
            "name": _sanitize_text(item.get("name")) or _sanitize_text(item.get("parameter_id")) or "Sensitivity",
            "parameter_id": _sanitize_text(item.get("parameter_id")) or "",
            "shock_type": _sanitize_text(item.get("shock_type")),
            "shock_value": _finite(item.get("shock_value")),
            "baseline_terminal_revenue": base_rev,
            "down_terminal_revenue": down_rev,
            "up_terminal_revenue": up_rev,
            "down_delta": down_delta,
            "up_delta": up_delta,
            "down_pct": down_pct,
            "up_pct": up_pct,
            "max_absolute_terminal_impact": _finite(item.get("max_absolute_terminal_impact")),
            "max_relative_terminal_impact": _finite(item.get("max_relative_terminal_impact")),
        })
    sens_out.sort(key=lambda s: s["max_absolute_terminal_impact"] or 0.0, reverse=True)

    # 8. Confidence
    conf = _as_map(fc.get("confidence"))
    raw_comps = _as_map(conf.get("components"))
    raw_gates = _as_map(conf.get("quality_gates"))
    confidence_out = {
        "score": _finite(conf.get("score")),
        "rating": _sanitize_text(conf.get("rating")),
        "calculation_version": _sanitize_text(conf.get("calculation_version")),
        "driver_evidence_coverage": _finite(conf.get("driver_evidence_coverage")),
        "sensitivity_concentration": _finite(conf.get("sensitivity_concentration")),
        "components": {str(k): _finite(v) for k, v in raw_comps.items()},
        "quality_gates": {str(k): bool(v) for k, v in raw_gates.items()},
        "limitations": _sanitize_str_list(conf.get("limitations")),
    }

    # 9. Research coverage (9 dimensions)
    rc = _as_map(fc.get("research_coverage"))
    research_out: list[dict[str, Any]] = []
    for dim in _as_list(rc.get("dimensions")):
        if not isinstance(dim, Mapping):
            continue
        research_out.append({
            "dimension": _sanitize_text(dim.get("dimension")) or "unknown",
            "status": _sanitize_text(dim.get("status")) or "unknown",
            "conclusion": _sanitize_text(dim.get("conclusion")) or "",
        })

    # 10. Sources summary (pathless)
    sources_out: list[dict[str, Any]] = []
    for src in _as_list(fc.get("sources")):
        if not isinstance(src, Mapping):
            continue
        sources_out.append({
            "source_id": _sanitize_text(src.get("source_id")) or "",
            "title": _sanitize_text(src.get("title")) or "Untitled source",
            "source_type": _sanitize_text(src.get("source_type")),
            "publisher": _sanitize_text(src.get("publisher")),
            "published_date": _sanitize_text(src.get("published_date")),
            "url": _safe_url(src.get("url")),
        })

    return {
        "summary": summary,
        "historical_revenue": historical,
        "consolidated_scenarios": consolidated_scenarios,
        "segments": segments_out,
        "adjustments": adjustments_out,
        "growth_drivers": drivers_out,
        "management_targets": targets_out,
        "communications": comms_out,
        "sensitivities": sens_out,
        "confidence": confidence_out,
        "research_coverage": research_out,
        "data_gaps": _sanitize_str_list(fc.get("data_gaps")),
        "sources": sources_out,
        "markdown": _sanitize_text(markdown) if markdown is not None else None,
    }


class _Locator:
    __slots__ = ("forecast_path", "markdown_path", "summary")

    def __init__(
        self,
        *,
        forecast_path: Path,
        markdown_path: Path | None,
        summary: dict[str, Any],
    ) -> None:
        self.forecast_path = forecast_path
        self.markdown_path = markdown_path
        self.summary = summary


class ForecastLibrary:
    """Auto-discovering read-only index over output/ and ReportCatalog."""

    def __init__(self, root: Path, *, catalog: ReportCatalog | None = None) -> None:
        self.root = root.resolve()
        self._catalog = catalog
        self._lock = threading.RLock()
        self._signature: str | None = None
        self._revision: str = hashlib.sha256(b"empty").hexdigest()
        self._items: list[dict[str, Any]] = []
        self._locators: dict[str, _Locator] = {}
        self._detail_cache: dict[tuple[str, int, int], dict[str, Any]] = {}

    def _compute_signature(self) -> tuple[str, list[tuple[str, Path, Path | None, Path | None]]]:
        sig_parts: list[str] = []
        output_entries: list[tuple[str, Path, Path | None, Path | None]] = []

        output_dir = self.root / "output"
        if output_dir.is_dir():
            for child in sorted(output_dir.iterdir(), key=lambda p: p.name):
                if not child.is_dir() or child.is_symlink():
                    continue
                fj = child / "forecast.json"
                if not fj.is_file() or fj.is_symlink():
                    continue
                try:
                    st = fj.stat()
                except OSError:
                    continue
                md = child / "forecast.md"
                snap = child / "snapshot.json"
                md_path = md if md.is_file() and not md.is_symlink() else None
                snap_path = snap if snap.is_file() and not snap.is_symlink() else None
                md_sig = f"{md_path.stat().st_size}:{md_path.stat().st_mtime_ns}" if md_path else "none"
                snap_sig = f"{snap_path.stat().st_size}:{snap_path.stat().st_mtime_ns}" if snap_path else "none"
                sig_parts.append(f"out:{child.name}:{st.st_size}:{st.st_mtime_ns}:{md_sig}:{snap_sig}")
                output_entries.append((child.name, fj, md_path, snap_path))

        cat_file = self.root / "artifacts" / "report_catalog" / "catalog.jsonl"
        if cat_file.is_file():
            try:
                cst = cat_file.stat()
                sig_parts.append(f"cat:{cst.st_size}:{cst.st_mtime_ns}")
            except OSError:
                pass

        queue_file = self.root / "PLANNING_STATUS.md"
        if queue_file.is_file():
            try:
                qst = queue_file.stat()
                sig_parts.append(f"queue:{qst.st_size}:{qst.st_mtime_ns}")
            except OSError:
                pass

        digest = hashlib.sha256("\n".join(sig_parts).encode("utf-8")).hexdigest()
        return digest, output_entries

    def _refresh_locked(self) -> None:
        signature, output_entries = self._compute_signature()
        if signature == self._signature:
            return

        queue_map = _parse_planning_queue(self.root)
        items: list[dict[str, Any]] = []
        locators: dict[str, _Locator] = {}
        seen_result_shas: set[str] = set()

        # 1. Auto-discovered output/<dir>/forecast.json
        for folder_name, fj, md_path, snap_path in output_entries:
            try:
                fc = json.loads(fj.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(fc, Mapping) or "consolidated_forecast" not in fc:
                continue
            res_sha = fc.get("result_sha256")
            seed = res_sha if isinstance(res_sha, str) and res_sha else folder_name
            report_id = "rflib-" + hashlib.sha256(f"rf-output:{seed}".encode("utf-8")).hexdigest()[:16]
            snap_id: str | None = None
            if snap_path is not None:
                try:
                    snap_obj = json.loads(snap_path.read_text(encoding="utf-8"))
                    if isinstance(snap_obj, Mapping) and isinstance(snap_obj.get("snapshot_id"), str):
                        snap_id = snap_obj["snapshot_id"]
                except (OSError, ValueError):
                    pass
            summary = _build_summary(
                fc,
                report_id=report_id,
                source_origin="output_folder",
                folder_slug=folder_name,
                has_snapshot=snap_path is not None,
                snapshot_id=snap_id,
                has_markdown=md_path is not None,
                queue_map=queue_map,
            )
            items.append(summary)
            locators[report_id] = _Locator(
                forecast_path=fj,
                markdown_path=md_path,
                summary=summary,
            )
            if isinstance(res_sha, str) and res_sha:
                seen_result_shas.add(res_sha)

        # 2. Historical ReportCatalog (artifacts/report_catalog/catalog.jsonl)
        catalog = self._catalog
        if catalog is None:
            cat_dir = self.root / "artifacts" / "report_catalog"
            if cat_dir.is_dir():
                try:
                    catalog = ReportCatalog(root=self.root)
                except CatalogError:
                    catalog = None
        if catalog is not None:
            try:
                runs_idx, _attempts_idx, reports_idx, _rev = catalog.registered_snapshot()
            except (CatalogError, OSError, ValueError):
                runs_idx, reports_idx = {}, {}
            for rep_id, rep in reports_idx.items():
                if not isinstance(rep, Mapping) or rep_id in locators:
                    continue
                res_sha = rep.get("result_sha256")
                if isinstance(res_sha, str) and res_sha in seen_result_shas:
                    continue
                fa = rep.get("forecast_artifact")
                if not isinstance(fa, Mapping) or not isinstance(fa.get("relative_path"), str):
                    continue
                fpath = (self.root / fa["relative_path"]).resolve()
                if not fpath.is_relative_to(self.root) or not fpath.is_file():
                    continue
                try:
                    fc = json.loads(fpath.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(fc, Mapping) or "consolidated_forecast" not in fc:
                    continue
                md_path_cat: Path | None = None
                ma = rep.get("markdown_artifact")
                if isinstance(ma, Mapping) and isinstance(ma.get("relative_path"), str):
                    cand = (self.root / ma["relative_path"]).resolve()
                    if cand.is_relative_to(self.root) and cand.is_file():
                        md_path_cat = cand
                run_id = rep.get("run_id")
                run_meta = runs_idx.get(run_id) if isinstance(run_id, str) else None
                cat_meta: dict[str, Any] = {"company": rep.get("company")}
                if isinstance(run_meta, Mapping):
                    cat_meta["source_bound_identity_evidence"] = run_meta.get("source_bound_identity_evidence")
                snap_id_cat = rep.get("snapshot_id") if isinstance(rep.get("snapshot_id"), str) else None
                summary = _build_summary(
                    fc,
                    report_id=str(rep_id),
                    source_origin="report_catalog",
                    folder_slug=None,
                    has_snapshot=bool(snap_id_cat or rep.get("snapshot_artifact")),
                    snapshot_id=snap_id_cat,
                    has_markdown=md_path_cat is not None,
                    queue_map=queue_map,
                    catalog_meta=cat_meta,
                )
                items.append(summary)
                locators[str(rep_id)] = _Locator(
                    forecast_path=fpath,
                    markdown_path=md_path_cat,
                    summary=summary,
                )
                if isinstance(res_sha, str) and res_sha:
                    seen_result_shas.add(res_sha)

        # Default deterministic ordering: newest as_of_date desc, then queue_rank asc, then base_cagr desc
        items.sort(
            key=lambda it: (
                1 if it["is_synthetic"] else 0,
                -(int(it["as_of_date"].replace("-", "")) if it.get("as_of_date") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", it["as_of_date"]) else 0),
                it["queue_rank"] if it.get("queue_rank") is not None else 99999,
                -(it["base_cagr"] if it.get("base_cagr") is not None else -999.0),
                it["company_name"],
            )
        )

        self._signature = signature
        self._revision = signature
        self._items = items
        self._locators = locators
        self._detail_cache.clear()

    def list_library(self) -> dict[str, Any]:
        with self._lock:
            self._refresh_locked()
            real_items = [it for it in self._items if not it["is_synthetic"]]
            markets: dict[str, int] = {}
            currencies: dict[str, int] = {}
            horizons: dict[str, int] = {}
            queue_tiers: dict[str, int] = {}
            latest_as_of: str | None = None
            for it in real_items:
                m = str(it["market"])
                markets[m] = markets.get(m, 0) + 1
                c = str(it["currency"])
                currencies[c] = currencies.get(c, 0) + 1
                h = str(it["horizon_label"])
                horizons[h] = horizons.get(h, 0) + 1
                qt = it.get("queue_tier")
                if isinstance(qt, str) and qt:
                    queue_tiers[qt] = queue_tiers.get(qt, 0) + 1
                asof = it.get("as_of_date")
                if isinstance(asof, str) and (latest_as_of is None or asof > latest_as_of):
                    latest_as_of = asof

            payload = {
                "schema_version": LIBRARY_SCHEMA_VERSION,
                "catalog_revision": self._revision,
                "latest_as_of_date": latest_as_of,
                "total": len(self._items),
                "real_total": len(real_items),
                "facets": {
                    "markets": [
                        {"id": k, "label": _MARKET_LABELS.get(k, k), "count": v}
                        for k, v in sorted(markets.items(), key=lambda kv: (-kv[1], kv[0]))
                    ],
                    "currencies": [
                        {"id": k, "label": k, "count": v}
                        for k, v in sorted(currencies.items(), key=lambda kv: (-kv[1], kv[0]))
                    ],
                    "horizons": [
                        {"id": k, "label": k, "count": v}
                        for k, v in sorted(horizons.items(), key=lambda kv: (-kv[1], kv[0]))
                    ],
                    "queue_tiers": [
                        {"id": k, "label": k, "count": v}
                        for k, v in sorted(queue_tiers.items(), key=lambda kv: kv[0])
                    ],
                },
                "items": list(self._items),
            }
            assert_pathless(payload)
            return payload

    def get_library_report(self, report_id: str) -> dict[str, Any]:
        if not isinstance(report_id, str) or not report_id.strip():
            raise CatalogError("invalid_request", "report_id is required")
        with self._lock:
            self._refresh_locked()
            locator = self._locators.get(report_id)
            if locator is None:
                raise CatalogError("not_found", f"unknown forecast library report: {report_id}")
            try:
                st = locator.forecast_path.stat()
            except OSError as exc:
                raise CatalogError("artifact_unavailable", "forecast artifact is unreadable") from exc
            cache_key = (report_id, st.st_size, st.st_mtime_ns)
            cached = self._detail_cache.get(cache_key)
            if cached is not None:
                return cached
            try:
                fc = json.loads(locator.forecast_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise CatalogError("artifact_unavailable", "forecast artifact could not be decoded") from exc
            markdown: str | None = None
            if locator.markdown_path is not None:
                try:
                    markdown = locator.markdown_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    markdown = None
            detail_body = _build_detail(fc, locator.summary, markdown)
            payload = {
                "schema_version": LIBRARY_DETAIL_SCHEMA_VERSION,
                "catalog_revision": self._revision,
                "report_id": report_id,
                **detail_body,
            }
            assert_pathless(payload)
            self._detail_cache[cache_key] = payload
            return payload
