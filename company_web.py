#!/usr/bin/env python3
from __future__ import annotations

import csv
import html
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from company_portal import collect_rows_by_code, history_file_needs_rebuild, rebuild_history_cache_batch, write_history_rows_tsv
from valuation_band import build_ccc_series, build_company_score_snapshot, build_dio_series, build_dpo_series, build_dso_series, build_ev_ebit_band_series, build_ev_ebitda_band_series, build_ev_ebitda_capex_band_series, build_ev_ic_band_series, build_ev_nopat_band_series, build_ev_sales_band_series, build_financial_score_snapshot, build_operating_day_change, build_pbr_band_series, build_per_band_series, build_pfcf_band_series, build_pocf_band_series, build_psr_band_series, render_band_html, render_metric_overlay_html

ROOT = Path('/Users/yoyobebe/project/company')
DATA_DIR = ROOT / 'data'
META_MAP = ROOT / 'metadata' / 'latest_code_name_map.csv'
BY_CODE_DIR = ROOT / 'by_code'
PRICE_CACHE_DIR = ROOT / 'market_data' / 'naver_prices'
RANKING_CACHE_DIR = ROOT / 'metadata' / 'rankings'
RECENT_ACCESS_PATH = ROOT / 'metadata' / 'recent_company_access.json'
FINANCIAL_SCORE_CACHE_DIR = ROOT / 'metadata' / 'financial_scores'


def load_mapping() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with META_MAP.open(encoding='utf-8') as f:
        for row in csv.DictReader(f):
            rows.append(row)
    rows.sort(key=lambda r: r['stock_code'])
    return rows


MAPPING = load_mapping()
MAPPING_BY_CODE = {row['stock_code']: row for row in MAPPING}

METRIC_GROUPS = [
    ('price multiples', 'Price Multiples', ['per', 'pbr', 'psr', 'pocf', 'pfcf']),
    ('enterprise multiples', 'Enterprise Multiples', ['ev_ebitda', 'ev_sales', 'ev_ebit', 'ev_nopat', 'ev_ic', 'ev_ebitda_capex']),
    ('operating days', 'Operating Days', ['dso', 'dio', 'dpo', 'ccc']),
]

METRIC_LABELS = {
    'per': 'PER',
    'pbr': 'PBR',
    'psr': 'PSR',
    'pocf': 'P/OCF',
    'pfcf': 'P/FCF',
    'ev_ebitda': 'EV/EBITDA',
    'ev_sales': 'EV/Sales',
    'ev_ebit': 'EV/EBIT',
    'ev_nopat': 'EV/NOPAT',
    'ev_ic': 'EV/IC',
    'ev_ebitda_capex': 'EV/(EBITDA-CapEx)',
    'dso': 'DSO',
    'dio': 'DIO',
    'dpo': 'DPO',
    'ccc': 'CCC',
}

METRIC_PATHS = {
    'per': '/per-band',
    'pbr': '/pbr-band',
    'psr': '/psr-band',
    'pocf': '/pocf-band',
    'pfcf': '/pfcf-band',
    'ev_ebitda': '/ev-ebitda-band',
    'ev_sales': '/ev-sales-band',
    'ev_ebit': '/ev-ebit-band',
    'ev_nopat': '/ev-nopat-band',
    'ev_ic': '/ev-ic-band',
    'ev_ebitda_capex': '/ev-ebitda-capex-band',
    'dso': '/dso',
    'dio': '/dio',
    'dpo': '/dpo',
    'ccc': '/ccc',
}
ALL_METRICS = [metric for _, _, metrics in METRIC_GROUPS for metric in metrics]
METRIC_AVAILABILITY_CACHE: dict[tuple[str, int, int], dict[str, bool]] = {}
COMPANY_SCORE_CACHE: dict[tuple[str, int, int, int, int], dict[str, float | str]] = {}
FINANCIAL_SCORE_CACHE: dict[tuple[str, int, int], dict[str, float | str]] = {}


def search_by_name(query: str, limit: int = 100) -> list[dict[str, str]]:
    q = (query or '').strip().lower()
    if not q:
        return []
    out = [r for r in MAPPING if q in r['latest_company_name'].lower()]
    return out[:limit]


def company_label(stock_code: str) -> str:
    row = MAPPING_BY_CODE.get(stock_code)
    if not row:
        return stock_code
    return f"{row['latest_company_name']} {stock_code}"


def history_file_signature(path: Path) -> tuple[int, int]:
    if not path.exists():
        return (0, 0)
    stat = path.stat()
    return (int(stat.st_size), int(stat.st_mtime_ns))


def price_cache_signature(stock_code: str) -> tuple[int, int]:
    path = PRICE_CACHE_DIR / f"{stock_code}.csv"
    if not path.exists():
        return (0, 0)
    stat = path.stat()
    return (int(stat.st_size), int(stat.st_mtime_ns))


def financial_score_cache_path(stock_code: str) -> Path:
    return FINANCIAL_SCORE_CACHE_DIR / f"{stock_code}.json"


def company_score_snapshot(code: str, history_file: Path, refresh_prices: bool = False) -> dict[str, float | str]:
    history_sig = history_file_signature(history_file)
    price_sig = price_cache_signature(code)
    cache_key = (code, history_sig[0], history_sig[1], price_sig[0], price_sig[1])
    if not refresh_prices and cache_key in COMPANY_SCORE_CACHE:
        return COMPANY_SCORE_CACHE[cache_key]
    snapshot = build_company_score_snapshot(
        company_code=code,
        data_dir=DATA_DIR,
        price_cache_dir=PRICE_CACHE_DIR,
        history_file=history_file,
        refresh_prices=refresh_prices,
    )
    COMPANY_SCORE_CACHE[cache_key] = snapshot
    return snapshot


