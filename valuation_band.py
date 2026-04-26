from __future__ import annotations

import csv
import html
import re
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from company_text import MatchedRow, collect_company_metrics, match_item, normalize_code, parse_basis_date, period_label_from_date


NAVER_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://finance.naver.com/",
}
PRICE_ROW_RE = re.compile(
    r"<tr[^>]*>\s*"
    r"<td[^>]*><span[^>]*>(\d{4}\.\d{2}\.\d{2})</span></td>\s*"
    r"<td[^>]*><span[^>]*>([\d,]+)</span></td>\s*"
    r"<td[^>]*>.*?</td>\s*"
    r"<td[^>]*><span[^>]*>([\d,]+)</span></td>\s*"
    r"<td[^>]*><span[^>]*>([\d,]+)</span></td>\s*"
    r"<td[^>]*><span[^>]*>([\d,]+)</span></td>\s*"
    r"<td[^>]*><span[^>]*>([\d,]+)</span></td>\s*"
    r"</tr>",
    re.S,
)
@dataclass(frozen=True)
class DailyPrice:
    day: date
    close: int
    open: int
    high: int
    low: int
    volume: int


@dataclass(frozen=True)
class DailyBandPoint:
    day: date
    close: float
    metric_basis: float
    multiple: float
    low_band: float
    q1_band: float
    mid_band: float
    q3_band: float
    high_band: float


@dataclass(frozen=True)
class DailyMetricPoint:
    day: date
    close: float
    metric_value: float


def build_price_score_snapshot(
    company_code: str,
    price_cache_dir: Path,
    years: int = 2,
    refresh_prices: bool = False,
    data_dir: Path | None = None,
    history_file: Path | None = None,
) -> dict[str, float | str]:
    code = normalize_code(company_code)
    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if len(prices) < 2:
        raise ValueError(f"not enough price history for {code}")

    close_values = [float(row.close) for row in prices]
    latest_close = close_values[-1]
    high_52w = max(close_values[-min(len(close_values), 252):])
    return_1m = _compute_trailing_return(close_values, 21)
    return_3m = _compute_trailing_return(close_values, 63)
    return_6m = _compute_trailing_return(close_values, 126)
    high_position = 0.0 if high_52w <= 0 else latest_close / high_52w

    score_1m = _score_linear(return_1m, -0.20, 0.20)
    score_3m = _score_linear(return_3m, -0.30, 0.40)
    score_6m = _score_linear(return_6m, -0.40, 0.60)
    score_high = _score_linear(high_position, 0.60, 1.00)
    momentum_points = (
        score_1m * 0.08
        + score_3m * 0.14
        + score_6m * 0.12
        + score_high * 0.06
    )
    momentum_score = momentum_points / 0.40

    valuation = _build_valuation_score_snapshot(code, data_dir, prices, history_file=history_file)
    valuation_score = float(valuation["valuation_score"])
    total_score = momentum_score * 0.50 + valuation_score * 0.50

    return {
        "code": code,
        "latest_close": latest_close,
        "return_1m": round(return_1m * 100, 2),
        "return_3m": round(return_3m * 100, 2),
        "return_6m": round(return_6m * 100, 2),
        "high_52w_ratio": round(high_position, 4),
        "momentum_score": round(momentum_score, 2),
        "valuation_score": round(valuation_score, 2),
        "per_score": round(float(valuation["per_score"]), 2),
        "pbr_score": round(float(valuation["pbr_score"]), 2),
        "psr_score": round(float(valuation["psr_score"]), 2),
        "valuation_metric_count": int(valuation["valuation_metric_count"]),
        "price_score_points": round(total_score, 2),
        "price_score": round(total_score, 2),
    }


def build_financial_score_snapshot(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
) -> dict[str, float | str]:
    code = normalize_code(company_code)
    quality_score = _build_quality_score_snapshot(code, data_dir, history_file)
    quality_metric_count = int(quality_score.pop("quality_metric_count"))

    days_scores: list[float] = []
    day_change_metric_count = 0
    for metric in ("dio", "ccc"):
        try:
            change = build_operating_day_change(code, data_dir, history_file=history_file, metric=metric)
        except Exception:
            continue
        delta = float(change["delta_metric_value"])
        days_scores.append(_score_centered_improvement(-delta, scale=10.0))
        day_change_metric_count += 1

    operating_score = sum(days_scores) / len(days_scores) if days_scores else 0.0
    quality_value = float(quality_score["quality_score"])
    total_score = operating_score * 0.30 + quality_value * 0.70

    return {
        "code": code,
        "operating_score": round(operating_score, 2),
        "operating_metric_count": day_change_metric_count,
        "quality_score": round(quality_value, 2),
        "quality_metric_count": quality_metric_count,
        "financial_score_points": round(total_score, 2),
        "financial_score": round(total_score, 2),
    }


def build_company_score_snapshot(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    refresh_prices: bool = False,
) -> dict[str, float | str]:
    financial = build_financial_score_snapshot(company_code, data_dir, price_cache_dir, history_file)
    price = build_price_score_snapshot(
        company_code,
        price_cache_dir,
        refresh_prices=refresh_prices,
        data_dir=data_dir,
        history_file=history_file,
    )
    financial_score = float(financial["financial_score"])
    price_score = float(price["price_score"])
    financial_points = financial_score * 0.50
    price_points = price_score * 0.50
    composite_score = financial_points + price_points
    return {
        "code": normalize_code(company_code),
        "financial_score": financial_score,
        "financial_score_points": round(financial_points, 2),
        "price_score": price_score,
        "price_score_points": round(price_points, 2),
        "composite_score": round(composite_score, 2),
        "label": _score_label(financial_score, price_score),
        "return_1m": float(price["return_1m"]),
        "return_3m": float(price["return_3m"]),
        "return_6m": float(price["return_6m"]),
        "high_52w_ratio": float(price["high_52w_ratio"]),
        "momentum_score": float(price["momentum_score"]),
        "valuation_score": float(price["valuation_score"]),
        "per_score": float(price["per_score"]),
        "pbr_score": float(price["pbr_score"]),
        "psr_score": float(price["psr_score"]),
        "valuation_metric_count": int(price["valuation_metric_count"]),
        "operating_score": float(financial["operating_score"]),
        "operating_metric_count": int(financial["operating_metric_count"]),
        "quality_score": float(financial["quality_score"]),
        "quality_metric_count": int(financial["quality_metric_count"]),
    }


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def fetch_naver_daily_prices(
    company_code: str,
    cache_dir: Path,
    years: int = 5,
    refresh: bool = False,
    ttl_seconds: int = 300,
) -> list[DailyPrice]:
    code = normalize_code(company_code)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{code}.csv"
    start_day = date.today() - timedelta(days=years * 370)

    cache_is_fresh = (
        cache_path.exists()
        and (time.time() - cache_path.stat().st_mtime) <= ttl_seconds
    )
    if cache_path.exists() and (not refresh or cache_is_fresh):
        return _read_price_cache(cache_path, start_day)

    prices: list[DailyPrice] = []
    for page in range(1, 1000):
        page_rows = _fetch_naver_page(code, page)
        if not page_rows:
            break
        prices.extend(page_rows)
        oldest = min(row.day for row in page_rows)
        if oldest <= start_day:
            break

    prices.sort(key=lambda row: row.day)
    with cache_path.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.writer(wf)
        writer.writerow(["date", "close", "open", "high", "low", "volume"])
        for row in prices:
            writer.writerow([row.day.isoformat(), row.close, row.open, row.high, row.low, row.volume])

    return [row for row in prices if row.day >= start_day]


def _read_price_cache(path: Path, start_day: date) -> list[DailyPrice]:
    rows: list[DailyPrice] = []
    with path.open(encoding="utf-8", newline="") as rf:
        reader = csv.DictReader(rf)
        for row in reader:
            day = datetime.strptime(row["date"], "%Y-%m-%d").date()
            if day < start_day:
                continue
            rows.append(
                DailyPrice(
                    day=day,
                    close=int(row["close"]),
                    open=int(row["open"]),
                    high=int(row["high"]),
                    low=int(row["low"]),
                    volume=int(row["volume"]),
                )
            )
    return rows