def financial_score_snapshot(code: str, history_file: Path, force_refresh: bool = False) -> dict[str, float | str]:
    history_sig = history_file_signature(history_file)
    cache_key = (code, history_sig[0], history_sig[1])
    if force_refresh:
        FINANCIAL_SCORE_CACHE.pop(cache_key, None)
    elif cache_key in FINANCIAL_SCORE_CACHE:
        return FINANCIAL_SCORE_CACHE[cache_key]

    cache_path = financial_score_cache_path(code)
    if not force_refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cached = None
        if isinstance(cached, dict):
            if (
                int(cached.get("history_size", -1)) == history_sig[0]
                and int(cached.get("history_mtime_ns", -1)) == history_sig[1]
                and isinstance(cached.get("snapshot"), dict)
            ):
                snapshot = cached["snapshot"]
                FINANCIAL_SCORE_CACHE[cache_key] = snapshot
                return snapshot

    snapshot = build_financial_score_snapshot(
        company_code=code,
        data_dir=DATA_DIR,
        price_cache_dir=PRICE_CACHE_DIR,
        history_file=history_file,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "history_size": history_sig[0],
                "history_mtime_ns": history_sig[1],
                "snapshot": snapshot,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    FINANCIAL_SCORE_CACHE[cache_key] = snapshot
    return snapshot


def refresh_composite_score_rankings() -> None:
    COMPANY_SCORE_CACHE.clear()
    for decile in range(1, 11):
        composite_score_ranking(force_refresh=True, decile=decile)


def refresh_score_caches(force_financial: bool = False) -> None:
    financial_score_deciles(force_refresh=True)
    refresh_composite_score_rankings()


def build_metric_payload(code: str, metric: str, history_file: Path):
    if metric == 'pbr':
        points, summary = build_pbr_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'psr':
        points, summary = build_psr_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'pocf':
        points, summary = build_pocf_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'pfcf':
        points, summary = build_pfcf_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_ebitda':
        points, summary = build_ev_ebitda_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_sales':
        points, summary = build_ev_sales_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_ebit':
        points, summary = build_ev_ebit_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_nopat':
        points, summary = build_ev_nopat_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_ic':
        points, summary = build_ev_ic_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'ev_ebitda_capex':
        points, summary = build_ev_ebitda_capex_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'band', points, summary
    if metric == 'dso':
        points, summary = build_dso_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'overlay', points, summary
    if metric == 'dio':
        points, summary = build_dio_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'overlay', points, summary
    if metric == 'dpo':
        points, summary = build_dpo_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'overlay', points, summary
    if metric == 'ccc':
        points, summary = build_ccc_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
        return 'overlay', points, summary
    points, summary = build_per_band_series(code, DATA_DIR, PRICE_CACHE_DIR, history_file, 5, False)
    return 'band', points, summary


def detect_metric_availability(code: str, history_file: Path, known: dict[str, bool] | None = None) -> dict[str, bool]:
    sig = history_file_signature(history_file)
    cache_key = (code, sig[0], sig[1])
    availability = dict(METRIC_AVAILABILITY_CACHE.get(cache_key, {}))
    if known:
        availability.update(known)
    missing_metrics = [metric for metric in ALL_METRICS if metric not in availability]
    for metric in missing_metrics:
        try:
            build_metric_payload(code, metric, history_file)
            availability[metric] = True
        except Exception:
            availability[metric] = False
    METRIC_AVAILABILITY_CACHE[cache_key] = availability
    return availability


def first_available_metric(code: str, history_file: Path) -> str | None:
    availability = detect_metric_availability(code, history_file)
    preferred_order = ['per'] + [metric for metric in ALL_METRICS if metric != 'per']
    for metric in preferred_order:
        if availability.get(metric):
            return metric
    return None


def ensure_history_file(stock_code: str) -> Path:
    out_dir = BY_CODE_DIR / stock_code
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / 'history_rows.tsv'
    if out_file.exists() and out_file.stat().st_size > 0 and not history_file_needs_rebuild(out_file):
        return out_file

    rows = collect_rows_by_code(DATA_DIR, stock_code)
    return write_history_rows_tsv(out_file, rows)


def load_recent_access_map() -> dict[str, float]:
    if not RECENT_ACCESS_PATH.exists():
        return {}
    try:
        data = json.loads(RECENT_ACCESS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, float] = {}
    for key, value in data.items():
        if isinstance(key, str) and isinstance(value, (int, float)):
            out[key] = float(value)
    return out


def save_recent_access_map(access_map: dict[str, float]) -> None:
    RECENT_ACCESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RECENT_ACCESS_PATH.write_text(
        json.dumps(access_map, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def mark_company_access(stock_code: str, history_file: Path) -> None:
    if not history_file.exists() or not stock_code:
        return
    access_map = load_recent_access_map()
    access_map[stock_code] = time.time()
    save_recent_access_map(access_map)


def recent_companies(limit: int = 12) -> list[dict[str, str]]:
    access_map = load_recent_access_map()
    rows: list[dict[str, str]] = []
    candidate_codes = set(access_map)
    candidate_codes.update(
        path.parent.name
        for path in BY_CODE_DIR.glob("*/history_rows.tsv")
        if path.exists() and path.stat().st_size > 0
    )
    for code in candidate_codes:
        path = BY_CODE_DIR / code / "history_rows.tsv"
        if not path.exists() or path.stat().st_size <= 0:
            continue
        mapping = MAPPING_BY_CODE.get(code)
        if mapping is None:
            continue
        last_access_at = access_map.get(code, path.stat().st_mtime)
        rows.append(
            {
                'stock_code': code,
                'latest_company_name': mapping['latest_company_name'],
                'latest_basis_date': mapping.get('latest_basis_date', ''),
                'updated_at': str(last_access_at),
            }
        )

    rows.sort(key=lambda row: float(row['updated_at']), reverse=True)
    return rows[:limit]


def current_latest_mapping_basis_date() -> str:
    basis_dates = [row.get('latest_basis_date', '') for row in MAPPING if row.get('latest_basis_date')]
    return max(basis_dates) if basis_dates else ""


def rankable_cached_codes(latest_only: bool = False) -> list[str]:
    out: list[str] = []
    latest_basis_date = current_latest_mapping_basis_date() if latest_only else ""
    for path in BY_CODE_DIR.glob("*/history_rows.tsv"):
        if not path.exists() or path.stat().st_size <= 0:
            continue
        code = path.parent.name
        mapping = MAPPING_BY_CODE.get(code)
        if mapping is None:
            continue
        if latest_only and mapping.get('latest_basis_date', '') != latest_basis_date:
            continue
        out.append(code)
    return sorted(out)


def ranking_cache_meta_path(metric: str, basis_date: str) -> Path:
    return ranking_cache_path(metric, basis_date).with_suffix(".meta.json")


def ranking_last_computed_at(metric: str, basis_date: str) -> str:
    cache_path = score_ranking_cache_path(basis_date) if metric == "composite_score" else ranking_cache_path(metric, basis_date)
    if not cache_path.exists():
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cache_path.stat().st_mtime))


def ranking_cache_signature(candidate_codes: list[str], basis_date: str) -> dict[str, object]:
    entries: list[dict[str, int | str]] = []
    for code in candidate_codes:
        history_file = BY_CODE_DIR / code / "history_rows.tsv"
        if not history_file.exists():
            continue
        stat = history_file.stat()
        entries.append(
            {
                "stock_code": code,
                "size": int(stat.st_size),
                "mtime_ns": int(stat.st_mtime_ns),
            }
        )
    return {
        "basis_date": basis_date,
        "candidate_count": len(candidate_codes),
        "entries": entries,
    }


def score_ranking_cache_path(basis_date: str) -> Path:
    RANKING_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_basis_date = basis_date or "unknown"
    return RANKING_CACHE_DIR / f"composite_score_{safe_basis_date}.csv"


def score_ranking_meta_path(basis_date: str) -> Path:
    return score_ranking_cache_path(basis_date).with_suffix(".meta.json")


def score_ranking_signature(candidate_codes: list[str], basis_date: str) -> dict[str, object]:
    entries: list[dict[str, int | str]] = []
    for code in candidate_codes:
        history_file = BY_CODE_DIR / code / "history_rows.tsv"
        history_sig = history_file_signature(history_file)
        price_sig = price_cache_signature(code)
        entries.append(
            {
                "stock_code": code,
                "history_size": history_sig[0],
                "history_mtime_ns": history_sig[1],
                "price_size": price_sig[0],
                "price_mtime_ns": price_sig[1],
            }
        )
    return {
        "basis_date": basis_date,
        "candidate_count": len(candidate_codes),
        "entries": entries,
    }


def score_decile_cache_path(basis_date: str) -> Path:
    RANKING_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_basis_date = basis_date or "unknown"
    return RANKING_CACHE_DIR / f"financial_deciles_{safe_basis_date}.csv"


def score_decile_meta_path(basis_date: str) -> Path:
    return score_decile_cache_path(basis_date).with_suffix(".meta.json")


def read_ranking_cache_meta(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def write_ranking_cache_meta(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def composite_score_ranking(limit: int | None = None, force_refresh: bool = False, decile: int = 1) -> list[dict[str, str | float]]:
    target_basis_date = current_latest_mapping_basis_date()
    decile = min(10, max(1, int(decile)))
    financial_rows = financial_score_deciles(force_refresh=force_refresh)
    candidate_codes = [str(row["stock_code"]) for row in financial_rows if int(row["decile"]) == decile]
    cache_path = RANKING_CACHE_DIR / f"composite_score_d{decile}_{target_basis_date or 'unknown'}.csv"
    meta_path = cache_path.with_suffix(".meta.json")
    if not force_refresh and path_and_meta_match(cache_path, meta_path, score_ranking_signature(candidate_codes, target_basis_date)):
        cached = read_score_ranking_cache(cache_path)
        return cached if limit is None else cached[:limit]

    rows: list[dict[str, str | float]] = []
    for code in candidate_codes:
        history_file = BY_CODE_DIR / code / "history_rows.tsv"
        try:
            snapshot = company_score_snapshot(code, history_file, refresh_prices=force_refresh)
        except Exception:
            continue
        rows.append(
            {
                "stock_code": code,
                "latest_company_name": MAPPING_BY_CODE[code]["latest_company_name"],
                "latest_basis_date": MAPPING_BY_CODE[code].get("latest_basis_date", ""),
                "financial_score": float(snapshot["financial_score"]),
                "price_score": float(snapshot["price_score"]),
                "composite_score": float(snapshot["composite_score"]),
                "label": str(snapshot["label"]),
                "return_1m": float(snapshot["return_1m"]),
                "return_3m": float(snapshot["return_3m"]),
                "return_6m": float(snapshot["return_6m"]),
            }
        )

    rows.sort(key=lambda row: float(row["composite_score"]), reverse=True)
    write_score_ranking_cache(cache_path, rows)
    write_ranking_cache_meta(meta_path, score_ranking_signature(candidate_codes, target_basis_date))
    return rows if limit is None else rows[:limit]


def path_and_meta_match(path: Path, meta_path: Path, signature: dict[str, object]) -> bool:
    if not path.exists() or not meta_path.exists():
        return False
    return read_ranking_cache_meta(meta_path) == signature


def read_score_ranking_cache(path: Path) -> list[dict[str, str | float]]:
    rows: list[dict[str, str | float]] = []
    with path.open(encoding="utf-8", newline="") as rf:
        reader = csv.DictReader(rf)
        for row in reader:
            rows.append(
                {
                    "stock_code": row["stock_code"],
                    "latest_company_name": row["latest_company_name"],
                    "latest_basis_date": row["latest_basis_date"],
                    "financial_score": float(row["financial_score"]),
                    "price_score": float(row["price_score"]),
                    "composite_score": float(row["composite_score"]),
                    "label": row["label"],
                    "return_1m": float(row["return_1m"]),
                    "return_3m": float(row["return_3m"]),
                    "return_6m": float(row["return_6m"]),
                }
            )
    return rows


def write_score_ranking_cache(path: Path, rows: list[dict[str, str | float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.DictWriter(
            wf,
            fieldnames=[
                "stock_code",
                "latest_company_name",
                "latest_basis_date",
                "financial_score",
                "price_score",
                "composite_score",
                "label",
                "return_1m",
                "return_3m",
                "return_6m",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def financial_score_deciles(force_refresh: bool = False) -> list[dict[str, str | float]]:
    target_basis_date = current_latest_mapping_basis_date()
    candidate_codes = rankable_cached_codes(latest_only=True)
    cache_path = score_decile_cache_path(target_basis_date)
    meta_path = score_decile_meta_path(target_basis_date)
    if not force_refresh and path_and_meta_match(cache_path, meta_path, ranking_cache_signature(candidate_codes, target_basis_date)):
        rows: list[dict[str, str | float]] = []
        with cache_path.open(encoding="utf-8", newline="") as rf:
            reader = csv.DictReader(rf)
            for row in reader:
                rows.append(
                    {
                        "stock_code": row["stock_code"],
                        "latest_company_name": row["latest_company_name"],
                        "latest_basis_date": row["latest_basis_date"],
                        "financial_score": float(row["financial_score"]),
                        "decile": int(row["decile"]),
                    }
                )
        return rows

    rows: list[dict[str, str | float]] = []
    for code in candidate_codes:
        history_file = BY_CODE_DIR / code / "history_rows.tsv"
        try:
            snapshot = financial_score_snapshot(code, history_file)
        except Exception:
            continue
        rows.append(
            {
                "stock_code": code,
                "latest_company_name": MAPPING_BY_CODE[code]["latest_company_name"],
                "latest_basis_date": MAPPING_BY_CODE[code].get("latest_basis_date", ""),
                "financial_score": float(snapshot["financial_score"]),
            }
        )

    rows.sort(key=lambda row: float(row["financial_score"]), reverse=True)
    total = len(rows)
    for idx, row in enumerate(rows):
        decile = min(10, (idx * 10) // max(total, 1) + 1)
        row["decile"] = decile

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.DictWriter(
            wf,
            fieldnames=["stock_code", "latest_company_name", "latest_basis_date", "financial_score", "decile"],
        )
        writer.writeheader()
        writer.writerows(rows)
    write_ranking_cache_meta(meta_path, ranking_cache_signature(candidate_codes, target_basis_date))
    return rows


def operating_day_ranking(metric: str, limit: int = 100, force_refresh: bool = False) -> list[dict[str, str | float]]:
    target_basis_date = current_latest_mapping_basis_date()
    candidate_codes = rankable_cached_codes(latest_only=True)
    cache_path = ranking_cache_path(metric, target_basis_date)
    meta_path = ranking_cache_meta_path(metric, target_basis_date)
    if not force_refresh and ranking_cache_is_fresh(cache_path, meta_path, candidate_codes, target_basis_date):
        cached_rows = read_ranking_cache(cache_path)
        return cached_rows[:limit]

    rows: list[dict[str, str | float]] = []
    for code in candidate_codes:
        history_file = BY_CODE_DIR / code / "history_rows.tsv"
        try:
            latest = build_operating_day_change(code, DATA_DIR, history_file=history_file, metric=metric)
        except Exception:
            continue
        if str(latest["latest_basis_date"]) != target_basis_date:
            continue
        rows.append(
            {
                "stock_code": code,
                "latest_company_name": MAPPING_BY_CODE[code]["latest_company_name"],
                "latest_basis_date": str(latest["latest_basis_date"]),
                "previous_basis_date": str(latest["previous_basis_date"]),
                "report_type": str(latest["report_type"]),
                "metric_name": str(latest["metric_name"]),
                "latest_metric_value": float(latest["latest_metric_value"]),
                "previous_metric_value": float(latest["previous_metric_value"]),
                "delta_metric_value": float(latest["delta_metric_value"]),
            }
        )

    reverse = metric == "dpo"
    rows.sort(key=lambda row: float(row["delta_metric_value"]), reverse=reverse)
    write_ranking_cache(cache_path, rows)
    write_ranking_cache_meta(meta_path, ranking_cache_signature(candidate_codes, target_basis_date))
    return rows[:limit]


def precompute_operating_day_rankings(force_refresh: bool = False, limit: int = 100) -> dict[str, dict[str, object]]:
    target_basis_date = current_latest_mapping_basis_date()
    out: dict[str, dict[str, object]] = {}
    for metric in ("dso", "dio", "dpo", "ccc"):
        rows = operating_day_ranking(metric, limit=limit, force_refresh=force_refresh)
        out[metric] = {
            "row_count": len(rows),
            "last_computed_at": ranking_last_computed_at(metric, target_basis_date),
        }
    return out


def ranking_cache_path(metric: str, basis_date: str) -> Path:
    RANKING_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_basis_date = basis_date or "unknown"
    return RANKING_CACHE_DIR / f"{metric}_{safe_basis_date}.csv"


def ranking_cache_is_fresh(path: Path, meta_path: Path, candidate_codes: list[str], basis_date: str) -> bool:
    return path_and_meta_match(path, meta_path, ranking_cache_signature(candidate_codes, basis_date))


def read_ranking_cache(path: Path) -> list[dict[str, str | float]]:
    rows: list[dict[str, str | float]] = []
    with path.open(encoding="utf-8", newline="") as rf:
        reader = csv.DictReader(rf)
        for row in reader:
            rows.append(
                {
                    "stock_code": row["stock_code"],
                    "latest_company_name": row["latest_company_name"],
                    "latest_basis_date": row["latest_basis_date"],
                    "previous_basis_date": row.get("previous_basis_date", ""),
                    "report_type": row["report_type"],
                    "metric_name": row["metric_name"],
                    "latest_metric_value": float(row["latest_metric_value"]),
                    "previous_metric_value": float(row.get("previous_metric_value", 0.0)),
                    "delta_metric_value": float(row.get("delta_metric_value", 0.0)),
                }
            )
    return rows


def write_ranking_cache(path: Path, rows: list[dict[str, str | float]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.DictWriter(
            wf,
            fieldnames=[
                "stock_code",
                "latest_company_name",
                "latest_basis_date",
                "previous_basis_date",
                "report_type",
                "metric_name",
                "latest_metric_value",
                "previous_metric_value",
                "delta_metric_value",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def with_return_to(path: str, return_to: str) -> str:
    if not return_to:
        return path
    separator = "&" if "?" in path else "?"
    return f"{path}{separator}{urlencode({'return_to': return_to})}"


def warm_history_cache(force: bool = False) -> dict[str, int]:
    target_codes: list[str] = []
    skipped = 0

    for row in MAPPING:
        code = row['stock_code']
        out_file = BY_CODE_DIR / code / 'history_rows.tsv'
        needs_rebuild = force or history_file_needs_rebuild(out_file)
        if needs_rebuild:
            target_codes.append(code)
        else:
            skipped += 1

    stats = rebuild_history_cache_batch(DATA_DIR, BY_CODE_DIR, target_codes)
    stats['skipped'] = skipped
    return stats


def build_missing_history_cache() -> dict[str, int]:
    target_codes: list[str] = []
    skipped = 0

    for row in MAPPING:
        code = row['stock_code']
        out_file = BY_CODE_DIR / code / 'history_rows.tsv'
        if out_file.exists() and out_file.stat().st_size > 0:
            skipped += 1
            continue
        target_codes.append(code)

    stats = rebuild_history_cache_batch(DATA_DIR, BY_CODE_DIR, target_codes)
    stats['skipped'] = skipped
    return stats


def build_financial_score_cache(force: bool = False) -> dict[str, int]:
    computed = 0
    skipped = 0

    for path in BY_CODE_DIR.glob("*/history_rows.tsv"):
        if not path.exists() or path.stat().st_size <= 0:
            continue
        code = path.parent.name
        history_sig = history_file_signature(path)
        cache_path = financial_score_cache_path(code)
        if not force and cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                cached = None
            if isinstance(cached, dict):
                if (
                    int(cached.get("history_size", -1)) == history_sig[0]
                    and int(cached.get("history_mtime_ns", -1)) == history_sig[1]
                ):
                    skipped += 1
                    continue
        try:
            financial_score_snapshot(code, path, force_refresh=force)
        except Exception:
            continue
        computed += 1

    return {"computed": computed, "skipped": skipped}


class Handler(BaseHTTPRequestHandler):
    def _send_html(self, body: str, status: int = 200):
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(body.encode('utf-8'))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == '/':
            return self._send_html(self.render_home())
        if path == '/search':
            q = qs.get('q', [''])[0]
            return self._send_html(self.render_search(q))
        if path == '/cache-build':
            mode = qs.get('mode', ['missing'])[0]
            return self._send_html(self.render_cache_build(mode))
        if path == '/financial-score-cache-build':
            mode = qs.get('mode', ['missing'])[0]
            return self._send_html(self.render_financial_score_cache_build(mode))
        if path == '/ranking':
            metric = qs.get('metric', ['dso'])[0]
            return self._send_html(self.render_operating_day_ranking(metric))
        if path == '/score-ranking':
            refresh = qs.get('refresh', ['0'])[0] == '1'
            decile = int(qs.get('decile', ['1'])[0] or '1')
            return self._send_html(self.render_score_ranking(force_refresh=refresh, decile=decile))
        if path == '/company':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_company(code, return_to=return_to))
        if path == '/per-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_per_band(code, return_to=return_to))
        if path == '/pbr-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_pbr_band(code, return_to=return_to))
        if path == '/psr-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_psr_band(code, return_to=return_to))
        if path == '/pocf-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_pocf_band(code, return_to=return_to))
        if path == '/pfcf-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_pfcf_band(code, return_to=return_to))
        if path == '/ev-ebitda-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_ebitda_band(code, return_to=return_to))
        if path == '/ev-sales-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_sales_band(code, return_to=return_to))
        if path == '/ev-ebit-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_ebit_band(code, return_to=return_to))
        if path == '/ev-nopat-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_nopat_band(code, return_to=return_to))
        if path == '/ev-ic-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_ic_band(code, return_to=return_to))
        if path == '/ev-ebitda-capex-band':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ev_ebitda_capex_band(code, return_to=return_to))
        if path == '/history':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_history(code, return_to=return_to))
        if path == '/dso':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_dso(code, return_to=return_to))
        if path == '/dio':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_dio(code, return_to=return_to))
        if path == '/dpo':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_dpo(code, return_to=return_to))
        if path == '/ccc':
            code = qs.get('code', [''])[0]
            return_to = qs.get('return_to', [''])[0]
            return self._send_html(self.render_ccc(code, return_to=return_to))

        return self._send_html('<h1>Not Found</h1>', status=404)

    def render_home(self) -> str:
        recent_rows = recent_companies()
        recent_html = "".join(
            (
                f"<a href='/company?code={html.escape(row['stock_code'])}' "
                f"style='display:flex; flex-direction:column; gap:4px; padding:14px 16px; border:1px solid #e5e7eb; "
                f"border-radius:16px; background:white; text-decoration:none; color:#111827;'>"
                f"<strong>{html.escape(row['latest_company_name'])}</strong>"
                f"<span style='font-size:13px; color:#6b7280;'>{html.escape(row['stock_code'])} · {html.escape(row['latest_basis_date'])}</span>"
                f"</a>"
            )
            for row in recent_rows
        )
        if not recent_html:
            recent_html = (
                "<div style='padding:16px; border:1px dashed #d1d5db; border-radius:16px; color:#6b7280;'>"
                "아직 조회한 회사가 없습니다. 회사를 한 번 열면 여기에 최근순으로 표시됩니다."
                "</div>"
            )

        ranking_links = "".join(
            f"<a href='/ranking?metric={metric}' style='padding:10px 14px; border:1px solid #d1d5db; border-radius:999px; text-decoration:none; color:#374151; background:white;'>{label} 순위</a>"
            for metric, label in (("dso", "DSO"), ("dio", "DIO"), ("dpo", "DPO"), ("ccc", "CCC"))
        )
        score_links = "".join(
            f"<a href='/score-ranking?decile={decile}' style='padding:10px 14px; border:1px solid {'#111827' if decile == 1 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 1 else '#374151'}; background:{'#111827' if decile == 1 else 'white'};'>{decile}분위</a>"
            for decile in range(1, 11)
        )
        cache_links = (
            "<a href='/cache-build?mode=missing' style='padding:10px 14px; border:1px solid #d1d5db; border-radius:999px; text-decoration:none; color:#374151; background:white;'>없는 것만 만들기</a>"
            "<a href='/cache-build?mode=force' style='padding:10px 14px; border:1px solid #111827; border-radius:999px; text-decoration:none; color:white; background:#111827;'>전부 다시 만들기</a>"
        )
        financial_score_cache_links = (
            "<a href='/financial-score-cache-build?mode=missing' style='padding:10px 14px; border:1px solid #d1d5db; border-radius:999px; text-decoration:none; color:#374151; background:white;'>없는 점수만 만들기</a>"
            "<a href='/financial-score-cache-build?mode=force' style='padding:10px 14px; border:1px solid #111827; border-radius:999px; text-decoration:none; color:white; background:#111827;'>전부 다시 계산</a>"
        )

        return f"""
<!doctype html>
<html lang='ko'>
<head>
  <meta charset='utf-8'>
  <title>Company Search</title>
</head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:linear-gradient(180deg, #f7f7f2 0%, #ffffff 55%); color:#111827;'>
<main style='max-width: 1080px; margin: 0 auto; padding: 56px 24px 80px;'>
  <section style='padding:32px; border:1px solid #e5e7eb; border-radius:28px; background:rgba(255,255,255,0.92); box-shadow:0 20px 60px rgba(17,24,39,0.06);'>
    <p style='margin:0 0 10px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Local Financial Chart Lab</p>
    <h1 style='margin:0 0 12px; font-size:42px; line-height:1.05;'>회사별 밸류에이션 밴드 탐색</h1>
    <p style='margin:0 0 24px; max-width:720px; color:#4b5563; line-height:1.6;'>회사명을 검색하면 원본 재무제표와 주가 데이터를 결합해 멀티플 밴드 차트를 바로 보여줍니다.</p>
    <form action='/search' method='get' style='display:flex; gap:10px; flex-wrap:wrap;'>
      <input type='text' name='q' placeholder='예: 고려신용정보, CJ대한통운' style='flex:1 1 320px; min-width:280px; padding:14px 16px; border:1px solid #d1d5db; border-radius:14px; font-size:16px;' />
      <button type='submit' style='padding:14px 18px; border:0; border-radius:14px; background:#111827; color:white; font-weight:600;'>검색</button>
    </form>
    <div style='display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:12px; margin-top:28px;'>
      <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>Price</strong><span style='color:#6b7280;'>PER, PBR, PSR, P/OCF, P/FCF</span></div>
      <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>Enterprise</strong><span style='color:#6b7280;'>EV/EBITDA, EV/Sales, EV/EBIT</span></div>
      <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>Capital</strong><span style='color:#6b7280;'>EV/NOPAT, EV/IC, EV/(EBITDA-CapEx)</span></div>
    </div>
  </section>
  <section style='margin-top:22px; padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
    <div style='display:flex; justify-content:space-between; gap:12px; align-items:flex-end; margin-bottom:16px; flex-wrap:wrap;'>
      <div>
        <p style='margin:0 0 6px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Recent</p>
        <h2 style='margin:0;'>최근 조회 회사</h2>
      </div>
      <p style='margin:0; color:#6b7280;'>데이터가 남아 있는 회사를 최근순으로 표시합니다.</p>
    </div>
    <div style='display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr)); gap:10px;'>
      {recent_html}
    </div>
  </section>
  <section style='margin-top:22px; padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
    <div style='display:flex; justify-content:space-between; gap:12px; align-items:flex-end; margin-bottom:16px; flex-wrap:wrap;'>
      <div>
        <p style='margin:0 0 6px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Ranking</p>
        <h2 style='margin:0;'>운영일수 순위</h2>
      </div>
      <p style='margin:0; color:#6b7280;'>현재 캐시가 있는 회사만 대상으로 계산합니다.</p>
    </div>
    <div style='display:flex; flex-wrap:wrap; gap:8px;'>
      {ranking_links}
    </div>
  </section>
  <section style='margin-top:22px; padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
    <div style='display:flex; justify-content:space-between; gap:12px; align-items:flex-end; margin-bottom:16px; flex-wrap:wrap;'>
      <div>
        <p style='margin:0 0 6px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Composite</p>
        <h2 style='margin:0;'>복합 점수</h2>
      </div>
      <p style='margin:0; color:#6b7280;'>먼저 재무 점수로 10분위 분할 후 선택한 분위군에서만 가격을 반영합니다.</p>
    </div>
    <div style='display:flex; flex-wrap:wrap; gap:8px;'>
      {score_links}
    </div>
  </section>
  <section style='margin-top:22px; padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
    <div style='display:flex; justify-content:space-between; gap:12px; align-items:flex-end; margin-bottom:16px; flex-wrap:wrap;'>
      <div>
        <p style='margin:0 0 6px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Cache</p>
        <h2 style='margin:0;'>히스토리 캐시 생성</h2>
      </div>
      <p style='margin:0; color:#6b7280;'>대량 작업이라 시간이 걸릴 수 있습니다.</p>
    </div>
    <div style='display:flex; flex-wrap:wrap; gap:8px;'>
      {cache_links}
    </div>
  </section>
  <section style='margin-top:22px; padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
    <div style='display:flex; justify-content:space-between; gap:12px; align-items:flex-end; margin-bottom:16px; flex-wrap:wrap;'>
      <div>
        <p style='margin:0 0 6px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Financial Cache</p>
        <h2 style='margin:0;'>재무 점수 캐시 생성</h2>
      </div>
      <p style='margin:0; color:#6b7280;'>히스토리 캐시가 있는 회사만 대상으로 재무 점수를 계산합니다.</p>
    </div>
    <div style='display:flex; flex-wrap:wrap; gap:8px;'>
      {financial_score_cache_links}
    </div>
  </section>
</main>
</body>
</html>
"""

    def render_search(self, q: str) -> str:
        rows = search_by_name(q)
        items = []
        for r in rows:
            name = html.escape(r['latest_company_name'])
            code = html.escape(r['stock_code'])
            basis = html.escape(r.get('latest_basis_date', ''))
            items.append(
                f"<tr><td>{code}</td><td><a href='/company?code={code}'>{name}</a></td><td>{basis}</td></tr>"
            )

        table = "".join(items) if items else "<tr><td colspan='3'>검색 결과가 없습니다.</td></tr>"
        q_esc = html.escape(q)
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>검색 결과</title></head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>
<main style='max-width: 1100px; margin: 0 auto; padding: 40px 24px 72px;'>
<div style='margin-bottom:18px;'><a href='/' style='color:#4b5563; text-decoration:none;'>← 검색으로 돌아가기</a></div>
<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
<p style='margin:0 0 8px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Search</p>
<h2 style='margin:0 0 8px;'>검색어: {q_esc}</h2>
<p style='margin:0 0 20px; color:#6b7280;'>회사를 선택하면 차트 화면으로 바로 이동합니다.</p>
<table border='1' cellpadding='8' cellspacing='0' style='width:100%; border-collapse: collapse;'>
  <thead style='background:#f9fafb;'><tr><th>종목코드</th><th>회사명(최신)</th><th>최신 기준일</th></tr></thead>
  <tbody>{table}</tbody>
</table>
</section>
</main>
</body>
</html>
"""

    def render_company(self, code: str, return_to: str = "") -> str:
        history_file = ensure_history_file(code)
        mark_company_access(code, history_file)
        target_metric = first_available_metric(code, history_file)
        if target_metric is None:
            nav_html = self.render_metric_header(code, 'per', {}, return_to=return_to, availability={metric: False for metric in ALL_METRICS})
            return (
                "<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>차트 생성 실패</title></head>"
                "<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>"
                f"<main style='max-width:1100px; margin:0 auto; padding:40px 24px 72px;'>{nav_html}"
                "<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>"
                "<h3 style='margin:0 0 8px;'>생성 가능한 차트가 없습니다.</h3>"
                "<p style='margin:0; color:#6b7280;'>이 회사는 현재 데이터 기준으로 어떤 지표도 계산되지 않았습니다.</p>"
                "</section></main></body></html>"
            )
        return self.render_metric_band(code, metric=target_metric, return_to=return_to)

    def render_cache_build(self, mode: str) -> str:
        mode = (mode or "missing").strip().lower()
        if mode == "force":
            stats = warm_history_cache(force=True)
            title = "전체 히스토리 캐시 재생성 완료"
            detail = "최신 매핑 전체 종목을 다시 생성했습니다."
        else:
            stats = build_missing_history_cache()
            title = "미생성 히스토리 캐시 생성 완료"
            detail = "아직 없는 캐시만 생성했습니다."
        ranking_stats = precompute_operating_day_rankings(force_refresh=True, limit=100)
        build_financial_score_cache(force=True)
        refresh_score_caches(force_financial=False)
        ranking_cards = "".join(
            (
                f"<div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'>"
                f"<strong style='display:block; margin-bottom:6px;'>{html.escape(METRIC_LABELS[metric])}</strong>"
                f"<span style='display:block; color:#374151;'>rows {int(info['row_count'])}</span>"
                f"<span style='display:block; margin-top:4px; font-size:13px; color:#6b7280;'>last computed {html.escape(str(info['last_computed_at'] or '-'))}</span>"
                f"</div>"
            )
            for metric, info in ranking_stats.items()
        )
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>{html.escape(title)}</title></head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>
<main style='max-width: 900px; margin: 0 auto; padding: 40px 24px 72px;'>
<div style='margin-bottom:18px;'><a href='/' style='color:#4b5563; text-decoration:none;'>← 메인으로 돌아가기</a></div>
<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
<p style='margin:0 0 8px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Cache Build</p>
<h2 style='margin:0 0 8px;'>{html.escape(title)}</h2>
<p style='margin:0 0 16px; color:#6b7280;'>{html.escape(detail)}</p>
<div style='display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:12px;'>
  <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>rebuilt</strong><span>{stats['rebuilt']}</span></div>
  <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>skipped</strong><span>{stats['skipped']}</span></div>
</div>
<div style='margin-top:20px;'>
  <p style='margin:0 0 12px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Ranking Precompute</p>
  <div style='display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:12px;'>
    {ranking_cards}
  </div>
</div>
</section>
</main>
</body>
</html>
"""

    def render_financial_score_cache_build(self, mode: str) -> str:
        mode = (mode or "missing").strip().lower()
        force = mode == "force"
        stats = build_financial_score_cache(force=force)
        refresh_score_caches(force_financial=False)
        title = "재무 점수 캐시 재계산 완료" if force else "재무 점수 캐시 생성 완료"
        detail = "히스토리 캐시가 있는 회사의 재무 점수를 전부 다시 계산했습니다." if force else "아직 없는 재무 점수 캐시만 계산했습니다."
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>{html.escape(title)}</title></head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>
<main style='max-width: 900px; margin: 0 auto; padding: 40px 24px 72px;'>
<div style='margin-bottom:18px;'><a href='/' style='color:#4b5563; text-decoration:none;'>← 메인으로 돌아가기</a></div>
<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
<p style='margin:0 0 8px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Financial Score Cache</p>
<h2 style='margin:0 0 8px;'>{html.escape(title)}</h2>
<p style='margin:0 0 16px; color:#6b7280;'>{html.escape(detail)}</p>
<div style='display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:12px;'>
  <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>computed</strong><span>{stats['computed']}</span></div>
  <div style='padding:16px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'><strong style='display:block; margin-bottom:6px;'>skipped</strong><span>{stats['skipped']}</span></div>
</div>
</section>
</main>
</body>
</html>
"""

    def render_operating_day_ranking(self, metric: str) -> str:
        metric = (metric or "dso").strip().lower()
        if metric not in {"dso", "dio", "dpo", "ccc"}:
            metric = "dso"
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        force_refresh = qs.get("refresh", ["0"])[0] == "1"
        rows = operating_day_ranking(metric, limit=100, force_refresh=force_refresh)
        target_basis_date = current_latest_mapping_basis_date()
        last_computed_at = ranking_last_computed_at(metric, target_basis_date)
        order_text = "증가 순" if metric == "dpo" else "감소 순"
        ranking_return_to = f"/ranking?metric={metric}"
        body_rows_parts: list[str] = []
        for idx, row in enumerate(rows, start=1):
            company_href = with_return_to(f"/company?code={row['stock_code']}", ranking_return_to)
            delta = float(row["delta_metric_value"])
            delta_text = f"{delta:+.2f}"
            body_rows_parts.append(
                f"<tr>"
                f"<td>{idx}</td>"
                f"<td><a href='{html.escape(company_href)}'>{html.escape(str(row['latest_company_name']))}</a></td>"
                f"<td>{html.escape(str(row['stock_code']))}</td>"
                f"<td>{float(row['previous_metric_value']):.2f}</td>"
                f"<td>{float(row['latest_metric_value']):.2f}</td>"
                f"<td>{delta_text}</td>"
                f"<td>{html.escape(str(row['previous_basis_date']))}</td>"
                f"<td>{html.escape(str(row['latest_basis_date']))}</td>"
                f"<td>{html.escape(str(row['report_type']))}</td>"
                f"</tr>"
            )
        body_rows = "".join(body_rows_parts)
        if not body_rows:
            body_rows = "<tr><td colspan='8'>계산 가능한 회사가 없습니다.</td></tr>"
        tabs = "".join(
            f"<a href='/ranking?metric={key}' style='padding:8px 12px; border:1px solid {'#111827' if key == metric else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if key == metric else '#374151'}; background:{'#111827' if key == metric else 'white'};'>{label}</a>"
            for key, label in (("dso", "DSO"), ("dio", "DIO"), ("dpo", "DPO"), ("ccc", "CCC"))
        )
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>{html.escape(METRIC_LABELS[metric])} 순위</title></head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>
<main style='max-width: 1100px; margin: 0 auto; padding: 40px 24px 72px;'>
<div style='margin-bottom:18px;'><a href='/' style='color:#4b5563; text-decoration:none;'>← 메인으로 돌아가기</a></div>
<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
<p style='margin:0 0 8px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Ranking</p>
<h2 style='margin:0 0 8px;'>{html.escape(METRIC_LABELS[metric])} 순위</h2>
<p style='margin:0 0 16px; color:#6b7280;'>정렬 기준: 전분기 대비 {order_text} / 기준일 {html.escape(target_basis_date or '-')} 동일 회사만 비교 / 계산 불가 회사 제외</p>
<p style='margin:0 0 16px; color:#6b7280;'>마지막 계산 시각: {html.escape(last_computed_at or '-')}</p>
<div style='display:flex; gap:8px; flex-wrap:wrap; margin-bottom:18px;'>{tabs}<a href='/ranking?metric={metric}&refresh=1' style='padding:8px 12px; border:1px solid #d97706; border-radius:999px; text-decoration:none; color:#92400e; background:#fff7ed;'>새로 계산</a></div>
<table border='1' cellpadding='8' cellspacing='0' style='width:100%; border-collapse: collapse;'>
  <thead style='background:#f9fafb;'><tr><th>#</th><th>회사명</th><th>종목코드</th><th>전분기</th><th>현재</th><th>변화</th><th>전분기 기준일</th><th>현재 기준일</th><th>재무기준</th></tr></thead>
  <tbody>{body_rows}</tbody>
</table>
</section>
</main>
</body>
</html>
"""

    def render_score_ranking(self, force_refresh: bool = False, decile: int = 1) -> str:
        decile = min(10, max(1, int(decile)))
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        sort_key = (qs.get('sort', ['composite'])[0] or 'composite').strip().lower()
        sort_order = (qs.get('order', ['desc'])[0] or 'desc').strip().lower()
        rows = composite_score_ranking(limit=None, force_refresh=force_refresh, decile=decile)
        sort_map = {
            "financial": "financial_score",
            "price": "price_score",
            "composite": "composite_score",
            "1m": "return_1m",
            "3m": "return_3m",
            "6m": "return_6m",
        }
        row_key = sort_map.get(sort_key, "composite_score")
        reverse = sort_order != "asc"
        rows.sort(key=lambda row: float(row[row_key]), reverse=reverse)
        basis_date = current_latest_mapping_basis_date()
        cache_path = RANKING_CACHE_DIR / f"composite_score_d{decile}_{basis_date or 'unknown'}.csv"
        last_computed_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cache_path.stat().st_mtime)) if cache_path.exists() else ""
        body_rows_parts: list[str] = []
        ranking_return_to = f"/score-ranking?decile={decile}"

        def sort_href(key: str) -> str:
            next_order = "asc" if sort_key == key and sort_order == "desc" else "desc"
            return f"/score-ranking?decile={decile}&sort={key}&order={next_order}"

        for idx, row in enumerate(rows, start=1):
            company_href = with_return_to(f"/company?code={row['stock_code']}", ranking_return_to)
            body_rows_parts.append(
                f"<tr>"
                f"<td>{idx}</td>"
                f"<td><a href='{html.escape(company_href)}'>{html.escape(str(row['latest_company_name']))}</a></td>"
                f"<td>{html.escape(str(row['stock_code']))}</td>"
                f"<td>{float(row['financial_score']):.1f}</td>"
                f"<td>{float(row['price_score']):.1f}</td>"
                f"<td>{float(row['composite_score']):.1f}</td>"
                f"<td>{html.escape(str(row['label']))}</td>"
                f"<td>{float(row['return_1m']):+.1f}%</td>"
                f"<td>{float(row['return_3m']):+.1f}%</td>"
                f"<td>{float(row['return_6m']):+.1f}%</td>"
                f"</tr>"
            )
        body_rows = "".join(body_rows_parts) if body_rows_parts else "<tr><td colspan='10'>계산 가능한 회사가 없습니다.</td></tr>"
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>복합 점수 순위</title></head>
<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>
<main style='max-width: 1180px; margin: 0 auto; padding: 40px 24px 72px;'>
<div style='margin-bottom:18px;'><a href='/' style='color:#4b5563; text-decoration:none;'>← 메인으로 돌아가기</a></div>
<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>
<p style='margin:0 0 8px; font-size:12px; letter-spacing:0.12em; text-transform:uppercase; color:#6b7280;'>Composite Ranking</p>
<h2 style='margin:0 0 8px;'>복합 점수 순위</h2>
<p style='margin:0 0 10px; color:#6b7280;'>재무 점수 상위 {decile}분위군 대상만 가격 점수를 합산 / 기준일 {html.escape(basis_date or '-')} 동일 회사만 비교</p>
<p style='margin:0 0 16px; color:#6b7280;'>마지막 계산 시각: {html.escape(last_computed_at or '-')}</p>
<p style='margin:0 0 16px; color:#6b7280;'>총 {len(rows)}개 회사 / 가격 점수 오름차순으로 보면 재무는 높지만 아직 가격 반영이 약한 회사를 찾기 쉽습니다.</p>
<div style='display:flex; gap:8px; flex-wrap:wrap; margin-bottom:18px;'>
  <a href='/score-ranking?decile=1' style='padding:8px 12px; border:1px solid {'#111827' if decile == 1 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 1 else '#374151'}; background:{'#111827' if decile == 1 else 'white'};'>1</a>
  <a href='/score-ranking?decile=2' style='padding:8px 12px; border:1px solid {'#111827' if decile == 2 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 2 else '#374151'}; background:{'#111827' if decile == 2 else 'white'};'>2</a>
  <a href='/score-ranking?decile=3' style='padding:8px 12px; border:1px solid {'#111827' if decile == 3 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 3 else '#374151'}; background:{'#111827' if decile == 3 else 'white'};'>3</a>
  <a href='/score-ranking?decile=4' style='padding:8px 12px; border:1px solid {'#111827' if decile == 4 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 4 else '#374151'}; background:{'#111827' if decile == 4 else 'white'};'>4</a>
  <a href='/score-ranking?decile=5' style='padding:8px 12px; border:1px solid {'#111827' if decile == 5 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 5 else '#374151'}; background:{'#111827' if decile == 5 else 'white'};'>5</a>
  <a href='/score-ranking?decile=6' style='padding:8px 12px; border:1px solid {'#111827' if decile == 6 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 6 else '#374151'}; background:{'#111827' if decile == 6 else 'white'};'>6</a>
  <a href='/score-ranking?decile=7' style='padding:8px 12px; border:1px solid {'#111827' if decile == 7 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 7 else '#374151'}; background:{'#111827' if decile == 7 else 'white'};'>7</a>
  <a href='/score-ranking?decile=8' style='padding:8px 12px; border:1px solid {'#111827' if decile == 8 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 8 else '#374151'}; background:{'#111827' if decile == 8 else 'white'};'>8</a>
  <a href='/score-ranking?decile=9' style='padding:8px 12px; border:1px solid {'#111827' if decile == 9 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 9 else '#374151'}; background:{'#111827' if decile == 9 else 'white'};'>9</a>
  <a href='/score-ranking?decile=10' style='padding:8px 12px; border:1px solid {'#111827' if decile == 10 else '#d1d5db'}; border-radius:999px; text-decoration:none; color:{'white' if decile == 10 else '#374151'}; background:{'#111827' if decile == 10 else 'white'};'>10</a>
  <a href='/score-ranking?decile={decile}&refresh=1' style='padding:8px 12px; border:1px solid #d97706; border-radius:999px; text-decoration:none; color:#92400e; background:#fff7ed;'>이 분위 새로 계산</a>
  <a href='{sort_href("price")}' style='padding:8px 12px; border:1px solid #2563eb; border-radius:999px; text-decoration:none; color:#1d4ed8; background:#eff6ff;'>가격 낮은순/높은순</a>
</div>
<table border='1' cellpadding='8' cellspacing='0' style='width:100%; border-collapse: collapse;'>
  <thead style='background:#f9fafb;'><tr><th>#</th><th>회사명</th><th>종목코드</th><th><a href='{sort_href("financial")}' style='color:inherit; text-decoration:none;'>재무</a></th><th><a href='{sort_href("price")}' style='color:inherit; text-decoration:none;'>가격</a></th><th><a href='{sort_href("composite")}' style='color:inherit; text-decoration:none;'>복합</a></th><th>해석</th><th><a href='{sort_href("1m")}' style='color:inherit; text-decoration:none;'>1M</a></th><th><a href='{sort_href("3m")}' style='color:inherit; text-decoration:none;'>3M</a></th><th><a href='{sort_href("6m")}' style='color:inherit; text-decoration:none;'>6M</a></th></tr></thead>
  <tbody>{body_rows}</tbody>
</table>
</section>
</main>
</body>
</html>
"""

    def render_history(self, code: str, return_to: str = "") -> str:
        code = (code or '').strip()
        if not (len(code) == 6 and code.isdigit()):
            return "<h3>유효한 6자리 종목코드를 넣어주세요.</h3><p><a href='/'>돌아가기</a></p>"

        out_file = ensure_history_file(code)
        mark_company_access(code, out_file)

        # 미리보기 200행만 렌더링
        preview_rows = []
        total = 0
        headers: list[str] = []

        if out_file.exists() and out_file.stat().st_size > 0:
            with out_file.open(encoding='utf-8', newline='') as f:
                r = csv.DictReader(f, delimiter='\t')
                headers = r.fieldnames or []
                for row in r:
                    total += 1
                    if len(preview_rows) < 200:
                        preview_rows.append(row)

        header_html = ''.join(f'<th>{html.escape(h)}</th>' for h in headers)
        body_html = ''
        for row in preview_rows:
            body_html += '<tr>' + ''.join(f"<td>{html.escape(str(row.get(h,'')))}</td>" for h in headers) + '</tr>'

        if not body_html:
            body_html = "<tr><td colspan='99'>데이터가 없습니다.</td></tr>"

        back_href = return_to or '/'
        return f"""
<!doctype html>
<html lang='ko'>
<head><meta charset='utf-8'><title>{html.escape(code)} 재무이력</title></head>
<body style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 20px;'>
<h2>종목코드 {html.escape(code)} 재무 이력</h2>
<p><a href='{html.escape(back_href)}'>← 돌아가기</a></p>
<p>총 {total}행 (미리보기 200행)</p>
<p>원본 TSV: <code>{html.escape(str(out_file))}</code></p>
<div style='overflow:auto; max-height:70vh; border:1px solid #ddd;'>
<table border='1' cellpadding='6' cellspacing='0' style='border-collapse: collapse; font-size:12px;'>
<thead><tr>{header_html}</tr></thead>
<tbody>{body_html}</tbody>
</table>
</div>
</body>
</html>
"""

    def render_per_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='per', return_to=return_to)

    def render_pbr_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='pbr', return_to=return_to)

    def render_psr_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='psr', return_to=return_to)

    def render_pocf_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='pocf', return_to=return_to)

    def render_pfcf_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='pfcf', return_to=return_to)

    def render_ev_ebitda_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_ebitda', return_to=return_to)

    def render_ev_sales_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_sales', return_to=return_to)

    def render_ev_ebit_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_ebit', return_to=return_to)

    def render_ev_nopat_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_nopat', return_to=return_to)

    def render_ev_ic_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_ic', return_to=return_to)

    def render_ev_ebitda_capex_band(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ev_ebitda_capex', return_to=return_to)

    def render_dso(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='dso', return_to=return_to)

    def render_dio(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='dio', return_to=return_to)

    def render_dpo(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='dpo', return_to=return_to)

    def render_ccc(self, code: str, return_to: str = "") -> str:
        return self.render_metric_band(code, metric='ccc', return_to=return_to)

    def render_metric_band(self, code: str, metric: str, return_to: str = "") -> str:
        code = (code or '').strip()
        if not (len(code) == 6 and code.isdigit()):
            return "<h3>유효한 6자리 종목코드를 넣어주세요.</h3><p><a href='/'>돌아가기</a></p>"

        history_file = ensure_history_file(code)
        mark_company_access(code, history_file)
        try:
            render_kind, points, summary = build_metric_payload(code, metric, history_file)
        except Exception as e:
            availability = detect_metric_availability(code, history_file, known={metric: False})
            nav_html = self.render_metric_header(code, metric, {}, return_to=return_to, availability=availability)
            return (
                "<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>차트 생성 실패</title></head>"
                "<body style='margin:0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; background:#fcfcfb; color:#111827;'>"
                f"<main style='max-width:1100px; margin:0 auto; padding:40px 24px 72px;'>{nav_html}"
                "<section style='padding:24px; border:1px solid #e5e7eb; border-radius:24px; background:white;'>"
                f"<h3 style='margin:0 0 8px;'>{html.escape(metric.upper())} 차트 생성 실패</h3><p style='margin:0 0 12px; color:#4b5563;'>{html.escape(str(e))}</p>"
                f"<p style='margin:0; color:#6b7280;'>비활성화된 탭은 현재 데이터로 계산되지 않습니다.</p>"
                "</section></main></body></html>"
            )
        availability = detect_metric_availability(code, history_file, known={metric: True})
        try:
            score_snapshot = company_score_snapshot(code, history_file, refresh_prices=False)
        except Exception:
            score_snapshot = None
        nav_html = self.render_metric_header(code, metric, summary, return_to=return_to, availability=availability, score_snapshot=score_snapshot)
        title = f"{company_label(code)} {METRIC_LABELS.get(metric, metric.upper())}"
        if render_kind == 'overlay':
            return render_metric_overlay_html(title, points, summary, nav_html=nav_html)
        return render_band_html(title, points, summary, nav_html=nav_html)

    def render_metric_header(self, code: str, metric: str, summary: dict[str, float | str], return_to: str = "", availability: dict[str, bool] | None = None, score_snapshot: dict[str, float | str] | None = None) -> str:
        row = MAPPING_BY_CODE.get(code, {})
        company_name = html.escape(str(row.get('latest_company_name', code)))
        latest_basis_date = html.escape(str(row.get('latest_basis_date', '')))
        metric_label = html.escape(METRIC_LABELS.get(metric, metric.upper()))
        selected_report = html.escape(str(summary.get('report_type', '')))
        selected_basis = html.escape(str(summary.get('basis_name', '')))
        back_href = return_to or '/'
        history_href = with_return_to(f"/history?code={code}", return_to)
        naver_href = f"https://finance.naver.com/item/main.naver?code={code}#"
        score_html = ""
        if score_snapshot:
            score_html = (
                f"<div style='display:grid; grid-template-columns:repeat(3, minmax(90px, 1fr)); gap:10px; margin-top:14px;'>"
                f"<div style='padding:12px; border:1px solid #e5e7eb; border-radius:14px; background:#fafaf9;'><div style='font-size:12px; color:#6b7280; margin-bottom:4px;'>재무</div><div style='font-size:22px; font-weight:700;'>{float(score_snapshot['financial_score']):.1f}</div></div>"
                f"<div style='padding:12px; border:1px solid #e5e7eb; border-radius:14px; background:#fafaf9;'><div style='font-size:12px; color:#6b7280; margin-bottom:4px;'>가격</div><div style='font-size:22px; font-weight:700;'>{float(score_snapshot['price_score']):.1f}</div></div>"
                f"<div style='padding:12px; border:1px solid #e5e7eb; border-radius:14px; background:#fafaf9;'><div style='font-size:12px; color:#6b7280; margin-bottom:4px;'>복합</div><div style='font-size:22px; font-weight:700;'>{float(score_snapshot['composite_score']):.1f}</div></div>"
                f"</div>"
                f"<div style='margin-top:10px; font-size:13px; color:#4b5563;'>"
                f"{html.escape(str(score_snapshot['label']))} · "
                f"1M {float(score_snapshot['return_1m']):+.1f}% · "
                f"3M {float(score_snapshot['return_3m']):+.1f}% · "
                f"6M {float(score_snapshot['return_6m']):+.1f}%"
                f"</div>"
            )

        groups = []
        for _group_key, group_label, metrics in METRIC_GROUPS:
            chips = []
            for metric_key in metrics:
                is_active = metric_key == metric
                is_enabled = True if availability is None else availability.get(metric_key, True)
                if is_enabled:
                    metric_href = with_return_to(f"{METRIC_PATHS[metric_key]}?code={code}", return_to)
                    chips.append(
                        f"<a href='{html.escape(metric_href)}' "
                        f"style='padding:10px 14px; border:1px solid {'#111827' if is_active else '#d1d5db'}; "
                        f"border-radius:999px; text-decoration:none; color:{'white' if is_active else '#374151'}; "
                        f"background:{'#111827' if is_active else 'white'}; white-space:nowrap;'>{html.escape(METRIC_LABELS[metric_key])}</a>"
                    )
                else:
                    chips.append(
                        f"<span style='padding:10px 14px; border:1px solid #e5e7eb; border-radius:999px; "
                        f"text-decoration:none; color:#9ca3af; background:#f3f4f6; white-space:nowrap; cursor:not-allowed;'>"
                        f"{html.escape(METRIC_LABELS[metric_key])}</span>"
                    )
            groups.append(
                f"<div style='display:flex; flex-direction:column; gap:10px;'>"
                f"<div style='font-size:12px; letter-spacing:0.08em; text-transform:uppercase; color:#6b7280;'>{html.escape(group_label)}</div>"
                f"<div style='display:flex; flex-wrap:wrap; gap:8px;'>{''.join(chips)}</div>"
                f"</div>"
            )

        return (
            f"<div style='margin:0 0 18px;'>"
            f"<div style='display:flex; justify-content:space-between; gap:16px; flex-wrap:wrap; margin-bottom:14px;'>"
            f"<div>"
            f"<p style='margin:0 0 8px;'><a href='{html.escape(back_href)}' style='color:#4b5563; text-decoration:none;'>← 돌아가기</a> "
            f"&nbsp;|&nbsp; <a href='{html.escape(history_href)}' style='color:#4b5563; text-decoration:none;'>재무 이력 표 보기</a></p>"
            f"<div style='display:flex; align-items:center; gap:10px; flex-wrap:wrap;'>"
            f"<h1 style='margin:0; font-size:30px; line-height:1.1;'>{company_name}</h1>"
            f"<a href='{html.escape(naver_href)}' target='_blank' rel='noopener noreferrer' "
            f"style='padding:6px 10px; border:1px solid #d1d5db; border-radius:999px; text-decoration:none; color:#374151; background:#fafaf9; font-size:13px;'>네이버 금융</a>"
            f"</div>"
            f"<p style='margin:8px 0 0; color:#6b7280;'>{html.escape(code)} · 최신 매핑 기준일 {latest_basis_date or '-'}</p>"
            f"</div>"
            f"<div style='min-width:240px; padding:16px 18px; border:1px solid #e5e7eb; border-radius:18px; background:#fafaf9;'>"
            f"<div style='font-size:12px; letter-spacing:0.08em; text-transform:uppercase; color:#6b7280; margin-bottom:6px;'>Current View</div>"
            f"<div style='font-size:20px; font-weight:700; margin-bottom:4px;'>{metric_label}</div>"
            f"<div style='color:#4b5563; font-size:14px;'>{selected_basis} · {selected_report}</div>"
            f"{score_html}"
            f"</div>"
            f"</div>"
            f"<div style='padding:18px; border:1px solid #e5e7eb; border-radius:22px; background:white; display:flex; flex-direction:column; gap:16px;'>"
            f"{''.join(groups)}"
            f"</div>"
            f"</div>"
        )


def main():
    host = '127.0.0.1'
    port = 8787
    warm_cache = os.environ.get('COMPANY_WARM_HISTORY_CACHE') == '1'
    force_rebuild = os.environ.get('COMPANY_FORCE_REBUILD_HISTORY') == '1'
    server = HTTPServer((host, port), Handler)
    print(f'Open http://{host}:{port}')
    if warm_cache or force_rebuild:
        cache_stats = warm_history_cache(force=force_rebuild)
        print(
            f"history_cache rebuilt={cache_stats['rebuilt']} skipped={cache_stats['skipped']} "
            f"force={force_rebuild} warm={warm_cache}"
        )
    else:
        print('history_cache warmup skipped; caches rebuild on demand')
    server.serve_forever()


if __name__ == '__main__':
    main()