def _fetch_naver_page(code: str, page: int) -> list[DailyPrice]:
    req = urllib.request.Request(
        f"https://finance.naver.com/item/sise_day.naver?code={code}&page={page}",
        headers=NAVER_HEADERS,
    )
    html_text = urllib.request.urlopen(req, timeout=20).read().decode("euc-kr", "ignore")
    rows: list[DailyPrice] = []
    for raw_day, raw_close, raw_open, raw_high, raw_low, raw_volume in PRICE_ROW_RE.findall(html_text):
        rows.append(
            DailyPrice(
                day=datetime.strptime(raw_day, "%Y.%m.%d").date(),
                close=_int(raw_close),
                open=_int(raw_open),
                high=_int(raw_high),
                low=_int(raw_low),
                volume=_int(raw_volume),
            )
        )
    return rows


def build_per_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    report_type = _select_income_report_type(matched_rows)
    quarterly_profit = _quarterize_flow_item(matched_rows, report_type, "profit_loss")
    if len(quarterly_profit) < 4:
        raise ValueError(f"not enough quarterly profit data for {code}")

    share_counts = _estimate_share_counts(matched_rows, report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_eps = _build_quarterly_eps(quarterly_profit, share_counts)
    ttm_eps = _build_ttm_eps(quarterly_eps)
    if not ttm_eps:
        raise ValueError(f"could not build TTM EPS for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    quarter_dates = sorted(ttm_eps)
    q_idx = 0
    latest_eps: float | None = None

    for row in prices:
        while q_idx < len(quarter_dates) and quarter_dates[q_idx] <= row.day:
            latest_eps = ttm_eps[quarter_dates[q_idx]]
            q_idx += 1
        if latest_eps is None or latest_eps <= 0:
            continue
        per = row.close / latest_eps
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_eps,
                multiple=per,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid PER series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "PER",
        "basis_name": "TTM EPS",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_pbr_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, _select_income_report_type(matched_rows))
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    book_values = _build_book_value_per_share(matched_rows, report_type, share_counts)
    if not book_values:
        raise ValueError(f"could not build BPS for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(book_values)
    b_idx = 0
    latest_bps: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_bps = book_values[basis_dates[b_idx]]
            b_idx += 1
        if latest_bps is None or latest_bps <= 0:
            continue
        pbr = row.close / latest_bps
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_bps,
                multiple=pbr,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid PBR series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "PBR",
        "basis_name": "BPS",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_psr_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    report_type = _select_income_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_sales = _quarterize_flow_item(matched_rows, report_type, "revenue")
    if len(quarterly_sales) < 4:
        raise ValueError(f"not enough quarterly revenue data for {code}")

    quarterly_sps = _build_quarterly_metric_per_share(quarterly_sales, share_counts)
    ttm_sps = _build_ttm_eps(quarterly_sps)
    if not ttm_sps:
        raise ValueError(f"could not build TTM sales per share for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(ttm_sps)
    b_idx = 0
    latest_sps: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_sps = ttm_sps[basis_dates[b_idx]]
            b_idx += 1
        if latest_sps is None or latest_sps <= 0:
            continue
        psr = row.close / latest_sps
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_sps,
                multiple=psr,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid PSR series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "PSR",
        "basis_name": "TTM Sales/Share",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_pocf_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    cashflow_report_type = _select_cashflow_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ocf = _quarterize_flow_item(matched_rows, cashflow_report_type, "cashflow_operating")
    if len(quarterly_ocf) < 4:
        raise ValueError(f"not enough quarterly operating cash flow data for {code}")

    quarterly_ocf_per_share = _build_quarterly_metric_per_share(quarterly_ocf, share_counts)
    ttm_ocf_per_share = _build_ttm_eps(quarterly_ocf_per_share)
    if not ttm_ocf_per_share:
        raise ValueError(f"could not build TTM operating cash flow per share for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(ttm_ocf_per_share)
    b_idx = 0
    latest_ocf_per_share: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_ocf_per_share = ttm_ocf_per_share[basis_dates[b_idx]]
            b_idx += 1
        if latest_ocf_per_share is None or latest_ocf_per_share <= 0:
            continue
        multiple = row.close / latest_ocf_per_share
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_ocf_per_share,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid P/OCF series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": cashflow_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "P/OCF",
        "basis_name": "TTM OCF/Share",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_pfcf_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    cashflow_report_type = _select_cashflow_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ocf = _quarterize_flow_item(matched_rows, cashflow_report_type, "cashflow_operating")
    quarterly_capex = _quarterize_flow_item(matched_rows, cashflow_report_type, "purchase_of_property_plant")
    if len(quarterly_ocf) < 4 or len(quarterly_capex) < 4:
        raise ValueError(f"not enough quarterly FCF inputs for {code}")

    common_dates = sorted(set(quarterly_ocf) & set(quarterly_capex))
    if len(common_dates) < 4:
        raise ValueError(f"not enough overlapping quarterly FCF inputs for {code}")

    quarterly_fcf = {
        basis_date: quarterly_ocf[basis_date] - abs(quarterly_capex[basis_date])
        for basis_date in common_dates
    }
    quarterly_fcf_per_share = _build_quarterly_metric_per_share(quarterly_fcf, share_counts)
    ttm_fcf_per_share = _build_ttm_eps(quarterly_fcf_per_share)
    if not ttm_fcf_per_share:
        raise ValueError(f"could not build TTM free cash flow per share for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(ttm_fcf_per_share)
    b_idx = 0
    latest_fcf_per_share: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_fcf_per_share = ttm_fcf_per_share[basis_dates[b_idx]]
            b_idx += 1
        if latest_fcf_per_share is None or latest_fcf_per_share <= 0:
            continue
        multiple = row.close / latest_fcf_per_share
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_fcf_per_share,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid P/FCF series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": cashflow_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "P/FCF",
        "basis_name": "TTM FCF/Share",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_ebitda_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ebit = _quarterize_flow_item(matched_rows, income_report_type, "operating_income_loss")
    quarterly_dep = _quarterize_flow_item(matched_rows, _select_cashflow_report_type(matched_rows), "depreciation_expense")
    if len(quarterly_ebit) < 4:
        raise ValueError(f"not enough quarterly EBIT data for {code}")

    quarterly_ebitda = {
        basis_date: quarterly_ebit.get(basis_date, 0.0) + quarterly_dep.get(basis_date, 0.0)
        for basis_date in sorted(set(quarterly_ebit) | set(quarterly_dep))
        if basis_date in quarterly_ebit
    }
    ttm_ebitda = _build_ttm_metric(quarterly_ebitda)
    if not ttm_ebitda:
        raise ValueError(f"could not build TTM EBITDA for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(ttm_ebitda) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/EBITDA inputs for {code}")

    b_idx = 0
    latest_ebitda: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_ebitda = ttm_ebitda[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_ebitda is None or latest_net_debt is None or latest_ebitda <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        multiple = enterprise_value / latest_ebitda
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=latest_ebitda,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/EBITDA series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": income_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/EBITDA",
        "basis_name": "TTM EBITDA",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_sales_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_revenue = _quarterize_flow_item(matched_rows, income_report_type, "revenue")
    if len(quarterly_revenue) < 4:
        raise ValueError(f"not enough quarterly revenue data for {code}")

    quarterly_sales_per_share = _build_quarterly_metric_per_share(quarterly_revenue, share_counts)
    ttm_sales_per_share = _build_ttm_metric(quarterly_sales_per_share)
    if not ttm_sales_per_share:
        raise ValueError(f"could not build TTM sales per share for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(ttm_sales_per_share) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/Sales inputs for {code}")

    b_idx = 0
    latest_sales_per_share: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_sales_per_share = ttm_sales_per_share[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_sales_per_share is None or latest_net_debt is None or latest_sales_per_share <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        ttm_sales = latest_sales_per_share * _estimate_shares_at_day(share_counts, row.day)
        if ttm_sales <= 0:
            continue
        multiple = enterprise_value / ttm_sales
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=ttm_sales,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/Sales series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": income_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/Sales",
        "basis_name": "TTM Sales",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_ebit_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ebit = _quarterize_flow_item(matched_rows, income_report_type, "operating_income_loss")
    if len(quarterly_ebit) < 4:
        raise ValueError(f"not enough quarterly EBIT data for {code}")

    ttm_ebit = _build_ttm_metric(quarterly_ebit)
    if not ttm_ebit:
        raise ValueError(f"could not build TTM EBIT for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(ttm_ebit) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/EBIT inputs for {code}")

    b_idx = 0
    latest_ebit: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_ebit = ttm_ebit[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_ebit is None or latest_net_debt is None or latest_ebit <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        multiple = enterprise_value / latest_ebit
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=latest_ebit,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/EBIT series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": income_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/EBIT",
        "basis_name": "TTM EBIT",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_nopat_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ebit = _quarterize_flow_item(matched_rows, income_report_type, "operating_income_loss")
    quarterly_pretax = _quarterize_flow_item(matched_rows, income_report_type, "profit_before_tax")
    quarterly_tax = _quarterize_flow_item(matched_rows, income_report_type, "income_tax_expense")
    if len(quarterly_ebit) < 4:
        raise ValueError(f"not enough quarterly EBIT data for {code}")
    if len(quarterly_tax) < 4:
        raise ValueError(f"not enough quarterly tax expense data for {code}")

    quarterly_nopat = _build_quarterly_nopat(quarterly_ebit, quarterly_pretax, quarterly_tax)
    ttm_nopat = _build_ttm_metric(quarterly_nopat)
    if not ttm_nopat:
        raise ValueError(f"could not build TTM NOPAT for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(ttm_nopat) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/NOPAT inputs for {code}")

    b_idx = 0
    latest_nopat: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_nopat = ttm_nopat[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_nopat is None or latest_net_debt is None or latest_nopat <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        multiple = enterprise_value / latest_nopat
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=latest_nopat,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/NOPAT series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": income_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/NOPAT",
        "basis_name": "TTM NOPAT",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_ic_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    invested_capital_series = _build_invested_capital_series(matched_rows, balance_report_type)
    if not invested_capital_series:
        raise ValueError(f"could not build invested capital series for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(invested_capital_series) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/IC inputs for {code}")

    b_idx = 0
    latest_ic: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_ic = invested_capital_series[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_ic is None or latest_net_debt is None or latest_ic <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        multiple = enterprise_value / latest_ic
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=latest_ic,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/IC series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": balance_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/IC",
        "basis_name": "Invested Capital",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_ev_ebitda_capex_band_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyBandPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    cashflow_report_type = _select_cashflow_report_type(matched_rows)
    share_counts = _estimate_share_counts(matched_rows, income_report_type)
    if not share_counts:
        raise ValueError(f"could not estimate share count for {code}")

    quarterly_ebit = _quarterize_flow_item(matched_rows, income_report_type, "operating_income_loss")
    quarterly_dep = _quarterize_flow_item(matched_rows, cashflow_report_type, "depreciation_expense")
    quarterly_capex = _quarterize_flow_item(matched_rows, cashflow_report_type, "purchase_of_property_plant")
    if len(quarterly_ebit) < 4:
        raise ValueError(f"not enough quarterly EBIT data for {code}")
    if len(quarterly_capex) < 4:
        raise ValueError(f"not enough quarterly CapEx data for {code}")

    quarterly_ebitda_minus_capex = {
        basis_date: quarterly_ebit.get(basis_date, 0.0) + quarterly_dep.get(basis_date, 0.0) - abs(quarterly_capex[basis_date])
        for basis_date in sorted(set(quarterly_ebit) & set(quarterly_capex))
    }
    ttm_ebitda_minus_capex = _build_ttm_metric(quarterly_ebitda_minus_capex)
    if not ttm_ebitda_minus_capex:
        raise ValueError(f"could not build TTM EBITDA-CapEx for {code}")

    net_debt_series = _build_net_debt_series(matched_rows, balance_report_type, share_counts)
    if not net_debt_series:
        raise ValueError(f"could not build net debt series for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyBandPoint] = []
    basis_dates = sorted(set(ttm_ebitda_minus_capex) & set(net_debt_series))
    if not basis_dates:
        raise ValueError(f"not enough overlapping EV/(EBITDA-CapEx) inputs for {code}")

    b_idx = 0
    latest_metric: float | None = None
    latest_net_debt: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_metric = ttm_ebitda_minus_capex[basis_dates[b_idx]]
            latest_net_debt = net_debt_series[basis_dates[b_idx]]
            b_idx += 1
        if latest_metric is None or latest_net_debt is None or latest_metric <= 0:
            continue

        market_cap = _estimate_market_cap(row.close, share_counts, row.day)
        if market_cap is None:
            continue
        enterprise_value = market_cap + latest_net_debt
        multiple = enterprise_value / latest_metric
        if multiple <= 0:
            continue

        series.append(
            DailyBandPoint(
                day=row.day,
                close=enterprise_value,
                metric_basis=latest_metric,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )

    if not series:
        raise ValueError(f"no valid EV/(EBITDA-CapEx) series built for {code}")

    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])

    finalized = [
        DailyBandPoint(
            day=row.day,
            close=row.close,
            metric_basis=row.metric_basis,
            multiple=row.multiple,
            low_band=row.metric_basis * levels[0],
            q1_band=row.metric_basis * levels[1],
            mid_band=row.metric_basis * levels[2],
            q3_band=row.metric_basis * levels[3],
            high_band=row.metric_basis * levels[4],
        )
        for row in series
    ]

    summary = {
        "code": code,
        "report_type": income_report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": finalized[-1].close,
        "metric_name": "EV/(EBITDA-CapEx)",
        "basis_name": "TTM EBITDA-CapEx",
        "latest_metric_basis": round(finalized[-1].metric_basis, 2),
        "latest_multiple": round(finalized[-1].multiple, 2),
    }
    return finalized, summary


def build_dso_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyMetricPoint], dict[str, float | str]]:
    return _build_operating_day_series(
        company_code,
        data_dir,
        price_cache_dir,
        history_file,
        years,
        refresh_prices,
        metric="dso",
    )


def build_dio_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyMetricPoint], dict[str, float | str]]:
    return _build_operating_day_series(
        company_code,
        data_dir,
        price_cache_dir,
        history_file,
        years,
        refresh_prices,
        metric="dio",
    )


def build_dpo_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyMetricPoint], dict[str, float | str]]:
    return _build_operating_day_series(
        company_code,
        data_dir,
        price_cache_dir,
        history_file,
        years,
        refresh_prices,
        metric="dpo",
    )


def build_ccc_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> tuple[list[DailyMetricPoint], dict[str, float | str]]:
    return _build_operating_day_series(
        company_code,
        data_dir,
        price_cache_dir,
        history_file,
        years,
        refresh_prices,
        metric="ccc",
    )


def build_operating_day_latest(
    company_code: str,
    data_dir: Path,
    history_file: Path | None = None,
    metric: str = "dso",
) -> dict[str, float | str]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    quarterly_days, metric_name, basis_name, report_type = _build_operating_day_quarterly_days(matched_rows, metric)
    if not quarterly_days:
        raise ValueError(f"could not build {metric_name} data for {code}")

    latest_date = sorted(quarterly_days)[-1]
    return {
        "code": code,
        "report_type": report_type,
        "metric_name": metric_name,
        "basis_name": basis_name,
        "latest_metric_value": round(quarterly_days[latest_date], 2),
        "latest_basis_date": latest_date.isoformat(),
    }


def build_operating_day_change(
    company_code: str,
    data_dir: Path,
    history_file: Path | None = None,
    metric: str = "dso",
) -> dict[str, float | str]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    quarterly_days, metric_name, basis_name, report_type = _build_operating_day_quarterly_days(matched_rows, metric)
    ordered_dates = sorted(quarterly_days)
    if len(ordered_dates) < 2:
        raise ValueError(f"not enough {metric_name} history for {code}")

    latest_date = ordered_dates[-1]
    previous_date = ordered_dates[-2]
    latest_value = quarterly_days[latest_date]
    previous_value = quarterly_days[previous_date]
    return {
        "code": code,
        "report_type": report_type,
        "metric_name": metric_name,
        "basis_name": basis_name,
        "latest_metric_value": round(latest_value, 2),
        "previous_metric_value": round(previous_value, 2),
        "delta_metric_value": round(latest_value - previous_value, 2),
        "latest_basis_date": latest_date.isoformat(),
        "previous_basis_date": previous_date.isoformat(),
    }


def _load_matched_rows(company_code: str, data_dir: Path, history_file: Path | None) -> list[MatchedRow]:
    if history_file and history_file.exists() and history_file.stat().st_size > 0:
        rows = _load_matched_rows_from_history(history_file)
        if rows:
            return rows
    return collect_company_metrics(data_dir, company_code)


def _build_operating_day_series(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    history_file: Path | None,
    years: int,
    refresh_prices: bool,
    metric: str,
) -> tuple[list[DailyMetricPoint], dict[str, float | str]]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    quarterly_days, metric_name, basis_name, report_type = _build_operating_day_quarterly_days(matched_rows, metric)
    if not quarterly_days:
        raise ValueError(f"could not build {metric_name} data for {code}")

    prices = fetch_naver_daily_prices(code, price_cache_dir, years=years, refresh=refresh_prices)
    if not prices:
        raise ValueError(f"no price history found for {code}")

    series: list[DailyMetricPoint] = []
    basis_dates = sorted(quarterly_days)
    b_idx = 0
    latest_metric: float | None = None
    for row in prices:
        while b_idx < len(basis_dates) and basis_dates[b_idx] <= row.day:
            latest_metric = quarterly_days[basis_dates[b_idx]]
            b_idx += 1
        if latest_metric is None:
            continue
        series.append(DailyMetricPoint(day=row.day, close=float(row.close), metric_value=latest_metric))

    if not series:
        raise ValueError(f"no valid {metric_name} series built for {code}")

    summary = {
        "code": code,
        "report_type": report_type,
        "metric_name": metric_name,
        "basis_name": basis_name,
        "latest_close": series[-1].close,
        "latest_metric_value": round(series[-1].metric_value, 2),
    }
    return series, summary


def _build_operating_day_quarterly_days(
    matched_rows: list[MatchedRow],
    metric: str,
) -> tuple[dict[date, float], str, str, str]:
    income_report_type = _select_income_report_type(matched_rows)
    balance_report_type = _select_balance_report_type(matched_rows)
    quarterly_revenue = _quarterize_flow_item(matched_rows, income_report_type, "revenue")
    quarterly_cogs = _quarterize_flow_item(matched_rows, income_report_type, "cost_of_sales")
    ttm_revenue = _build_ttm_metric(quarterly_revenue)
    ttm_cogs = _build_ttm_metric(quarterly_cogs)
    balance_metric = _build_average_balance_metric(matched_rows, balance_report_type)

    if metric == "dso":
        quarterly_days = _build_turnover_days(balance_metric["trade_receivable"], ttm_revenue)
        metric_name = "DSO"
        basis_name = "Receivable Days"
    elif metric == "dio":
        quarterly_days = _build_turnover_days(balance_metric["inventories"], ttm_cogs)
        metric_name = "DIO"
        basis_name = "Inventory Days"
    elif metric == "dpo":
        quarterly_days = _build_turnover_days(balance_metric["trade_payable"], ttm_cogs)
        metric_name = "DPO"
        basis_name = "Payable Days"
    else:
        dso = _build_turnover_days(balance_metric["trade_receivable"], ttm_revenue)
        dio = _build_turnover_days(balance_metric["inventories"], ttm_cogs)
        dpo = _build_turnover_days(balance_metric["trade_payable"], ttm_cogs)
        common_dates = sorted(set(dso) & set(dio) & set(dpo))
        quarterly_days = {basis_date: dio[basis_date] + dso[basis_date] - dpo[basis_date] for basis_date in common_dates}
        metric_name = "CCC"
        basis_name = "Cash Conversion Cycle"
    return quarterly_days, metric_name, basis_name, balance_report_type


def _load_matched_rows_from_history(path: Path) -> list[MatchedRow]:
    out: list[MatchedRow] = []
    with path.open(encoding="utf-8", newline="") as rf:
        header = rf.readline().rstrip("\n").split("\t")
        positions = {name: idx for idx, name in enumerate(header)}
        for raw in rf:
            parts = raw.rstrip("\n").split("\t")
            row = {name: (parts[idx] if idx < len(parts) else "") for name, idx in positions.items()}
            report_type = _classify_report_type(row.get("재무제표종류", ""))
            if report_type is None:
                continue
            matched = match_item(row.get("항목코드", ""))
            if matched is None:
                continue
            item_key, item_label, _alias_index = matched
            basis_date = parse_basis_date(row.get("결산기준일", ""))
            if basis_date is None:
                continue
            value, value_mode = _pick_history_numeric_value(row, parts, positions, report_type, item_key)
            if value is None:
                continue
            try:
                number = int(str(value).replace(",", "").strip())
            except ValueError:
                continue

            out.append(
                MatchedRow(
                    report_type=report_type,
                    item_key=item_key,
                    item_label=item_label,
                    basis_date=basis_date,
                    period_label=period_label_from_date(basis_date),
                    value=number,
                    source_file=row.get("source_file", path.name),
                    source_snapshot=value_mode,
                )
            )
    return out


def _pick_history_numeric_value(
    row: dict[str, str],
    parts: list[str],
    positions: dict[str, int],
    report_type: str,
    item_key: str,
) -> tuple[str | None, str]:
    report_name = row.get("보고서종류", "")
    numeric_values = _collect_history_numeric_values(parts, positions)
    is_flow = item_key in {
        "revenue",
        "profit_loss",
        "basic_eps",
        "operating_income_loss",
        "profit_before_tax",
        "income_tax_expense",
        "finance_costs",
        "share_of_profit_loss",
        "cost_of_sales",
        "gross_profit",
        "cashflow_operating",
        "dividends_received_operating",
        "cashflow_investing",
        "dividends_paid_financing",
        "purchase_of_property_plant",
        "depreciation_expense",
    }

    if is_flow:
        if "1분기" in report_name:
            candidates = [
                ("당기 1분기 3개월", "history_q"),
                ("당기 1분기 3개월 ", "history_q"),
                ("당기 1분기", "history_q"),
                ("당기1분기", "history_q"),
                ("당기 1분기 누적", "history_ytd"),
                ("당기 1분기 누적 ", "history_ytd"),
                ("당기", "history_ytd"),
            ]
        elif "반기" in report_name:
            candidates = [
                ("당기 반기 3개월", "history_q"),
                ("당기 반기 3개월 ", "history_q"),
                ("당기반기", "history_ytd"),
                ("당기 반기", "history_ytd"),
                ("당기 반기 누적", "history_ytd"),
                ("당기 반기 누적 ", "history_ytd"),
                ("당기", "history_ytd"),
            ]
        elif "3분기" in report_name:
            candidates = [
                ("당기 3분기 3개월", "history_q"),
                ("당기 3분기 3개월 ", "history_q"),
                ("당기3분기", "history_ytd"),
                ("당기 3분기", "history_ytd"),
                ("당기 3분기 누적", "history_ytd"),
                ("당기 3분기 누적 ", "history_ytd"),
                ("당기", "history_ytd"),
            ]
        else:
            candidates = [("당기", "history_ytd"), ("당기말", "history_ytd")]
    else:
        if "1분기" in report_name:
            candidates = [("당기 1분기말", "history_q"), ("당기 1분기", "history_q"), ("당기1분기", "history_q"), ("당기", "history_q")]
        elif "반기" in report_name:
            candidates = [("당기 반기말", "history_q"), ("당기반기", "history_q"), ("당기 반기", "history_q"), ("당기", "history_q")]
        elif "3분기" in report_name:
            candidates = [("당기 3분기말", "history_q"), ("당기3분기", "history_q"), ("당기 3분기", "history_q"), ("당기", "history_q")]
        else:
            candidates = [("당기", "history_q"), ("당기말", "history_q")]

    for key, mode in candidates:
        value = (row.get(key) or "").strip()
        if re.fullmatch(r"\(?-?[\d,]+\)?", value):
            return value, mode

    # 일부 사업보고서 매출 행은 연간 총액이 표준 "당기" 칼럼이 아니라 뒤쪽 비교 칼럼에 들어간다.
    if item_key == "revenue" and "사업보고서" in report_name and numeric_values:
        return max(numeric_values, key=lambda value: abs(int(value.replace(",", "").replace("(", "-").replace(")", "")))), "history_ytd"

    # fallback: 값 컬럼이 비표준 위치에 있는 경우 숫자형 셀을 훑되 메타 컬럼은 제외한다.
    fallback_values = []
    meta_names = {
        "",
        "source_file",
        "결산기준일",
        "결산월",
        "보고서종류",
        "시장구분",
        "업종",
        "업종명",
        "재무제표종류",
        "종목코드",
        "통화",
        "항목명",
        "항목코드",
        "회사명",
    }
    for idx, name in enumerate(positions):
        if name in meta_names:
            continue
        value = parts[idx].strip() if idx < len(parts) else ""
        if re.fullmatch(r"\(?-?[\d,]+\)?", value):
            fallback_values.append(value)
    if fallback_values:
        return fallback_values[0], "history_ytd" if is_flow else "history_q"
    return None, "history_q"


def _collect_history_numeric_values(parts: list[str], positions: dict[str, int]) -> list[str]:
    meta_names = {
        "",
        "source_file",
        "결산기준일",
        "결산월",
        "보고서종류",
        "시장구분",
        "업종",
        "업종명",
        "재무제표종류",
        "종목코드",
        "통화",
        "항목명",
        "항목코드",
        "회사명",
    }
    values: list[str] = []
    for idx, name in enumerate(positions):
        if name in meta_names:
            continue
        value = parts[idx].strip() if idx < len(parts) else ""
        if re.fullmatch(r"\(?-?[\d,]+\)?", value):
            values.append(value)
    return values


def _classify_report_type(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    is_consolidated = "연결" in text
    if "재무상태표" in text:
        base = "재무상태표"
    elif "포괄손익계산서" in text:
        base = "포괄손익계산서"
    elif "손익계산서" in text:
        base = "손익계산서"
    elif "현금흐름표" in text:
        base = "현금흐름표"
    else:
        return None
    return base + ("연결" if is_consolidated else "")


def _select_income_report_type(rows: list[MatchedRow]) -> str:
    preferred = ["포괄손익계산서연결", "손익계산서연결", "포괄손익계산서", "손익계산서"]
    counts: dict[str, int] = {}
    for row in rows:
        if row.item_key != "profit_loss":
            continue
        if row.report_type not in preferred:
            continue
        counts[row.report_type] = counts.get(row.report_type, 0) + 1
    for report_type in preferred:
        if counts.get(report_type):
            return report_type
    raise ValueError("profit_loss report type not found")


def _select_balance_report_type(rows: list[MatchedRow]) -> str:
    preferred = ["재무상태표연결", "재무상태표"]
    counts: dict[str, int] = {}
    for row in rows:
        if row.item_key != "equity":
            continue
        if row.report_type not in preferred:
            continue
        counts[row.report_type] = counts.get(row.report_type, 0) + 1
    for report_type in preferred:
        if counts.get(report_type):
            return report_type
    raise ValueError("equity report type not found")


def _select_cashflow_report_type(rows: list[MatchedRow]) -> str:
    preferred = ["현금흐름표연결", "현금흐름표"]
    counts: dict[str, int] = {}
    for row in rows:
        if row.item_key != "cashflow_operating":
            continue
        if row.report_type not in preferred:
            continue
        counts[row.report_type] = counts.get(row.report_type, 0) + 1
    for report_type in preferred:
        if counts.get(report_type):
            return report_type
    raise ValueError("cashflow_operating report type not found")


def _compatible_income_report_types(report_type: str) -> set[str]:
    if report_type.endswith("연결"):
        return {"손익계산서연결", "포괄손익계산서연결"}
    return {"손익계산서", "포괄손익계산서"}


def _compatible_report_types(report_type: str) -> set[str]:
    if report_type in {"손익계산서연결", "포괄손익계산서연결", "손익계산서", "포괄손익계산서"}:
        return _compatible_income_report_types(report_type)
    return {report_type}


def _quarterize_flow_item(rows: list[MatchedRow], report_type: str, item_key: str) -> dict[date, float]:
    compatible_types = _compatible_report_types(report_type)
    selected = [
        row
        for row in rows
        if row.report_type in compatible_types and row.item_key == item_key
    ]
    by_year: dict[int, list[MatchedRow]] = {}
    for row in selected:
        by_year.setdefault(row.basis_date.year, []).append(row)

    quarterly: dict[date, float] = {}
    for year in sorted(by_year):
        prev_total = 0.0
        running_sum = 0.0
        for row in sorted(by_year[year], key=lambda r: r.basis_date):
            basis_date = row.basis_date
            raw_value = float(row.value)
            quarter = ((basis_date.month - 1) // 3) + 1
            if row.source_snapshot == "history_q":
                if quarter in (1, 2, 3):
                    quarter_value = raw_value
                    running_sum += quarter_value
                else:
                    quarter_value = raw_value - running_sum
            elif row.source_snapshot == "history_ytd":
                if quarter == 1:
                    quarter_value = raw_value
                else:
                    quarter_value = raw_value - prev_total
            elif quarter == 1:
                quarter_value = raw_value
            else:
                quarter_value = raw_value - prev_total
            quarterly[basis_date] = quarter_value
            prev_total = raw_value
    return quarterly


def _estimate_share_counts(rows: list[MatchedRow], report_type: str) -> dict[date, float]:
    compatible_types = _compatible_income_report_types(report_type)
    profit_rows = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "profit_loss" and row.basis_date.month == 12
    }
    eps_rows: dict[date, float] = {}
    for row in rows:
        if row.report_type not in compatible_types:
            continue
        if row.item_key != "basic_eps" or row.basis_date.month != 12 or not row.value:
            continue
        current = eps_rows.get(row.basis_date)
        if current is None or row.value > current:
            eps_rows[row.basis_date] = float(row.value)

    shares: dict[date, float] = {}
    for basis_date, profit in profit_rows.items():
        eps = eps_rows.get(basis_date)
        if not eps:
            continue
        estimated = profit / eps
        if estimated > 0:
            shares[basis_date] = estimated
    return shares


def _build_quarterly_eps(
    quarterly_profit: dict[date, float],
    annual_shares: dict[date, float],
) -> dict[date, float]:
    share_dates = sorted(annual_shares)
    if not share_dates:
        return {}

    quarterly_eps: dict[date, float] = {}
    share_idx = 0
    current_shares = annual_shares[share_dates[0]]
    for basis_date in sorted(quarterly_profit):
        while share_idx + 1 < len(share_dates) and share_dates[share_idx + 1] <= basis_date:
            share_idx += 1
            current_shares = annual_shares[share_dates[share_idx]]
        quarterly_eps[basis_date] = quarterly_profit[basis_date] / current_shares
    return quarterly_eps


def _build_ttm_eps(quarterly_eps: dict[date, float]) -> dict[date, float]:
    ordered = sorted(quarterly_eps.items())
    output: dict[date, float] = {}
    for idx in range(3, len(ordered)):
        basis_date = ordered[idx][0]
        output[basis_date] = sum(value for _dt, value in ordered[idx - 3 : idx + 1])
    return output


def _build_ttm_metric(quarterly_metric: dict[date, float]) -> dict[date, float]:
    ordered = sorted(quarterly_metric.items())
    output: dict[date, float] = {}
    for idx in range(3, len(ordered)):
        basis_date = ordered[idx][0]
        output[basis_date] = sum(value for _dt, value in ordered[idx - 3 : idx + 1])
    return output


def _build_quarterly_nopat(
    quarterly_ebit: dict[date, float],
    quarterly_pretax: dict[date, float],
    quarterly_tax: dict[date, float],
) -> dict[date, float]:
    tax_rates = [
        min(max(quarterly_tax[basis_date] / pretax, 0.0), 0.5)
        for basis_date, pretax in quarterly_pretax.items()
        if basis_date in quarterly_tax and pretax > 0
    ]
    default_tax_rate = sum(tax_rates) / len(tax_rates) if tax_rates else 0.25

    output: dict[date, float] = {}
    for basis_date, ebit in quarterly_ebit.items():
        pretax = quarterly_pretax.get(basis_date)
        tax = quarterly_tax.get(basis_date)
        if pretax is not None and tax is not None and pretax > 0:
            tax_rate = min(max(tax / pretax, 0.0), 0.5)
        else:
            tax_rate = default_tax_rate
        output[basis_date] = ebit * (1.0 - tax_rate)
    return output


def _build_quarterly_metric_per_share(
    quarterly_metric: dict[date, float],
    annual_shares: dict[date, float],
) -> dict[date, float]:
    share_dates = sorted(annual_shares)
    if not share_dates:
        return {}

    output: dict[date, float] = {}
    share_idx = 0
    current_shares = annual_shares[share_dates[0]]
    for basis_date in sorted(quarterly_metric):
        while share_idx + 1 < len(share_dates) and share_dates[share_idx + 1] <= basis_date:
            share_idx += 1
            current_shares = annual_shares[share_dates[share_idx]]
        output[basis_date] = quarterly_metric[basis_date] / current_shares
    return output


def _build_average_balance_metric(
    rows: list[MatchedRow],
    balance_report_type: str,
) -> dict[str, dict[date, float]]:
    compatible_types = {balance_report_type}
    output: dict[str, dict[date, float]] = {}
    for item_key in ("trade_receivable", "trade_payable", "inventories"):
        raw = {
            row.basis_date: float(row.value)
            for row in rows
            if row.report_type in compatible_types and row.item_key == item_key
        }
        output[item_key] = _average_adjacent_balance(raw)
    return output


def _average_adjacent_balance(values: dict[date, float]) -> dict[date, float]:
    ordered = sorted(values.items())
    output: dict[date, float] = {}
    prev_value: float | None = None
    for basis_date, value in ordered:
        if prev_value is None:
            output[basis_date] = value
        else:
            output[basis_date] = (prev_value + value) / 2
        prev_value = value
    return output


def _build_turnover_days(
    average_balance: dict[date, float],
    ttm_base: dict[date, float],
) -> dict[date, float]:
    common_dates = sorted(set(average_balance) & set(ttm_base))
    output: dict[date, float] = {}
    for basis_date in common_dates:
        base = ttm_base[basis_date]
        if base <= 0:
            continue
        output[basis_date] = average_balance[basis_date] / base * 365
    return output


def _build_net_debt_series(
    rows: list[MatchedRow],
    balance_report_type: str,
    annual_shares: dict[date, float],
) -> dict[date, float]:
    compatible_types = {balance_report_type}
    cash = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "cash_and_cash_equivalents"
    }
    short_debt = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "short_term_borrowings"
    }
    long_debt = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "long_term_borrowings_gross"
    }
    share_dates = sorted(annual_shares)
    if not share_dates:
        return {}

    output: dict[date, float] = {}
    share_idx = 0
    current_shares = annual_shares[share_dates[0]]
    for basis_date in sorted(set(cash) | set(short_debt) | set(long_debt)):
        while share_idx + 1 < len(share_dates) and share_dates[share_idx + 1] <= basis_date:
            share_idx += 1
            current_shares = annual_shares[share_dates[share_idx]]
        if current_shares <= 0:
            continue
        output[basis_date] = short_debt.get(basis_date, 0.0) + long_debt.get(basis_date, 0.0) - cash.get(basis_date, 0.0)
    return output


def _build_invested_capital_series(
    rows: list[MatchedRow],
    balance_report_type: str,
) -> dict[date, float]:
    compatible_types = {balance_report_type}
    current_assets = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "current_assets"
    }
    cash = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "cash_and_cash_equivalents"
    }
    current_liabilities = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "current_liabilities"
    }
    short_debt = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "short_term_borrowings"
    }
    property_plant = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type in compatible_types and row.item_key == "property_plant_and_equipment"
    }

    output: dict[date, float] = {}
    for basis_date in sorted(set(current_assets) & set(current_liabilities) & set(property_plant)):
        operating_working_capital = (
            current_assets[basis_date]
            - cash.get(basis_date, 0.0)
            - (current_liabilities[basis_date] - short_debt.get(basis_date, 0.0))
        )
        invested_capital = operating_working_capital + property_plant[basis_date]
        if invested_capital > 0:
            output[basis_date] = invested_capital
    return output


def _estimate_market_cap(close_price: float, annual_shares: dict[date, float], day: date) -> float | None:
    shares = _estimate_shares_at_day(annual_shares, day)
    if shares is None:
        return None
    return close_price * shares


def _estimate_shares_at_day(annual_shares: dict[date, float], day: date) -> float | None:
    share_dates = sorted(annual_shares)
    if not share_dates:
        return None
    current_shares = annual_shares[share_dates[0]]
    for share_date in share_dates:
        if share_date <= day:
            current_shares = annual_shares[share_date]
        else:
            break
    return current_shares


def _build_book_value_per_share(
    rows: list[MatchedRow],
    report_type: str,
    annual_shares: dict[date, float],
) -> dict[date, float]:
    share_dates = sorted(annual_shares)
    if not share_dates:
        return {}

    equity_rows = {
        row.basis_date: float(row.value)
        for row in rows
        if row.report_type == report_type and row.item_key == "equity"
    }

    output: dict[date, float] = {}
    share_idx = 0
    current_shares = annual_shares[share_dates[0]]
    for basis_date in sorted(equity_rows):
        while share_idx + 1 < len(share_dates) and share_dates[share_idx + 1] <= basis_date:
            share_idx += 1
            current_shares = annual_shares[share_dates[share_idx]]
        if current_shares > 0:
            output[basis_date] = equity_rows[basis_date] / current_shares
    return output


def render_band_html(
    title: str,
    points: list[DailyBandPoint],
    summary: dict[str, float | str],
    nav_html: str = "",
) -> str:
    width = 980
    height = 420
    pad_left = 64
    pad_right = 110
    pad_top = 24
    pad_bottom = 44

    y_values: list[float] = []
    for row in points:
        y_values.extend([row.close, row.low_band, row.q1_band, row.mid_band, row.q3_band, row.high_band])
    y_min, y_max = _compute_chart_y_bounds(points)
    x_min = points[0].day
    x_max = points[-1].day
    x_span = max((x_max - x_min).days, 1)
    y_span = max(y_max - y_min, 1.0)

    def x_pos(day: date) -> float:
        return pad_left + ((day - x_min).days / x_span) * (width - pad_left - pad_right)

    def y_pos(value: float) -> float:
        return pad_top + (1 - ((value - y_min) / y_span)) * (height - pad_top - pad_bottom)

    def polyline(values: list[tuple[date, float]]) -> str:
        return " ".join(f"{x_pos(day):.2f},{y_pos(val):.2f}" for day, val in values)

    close_line = polyline([(row.day, row.close) for row in points])
    low_line = polyline([(row.day, row.low_band) for row in points])
    q1_line = polyline([(row.day, row.q1_band) for row in points])
    mid_line = polyline([(row.day, row.mid_band) for row in points])
    q3_line = polyline([(row.day, row.q3_band) for row in points])
    high_line = polyline([(row.day, row.high_band) for row in points])

    grid = []
    for idx in range(6):
        value = y_min + (y_span / 5) * idx
        y = y_pos(value)
        grid.append(f"<line x1='{pad_left}' y1='{y:.2f}' x2='{width-pad_right}' y2='{y:.2f}' stroke='#e5e7eb' />")
        grid.append(
            f"<text x='{pad_left-8}' y='{y+4:.2f}' text-anchor='end' font-size='12' fill='#6b7280'>{int(value):,}</text>"
        )

    year_ticks = []
    start_year = x_min.year
    end_year = x_max.year
    for year in range(start_year, end_year + 1):
        tick_day = date(year, 1, 1)
        if tick_day < x_min or tick_day > x_max:
            continue
        x = x_pos(tick_day)
        year_ticks.append(f"<line x1='{x:.2f}' y1='{pad_top}' x2='{x:.2f}' y2='{height-pad_bottom}' stroke='#f3f4f6' />")
        year_ticks.append(
            f"<text x='{x:.2f}' y='{height-14}' text-anchor='middle' font-size='12' fill='#6b7280'>{year}</text>"
        )

    legend = [
        ("#22c55e", "주가"),
        ("#111827", f"{summary['high_multiple']}x"),
        ("#6b7280", f"{summary['q3_multiple']}x"),
        ("#9ca3af", f"{summary['mid_multiple']}x"),
        ("#cbd5e1", f"{summary['q1_multiple']}x"),
        ("#e5e7eb", f"{summary['low_multiple']}x"),
    ]
    legend_html = []
    lx = width - pad_right + 16
    ly = 110
    for color, label in legend:
        legend_html.append(f"<line x1='{lx}' y1='{ly}' x2='{lx+16}' y2='{ly}' stroke='{color}' stroke-width='2.5' />")
        legend_html.append(f"<text x='{lx+24}' y='{ly+4}' font-size='12' fill='#374151'>{html.escape(label)}</text>")
        ly += 24

    return f"""
<!doctype html>
<html lang='ko'>
<head>
  <meta charset='utf-8'>
  <title>{html.escape(title)}</title>
</head>
<body style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 24px; color: #111827;'>
  {nav_html}
  <h2 style='margin:0 0 8px;'>{html.escape(title)}</h2>
  <p style='margin:0 0 16px; color:#4b5563;'>
    최근 종가 {summary['latest_close']:,.0f}원 / {html.escape(str(summary['basis_name']))} {summary['latest_metric_basis']:,.2f}원 / 최근 {html.escape(str(summary['metric_name']))} {summary['latest_multiple']}x / 기준 {html.escape(str(summary['report_type']))}
  </p>
  <svg width='{width}' height='{height}' viewBox='0 0 {width} {height}' role='img' aria-label='{html.escape(title)}'>
    <rect x='0' y='0' width='{width}' height='{height}' fill='white' />
    {''.join(grid)}
    {''.join(year_ticks)}
    <polyline fill='none' stroke='#e5e7eb' stroke-width='2' points='{low_line}' />
    <polyline fill='none' stroke='#cbd5e1' stroke-width='2' points='{q1_line}' />
    <polyline fill='none' stroke='#9ca3af' stroke-width='2' points='{mid_line}' />
    <polyline fill='none' stroke='#6b7280' stroke-width='2' points='{q3_line}' />
    <polyline fill='none' stroke='#111827' stroke-width='2' points='{high_line}' />
    <polyline fill='none' stroke='#22c55e' stroke-width='2.5' points='{close_line}' />
    {''.join(legend_html)}
  </svg>
</body>
</html>
"""


def render_metric_overlay_html(
    title: str,
    points: list[DailyMetricPoint],
    summary: dict[str, float | str],
    nav_html: str = "",
) -> str:
    width = 980
    height = 420
    pad_left = 64
    pad_right = 84
    pad_top = 24
    pad_bottom = 44
    x_min = points[0].day
    x_max = points[-1].day
    x_span = max((x_max - x_min).days, 1)

    price_values = [row.close for row in points]
    metric_values = [row.metric_value for row in points]
    price_min, price_max = _compute_overlay_axis_bounds(price_values)
    metric_min, metric_max = _compute_overlay_axis_bounds(metric_values)
    price_span = max(price_max - price_min, 1.0)
    metric_span = max(metric_max - metric_min, 1.0)

    def x_pos(day: date) -> float:
        return pad_left + ((day - x_min).days / x_span) * (width - pad_left - pad_right)

    def y_price(value: float) -> float:
        return pad_top + (1 - ((value - price_min) / price_span)) * (height - pad_top - pad_bottom)

    def y_metric(value: float) -> float:
        return pad_top + (1 - ((value - metric_min) / metric_span)) * (height - pad_top - pad_bottom)

    def polyline(values: list[tuple[date, float]], y_fn) -> str:
        return " ".join(f"{x_pos(day):.2f},{y_fn(val):.2f}" for day, val in values)

    price_line = polyline([(row.day, row.close) for row in points], y_price)
    metric_line = polyline([(row.day, row.metric_value) for row in points], y_metric)

    grid = []
    for idx in range(6):
        price_value = price_min + (price_span / 5) * idx
        metric_value = metric_min + (metric_span / 5) * idx
        y = y_price(price_value)
        grid.append(f"<line x1='{pad_left}' y1='{y:.2f}' x2='{width-pad_right}' y2='{y:.2f}' stroke='#e5e7eb' />")
        grid.append(f"<text x='{pad_left-8}' y='{y+4:.2f}' text-anchor='end' font-size='12' fill='#6b7280'>{int(price_value):,}</text>")
        grid.append(f"<text x='{width-pad_right+8}' y='{y+4:.2f}' text-anchor='start' font-size='12' fill='#6b7280'>{metric_value:.0f}</text>")

    year_ticks = []
    for year in range(x_min.year, x_max.year + 1):
        tick_day = date(year, 1, 1)
        if tick_day < x_min or tick_day > x_max:
            continue
        x = x_pos(tick_day)
        year_ticks.append(f"<line x1='{x:.2f}' y1='{pad_top}' x2='{x:.2f}' y2='{height-pad_bottom}' stroke='#f3f4f6' />")
        year_ticks.append(f"<text x='{x:.2f}' y='{height-14}' text-anchor='middle' font-size='12' fill='#6b7280'>{year}</text>")

    return f"""
<!doctype html>
<html lang='ko'>
<head>
  <meta charset='utf-8'>
  <title>{html.escape(title)}</title>
</head>
<body style='font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 24px; color: #111827;'>
  {nav_html}
  <h2 style='margin:0 0 8px;'>{html.escape(title)}</h2>
  <p style='margin:0 0 16px; color:#4b5563;'>
    최근 종가 {summary['latest_close']:,.0f}원 / 최근 {html.escape(str(summary['metric_name']))} {summary['latest_metric_value']:.2f}일 / 기준 {html.escape(str(summary['report_type']))}
  </p>
  <svg width='{width}' height='{height}' viewBox='0 0 {width} {height}' role='img' aria-label='{html.escape(title)}'>
    <rect x='0' y='0' width='{width}' height='{height}' fill='white' />
    {''.join(grid)}
    {''.join(year_ticks)}
    <polyline fill='none' stroke='#111827' stroke-width='2.5' points='{price_line}' />
    <polyline fill='none' stroke='#2563eb' stroke-width='2.5' points='{metric_line}' />
    <text x='{pad_left}' y='16' font-size='12' fill='#111827'>주가</text>
    <text x='{width-pad_right+8}' y='16' font-size='12' fill='#2563eb'>{html.escape(str(summary['metric_name']))} (days)</text>
  </svg>
</body>
</html>
"""


def render_per_band_html(title: str, points: list[DailyBandPoint], summary: dict[str, float | str]) -> str:
    return render_band_html(title, points, summary)


def _compute_chart_y_bounds(points: list[DailyBandPoint]) -> tuple[float, float]:
    if not points:
        return 0.0, 1.0
    recent_window = min(252, len(points))
    recent_points = points[-recent_window:]
    recent_values = _flatten_point_values(recent_points)
    all_values = sorted(_flatten_point_values(points))
    if not recent_values or not all_values:
        return 0.0, 1.0

    lower_focus = min(recent_values)
    upper_focus = max(recent_values)
    lower_percentile = _percentile_value(all_values, 0.05)
    upper_percentile = _percentile_value(all_values, 0.95)
    y_min = max(0.0, min(lower_focus, lower_percentile) * 0.92)
    y_max = max(upper_focus, upper_percentile) * 1.08
    if y_max <= y_min:
        y_max = y_min + max(abs(y_min) * 0.08, 1.0)
    return y_min, y_max


def _flatten_point_values(points: list[DailyBandPoint]) -> list[float]:
    values: list[float] = []
    for row in points:
        values.extend([row.close, row.low_band, row.q1_band, row.mid_band, row.q3_band, row.high_band])
    return values


def _percentile_value(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    idx = int((len(sorted_values) - 1) * ratio)
    return sorted_values[max(0, min(idx, len(sorted_values) - 1))]


def _compute_overlay_axis_bounds(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 1.0
    lower = min(values)
    upper = max(values)
    if lower == upper:
        padding = max(abs(lower) * 0.08, 1.0)
        if lower < 0:
            return lower - padding, upper + padding
        return max(0.0, lower - padding), upper + padding
    span = upper - lower
    lower_bound = lower - span * 0.08
    upper_bound = upper + span * 0.08
    if lower < 0:
        return lower_bound, upper_bound
    return max(0.0, lower_bound), upper_bound


def _compute_trailing_return(close_values: list[float], periods_back: int) -> float:
    if len(close_values) < 2:
        return 0.0
    ref_idx = max(0, len(close_values) - 1 - periods_back)
    reference = close_values[ref_idx]
    latest = close_values[-1]
    if reference <= 0:
        return 0.0
    return (latest / reference) - 1.0


def _score_linear(value: float, low: float, high: float) -> float:
    if high <= low:
        return 50.0
    ratio = (value - low) / (high - low)
    return max(0.0, min(100.0, ratio * 100.0))


def _score_inverse_linear(value: float, low: float, high: float) -> float:
    return 100.0 - _score_linear(value, low, high)


def _score_centered_improvement(value: float, scale: float = 10.0) -> float:
    if scale <= 0:
        return 50.0
    normalized = max(-4.0, min(4.0, value / scale))
    return max(0.0, min(100.0, 50.0 + normalized * 25.0))


def _multiple_position_score(summary: dict[str, float | str]) -> float:
    low = float(summary["low_multiple"])
    high = float(summary["high_multiple"])
    latest = float(summary["latest_multiple"])
    return _score_inverse_linear(latest, low, high)


def _build_valuation_score_snapshot(
    company_code: str,
    data_dir: Path | None,
    prices: list[DailyPrice],
    history_file: Path | None = None,
) -> dict[str, float]:
    per_score = 50.0
    pbr_score = 50.0
    psr_score = 50.0
    metric_count = 0
    default = {
        "per_score": per_score,
        "pbr_score": pbr_score,
        "psr_score": psr_score,
        "valuation_score": 50.0,
        "valuation_metric_count": 0.0,
    }
    if data_dir is None:
        return default

    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        return default

    try:
        income_report_type = _select_income_report_type(matched_rows)
        share_counts = _estimate_share_counts(matched_rows, income_report_type)
    except Exception:
        return default
    if not share_counts:
        return default

    try:
        balance_report_type = _select_balance_report_type(matched_rows)
    except Exception:
        balance_report_type = None

    quarterly_profit = _quarterize_flow_item(matched_rows, income_report_type, "profit_loss")
    quarterly_sales = _quarterize_flow_item(matched_rows, income_report_type, "revenue")
    per_basis = _build_ttm_eps(_build_quarterly_eps(quarterly_profit, share_counts)) if len(quarterly_profit) >= 4 else {}
    psr_basis = _build_ttm_metric(_build_quarterly_metric_per_share(quarterly_sales, share_counts)) if len(quarterly_sales) >= 4 else {}
    pbr_basis = _build_book_value_per_share(matched_rows, balance_report_type, share_counts) if balance_report_type else {}

    per_summary = _build_multiple_summary(prices, per_basis, code=code, report_type=income_report_type, metric_name="PER", basis_name="TTM EPS")
    if per_summary is not None:
        per_score = _multiple_position_score(per_summary)
        metric_count += 1

    pbr_summary = _build_multiple_summary(prices, pbr_basis, code=code, report_type=balance_report_type or "", metric_name="PBR", basis_name="BPS")
    if pbr_summary is not None:
        pbr_score = _multiple_position_score(pbr_summary)
        metric_count += 1

    psr_summary = _build_multiple_summary(prices, psr_basis, code=code, report_type=income_report_type, metric_name="PSR", basis_name="TTM Sales/Share")
    if psr_summary is not None:
        psr_score = _multiple_position_score(psr_summary)
        metric_count += 1

    valuation_score = (per_score + pbr_score + psr_score) / 3.0
    return {
        "per_score": per_score,
        "pbr_score": pbr_score,
        "psr_score": psr_score,
        "valuation_score": valuation_score,
        "valuation_metric_count": float(metric_count),
    }


def _build_multiple_summary(
    prices: list[DailyPrice],
    basis_series: dict[date, float],
    *,
    code: str,
    report_type: str,
    metric_name: str,
    basis_name: str,
) -> dict[str, float | str] | None:
    if not prices or not basis_series:
        return None
    series: list[DailyBandPoint] = []
    basis_dates = sorted(basis_series)
    basis_idx = 0
    latest_basis: float | None = None
    for row in prices:
        while basis_idx < len(basis_dates) and basis_dates[basis_idx] <= row.day:
            latest_basis = basis_series[basis_dates[basis_idx]]
            basis_idx += 1
        if latest_basis is None or latest_basis <= 0:
            continue
        multiple = row.close / latest_basis
        series.append(
            DailyBandPoint(
                day=row.day,
                close=float(row.close),
                metric_basis=latest_basis,
                multiple=multiple,
                low_band=0.0,
                q1_band=0.0,
                mid_band=0.0,
                q3_band=0.0,
                high_band=0.0,
            )
        )
    if not series:
        return None
    levels = _compute_band_levels([row.multiple for row in series if row.multiple > 0])
    return {
        "code": code,
        "report_type": report_type,
        "low_multiple": round(levels[0], 2),
        "q1_multiple": round(levels[1], 2),
        "mid_multiple": round(levels[2], 2),
        "q3_multiple": round(levels[3], 2),
        "high_multiple": round(levels[4], 2),
        "latest_close": series[-1].close,
        "metric_name": metric_name,
        "basis_name": basis_name,
        "latest_metric_basis": round(series[-1].metric_basis, 2),
        "latest_multiple": round(series[-1].multiple, 2),
    }


def _build_quality_score_snapshot(
    company_code: str,
    data_dir: Path,
    history_file: Path | None,
) -> dict[str, float]:
    code = normalize_code(company_code)
    matched_rows = _load_matched_rows(code, data_dir, history_file)
    if not matched_rows:
        raise ValueError(f"no financial rows found for {code}")

    income_report_type = _select_income_report_type(matched_rows)
    quality_checks: list[bool] = []

    quarterly_ebit = _quarterize_flow_item(matched_rows, income_report_type, "operating_income_loss")
    ttm_ebit = _build_ttm_metric(quarterly_ebit)
    if ttm_ebit:
        quality_checks.append(ttm_ebit[sorted(ttm_ebit)[-1]] > 0)

    quarterly_depr = _quarterize_flow_item(matched_rows, income_report_type, "depreciation_expense")
    ttm_depr = _build_ttm_metric(quarterly_depr)
    common_ebitda_dates = sorted(set(ttm_ebit) & set(ttm_depr))
    if common_ebitda_dates:
        latest_date = common_ebitda_dates[-1]
        quality_checks.append((ttm_ebit[latest_date] + ttm_depr[latest_date]) > 0)

    try:
        cashflow_report_type = _select_cashflow_report_type(matched_rows)
    except Exception:
        cashflow_report_type = None
    if cashflow_report_type:
        quarterly_ocf = _quarterize_flow_item(matched_rows, cashflow_report_type, "cashflow_operating")
        ttm_ocf = _build_ttm_metric(quarterly_ocf)
        if ttm_ocf:
            quality_checks.append(ttm_ocf[sorted(ttm_ocf)[-1]] > 0)

        quarterly_capex = _quarterize_flow_item(matched_rows, cashflow_report_type, "purchase_of_property_plant")
        ttm_capex = _build_ttm_metric(quarterly_capex)
        common_fcf_dates = sorted(set(ttm_ocf) & set(ttm_capex))
        if common_fcf_dates:
            latest_date = common_fcf_dates[-1]
            quality_checks.append((ttm_ocf[latest_date] - abs(ttm_capex[latest_date])) > 0)

    quarterly_pretax = _quarterize_flow_item(matched_rows, income_report_type, "profit_before_tax")
    quarterly_tax = _quarterize_flow_item(matched_rows, income_report_type, "income_tax_expense")
    quarterly_nopat = _build_quarterly_nopat(quarterly_ebit, quarterly_pretax, quarterly_tax)
    ttm_nopat = _build_ttm_metric(quarterly_nopat)
    if ttm_nopat:
        quality_checks.append(ttm_nopat[sorted(ttm_nopat)[-1]] > 0)

    if not quality_checks:
        return {"quality_score": 0.0, "quality_metric_count": 0.0}
    positives = sum(1 for item in quality_checks if item)
    return {
        "quality_score": (positives / len(quality_checks)) * 100.0,
        "quality_metric_count": float(len(quality_checks)),
    }


SCORE_LABEL_HIGH = 65.0
SCORE_LABEL_LOW = 45.0
SCORE_LABEL_MID = 55.0


def _score_label(financial_score: float, price_score: float) -> str:
    if financial_score >= SCORE_LABEL_HIGH and price_score >= SCORE_LABEL_HIGH:
        return "설명되는 상승"
    if financial_score >= SCORE_LABEL_HIGH and price_score < SCORE_LABEL_LOW:
        return "저평가 대기"
    if financial_score < SCORE_LABEL_LOW and price_score >= SCORE_LABEL_HIGH:
        return "기대 선반영"
    if financial_score >= SCORE_LABEL_MID and price_score >= SCORE_LABEL_MID:
        return "동행 강화"
    return "관찰 필요"


def _compute_band_levels(
    values: list[float],
    low_ratio: float = 0.1,
    high_ratio: float = 0.9,
) -> list[float]:
    positive_values = sorted(value for value in values if value > 0)
    if not positive_values:
        return [0.0] * 5

    low = _percentile_value(positive_values, low_ratio)
    high = _percentile_value(positive_values, high_ratio)
    if high < low:
        low, high = high, low
    step = (high - low) / 4 if high > low else 0.0
    return [low + step * idx for idx in range(5)]


def write_per_band_html(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    output_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> Path:
    points, summary = build_per_band_series(
        company_code=company_code,
        data_dir=data_dir,
        price_cache_dir=price_cache_dir,
        history_file=history_file,
        years=years,
        refresh_prices=refresh_prices,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{normalize_code(company_code)}_per_band.html"
    title = f"{normalize_code(company_code)} PER Band"
    out_path.write_text(render_per_band_html(title, points, summary), encoding="utf-8")
    return out_path


def write_pbr_band_html(
    company_code: str,
    data_dir: Path,
    price_cache_dir: Path,
    output_dir: Path,
    history_file: Path | None = None,
    years: int = 5,
    refresh_prices: bool = False,
) -> Path:
    points, summary = build_pbr_band_series(
        company_code=company_code,
        data_dir=data_dir,
        price_cache_dir=price_cache_dir,
        history_file=history_file,
        years=years,
        refresh_prices=refresh_prices,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{normalize_code(company_code)}_pbr_band.html"
    title = f"{normalize_code(company_code)} PBR Band"
    out_path.write_text(render_band_html(title, points, summary), encoding="utf-8")
    return out_path
