from datetime import date, timedelta

import pytest

from company_text import MatchedRow
from valuation_band import (
    SCORE_LABEL_HIGH,
    SCORE_LABEL_LOW,
    _compute_chart_y_bounds,
    _compute_overlay_axis_bounds,
    _compute_band_levels,
    _build_average_balance_metric,
    _build_book_value_per_share,
    _build_invested_capital_series,
    _build_quarterly_metric_per_share,
    _build_quarterly_eps,
    _build_quarterly_nopat,
    _build_ttm_metric,
    _build_ttm_eps,
    _build_turnover_days,
    _score_centered_improvement,
    _score_label,
    build_company_score_snapshot,
    build_financial_score_snapshot,
    build_operating_day_change,
    build_price_score_snapshot,
    build_operating_day_latest,
    _estimate_share_counts,
    _quarterize_flow_item,
    fetch_naver_daily_prices,
    render_metric_overlay_html,
    build_pbr_band_series,
    build_pocf_band_series,
    build_per_band_series,
    build_psr_band_series,
    render_band_html,
)


def test_quarterize_flow_item_from_ytd_values() -> None:
    rows = [
        MatchedRow("손익계산서", "profit_loss", "당기순이익", date(2025, 3, 31), "2025Q1", 100, "a.txt", "20250101"),
        MatchedRow("손익계산서", "profit_loss", "당기순이익", date(2025, 6, 30), "2025Q2", 250, "b.txt", "20250701"),
        MatchedRow("손익계산서", "profit_loss", "당기순이익", date(2025, 9, 30), "2025Q3", 330, "c.txt", "20251001"),
        MatchedRow("손익계산서", "profit_loss", "당기순이익", date(2025, 12, 31), "2025Q4", 500, "d.txt", "20260201"),
    ]
    result = _quarterize_flow_item(rows, "손익계산서", "profit_loss")

    assert result == {
        date(2025, 3, 31): 100.0,
        date(2025, 6, 30): 150.0,
        date(2025, 9, 30): 80.0,
        date(2025, 12, 31): 170.0,
    }


def test_estimate_share_counts_from_profit_and_eps() -> None:
    rows = [
        MatchedRow("손익계산서", "profit_loss", "당기순이익", date(2024, 12, 31), "2024Q4", 1000, "a.txt", "20250101"),
        MatchedRow("손익계산서", "basic_eps", "기본주당이익", date(2024, 12, 31), "2024Q4", 100, "a.txt", "20250101"),
    ]
    shares = _estimate_share_counts(rows, "손익계산서")

    assert shares == {date(2024, 12, 31): 10.0}


def test_build_quarterly_eps_and_ttm() -> None:
    quarterly_profit = {
        date(2024, 3, 31): 100.0,
        date(2024, 6, 30): 150.0,
        date(2024, 9, 30): 200.0,
        date(2024, 12, 31): 250.0,
        date(2025, 3, 31): 300.0,
    }
    annual_shares = {
        date(2023, 12, 31): 10.0,
        date(2024, 12, 31): 20.0,
    }
    quarterly_eps = _build_quarterly_eps(quarterly_profit, annual_shares)
    ttm = _build_ttm_eps(quarterly_eps)

    assert quarterly_eps[date(2024, 6, 30)] == 15.0
    assert quarterly_eps[date(2025, 3, 31)] == 15.0
    assert ttm[date(2024, 12, 31)] == 57.5
    assert ttm[date(2025, 3, 31)] == 62.5


def test_build_book_value_per_share() -> None:
    rows = [
        MatchedRow("재무상태표연결", "equity", "자본총계", date(2024, 12, 31), "2024Q4", 1000, "a.txt", "x"),
        MatchedRow("재무상태표연결", "equity", "자본총계", date(2025, 3, 31), "2025Q1", 1200, "b.txt", "x"),
    ]
    shares = {date(2023, 12, 31): 10.0, date(2024, 12, 31): 20.0}
    out = _build_book_value_per_share(rows, "재무상태표연결", shares)

    assert out[date(2024, 12, 31)] == 50.0
    assert out[date(2025, 3, 31)] == 60.0


def test_build_quarterly_metric_per_share() -> None:
    metric = {
        date(2024, 3, 31): 1000.0,
        date(2024, 6, 30): 1200.0,
        date(2025, 3, 31): 1500.0,
    }
    shares = {date(2023, 12, 31): 10.0, date(2024, 12, 31): 20.0}
    out = _build_quarterly_metric_per_share(metric, shares)

    assert out[date(2024, 3, 31)] == 100.0
    assert out[date(2024, 6, 30)] == 120.0
    assert out[date(2025, 3, 31)] == 75.0


def test_build_quarterly_nopat_clamps_tax_rate_and_uses_default() -> None:
    quarterly_ebit = {
        date(2024, 3, 31): 100.0,
        date(2024, 6, 30): 120.0,
        date(2024, 9, 30): 140.0,
        date(2024, 12, 31): 160.0,
        date(2025, 3, 31): 180.0,
    }
    quarterly_pretax = {
        date(2024, 3, 31): 80.0,
        date(2024, 6, 30): 100.0,
        date(2024, 9, 30): 120.0,
        date(2024, 12, 31): -50.0,
    }
    quarterly_tax = {
        date(2024, 3, 31): 16.0,
        date(2024, 6, 30): 60.0,
        date(2024, 9, 30): 24.0,
        date(2024, 12, 31): 5.0,
    }

    out = _build_quarterly_nopat(quarterly_ebit, quarterly_pretax, quarterly_tax)

    assert out[date(2024, 3, 31)] == 80.0
    assert out[date(2024, 6, 30)] == 60.0
    assert out[date(2024, 12, 31)] == 112.0
    assert out[date(2025, 3, 31)] == pytest.approx(126.0)


def test_build_invested_capital_series() -> None:
    rows = [
        MatchedRow("재무상태표연결", "current_assets", "유동자산", date(2024, 12, 31), "2024Q4", 1000, "a.txt", "x"),
        MatchedRow("재무상태표연결", "cash_and_cash_equivalents", "현금및현금성자산", date(2024, 12, 31), "2024Q4", 100, "a.txt", "x"),
        MatchedRow("재무상태표연결", "current_liabilities", "유동부채", date(2024, 12, 31), "2024Q4", 500, "a.txt", "x"),
        MatchedRow("재무상태표연결", "short_term_borrowings", "단기차입금", date(2024, 12, 31), "2024Q4", 50, "a.txt", "x"),
        MatchedRow("재무상태표연결", "property_plant_and_equipment", "유형자산", date(2024, 12, 31), "2024Q4", 700, "a.txt", "x"),
    ]

    out = _build_invested_capital_series(rows, "재무상태표연결")

    assert out == {date(2024, 12, 31): 1150.0}


def test_build_ttm_metric_for_ebitda_minus_capex() -> None:
    quarterly_metric = {
        date(2024, 3, 31): 10.0,
        date(2024, 6, 30): 20.0,
        date(2024, 9, 30): 30.0,
        date(2024, 12, 31): 40.0,
        date(2025, 3, 31): 50.0,
    }

    out = _build_ttm_metric(quarterly_metric)

    assert out[date(2024, 12, 31)] == 100.0
    assert out[date(2025, 3, 31)] == 140.0


def test_build_turnover_days() -> None:
    average_balance = {
        date(2024, 12, 31): 100.0,
        date(2025, 3, 31): 120.0,
    }
    ttm_base = {
        date(2024, 12, 31): 730.0,
        date(2025, 3, 31): 1460.0,
    }

    out = _build_turnover_days(average_balance, ttm_base)

    assert out[date(2024, 12, 31)] == 50.0
    assert out[date(2025, 3, 31)] == 30.0


def test_build_average_balance_metric() -> None:
    rows = [
        MatchedRow("재무상태표연결", "trade_receivable", "매출채권", date(2024, 9, 30), "2024Q3", 100, "a.txt", "x"),
        MatchedRow("재무상태표연결", "trade_receivable", "매출채권", date(2024, 12, 31), "2024Q4", 140, "a.txt", "x"),
        MatchedRow("재무상태표연결", "trade_payable", "매입채무", date(2024, 12, 31), "2024Q4", 80, "a.txt", "x"),
        MatchedRow("재무상태표연결", "inventories", "재고자산", date(2024, 12, 31), "2024Q4", 60, "a.txt", "x"),
    ]

    out = _build_average_balance_metric(rows, "재무상태표연결")

    assert out["trade_receivable"][date(2024, 12, 31)] == 120.0
    assert out["trade_payable"][date(2024, 12, 31)] == 80.0
    assert out["inventories"][date(2024, 12, 31)] == 60.0


def test_build_operating_day_latest(tmp_path) -> None:
    content = (
        "종목코드\t회사명\t재무제표종류\t보고서종류\t결산기준일\t항목코드\t항목명\t당기\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2024-03-31\tifrs-full_Revenue\t매출액\t180\n"
        "[000001]\t테스트\t손익계산서연결\t반기보고서\t2024-06-30\tifrs-full_Revenue\t매출액\t360\n"
        "[000001]\t테스트\t손익계산서연결\t3분기보고서\t2024-09-30\tifrs-full_Revenue\t매출액\t540\n"
        "[000001]\t테스트\t손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_Revenue\t매출액\t730\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2024-03-31\tifrs_CostOfSales\t매출원가\t90\n"
        "[000001]\t테스트\t손익계산서연결\t반기보고서\t2024-06-30\tifrs_CostOfSales\t매출원가\t180\n"
        "[000001]\t테스트\t손익계산서연결\t3분기보고서\t2024-09-30\tifrs_CostOfSales\t매출원가\t270\n"
        "[000001]\t테스트\t손익계산서연결\t사업보고서\t2024-12-31\tifrs_CostOfSales\t매출원가\t365\n"
        "[000001]\t테스트\t재무상태표연결\t1분기보고서\t2024-03-31\tifrs-full_Equity\t자본총계\t100\n"
        "[000001]\t테스트\t재무상태표연결\t1분기보고서\t2024-03-31\tTradeReceivable\t매출채권\t70\n"
        "[000001]\t테스트\t재무상태표연결\t반기보고서\t2024-06-30\tTradeReceivable\t매출채권\t72\n"
        "[000001]\t테스트\t재무상태표연결\t3분기보고서\t2024-09-30\tTradeReceivable\t매출채권\t74\n"
        "[000001]\t테스트\t재무상태표연결\t사업보고서\t2024-12-31\tTradeReceivable\t매출채권\t73\n"
        "[000001]\t테스트\t재무상태표연결\t사업보고서\t2024-12-31\tTradePayable\t매입채무\t36\n"
        "[000001]\t테스트\t재무상태표연결\t사업보고서\t2024-12-31\tifrs_Inventories\t재고자산\t50\n"
        "[000001]\t테스트\t포괄손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_ProfitLoss\t당기순이익\t100\n"
        "[000001]\t테스트\t포괄손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_BasicEarningsLossPerShare\t기본주당이익\t10\n"
    )
    history_file = tmp_path / "history.tsv"
    history_file.write_text(content, encoding="utf-8")

    latest = build_operating_day_latest("000001", tmp_path, history_file=history_file, metric="dso")

    assert latest["metric_name"] == "DSO"
    assert latest["latest_metric_value"] == 36.75


def test_build_operating_day_change(tmp_path) -> None:
    content = (
        "종목코드\t회사명\t재무제표종류\t보고서종류\t결산기준일\t항목코드\t항목명\t당기\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2024-03-31\tifrs-full_Revenue\t매출액\t180\n"
        "[000001]\t테스트\t손익계산서연결\t반기보고서\t2024-06-30\tifrs-full_Revenue\t매출액\t360\n"
        "[000001]\t테스트\t손익계산서연결\t3분기보고서\t2024-09-30\tifrs-full_Revenue\t매출액\t540\n"
        "[000001]\t테스트\t손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_Revenue\t매출액\t730\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2024-03-31\tifrs_CostOfSales\t매출원가\t90\n"
        "[000001]\t테스트\t손익계산서연결\t반기보고서\t2024-06-30\tifrs_CostOfSales\t매출원가\t180\n"
        "[000001]\t테스트\t손익계산서연결\t3분기보고서\t2024-09-30\tifrs_CostOfSales\t매출원가\t270\n"
        "[000001]\t테스트\t손익계산서연결\t사업보고서\t2024-12-31\tifrs_CostOfSales\t매출원가\t365\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2025-03-31\tifrs-full_Revenue\t매출액\t190\n"
        "[000001]\t테스트\t손익계산서연결\t1분기보고서\t2025-03-31\tifrs_CostOfSales\t매출원가\t95\n"
        "[000001]\t테스트\t재무상태표연결\t1분기보고서\t2024-03-31\tifrs-full_Equity\t자본총계\t100\n"
        "[000001]\t테스트\t재무상태표연결\t1분기보고서\t2024-03-31\tTradeReceivable\t매출채권\t70\n"
        "[000001]\t테스트\t재무상태표연결\t반기보고서\t2024-06-30\tTradeReceivable\t매출채권\t72\n"
        "[000001]\t테스트\t재무상태표연결\t3분기보고서\t2024-09-30\tTradeReceivable\t매출채권\t74\n"
        "[000001]\t테스트\t재무상태표연결\t사업보고서\t2024-12-31\tTradeReceivable\t매출채권\t73\n"
        "[000001]\t테스트\t재무상태표연결\t1분기보고서\t2025-03-31\tTradeReceivable\t매출채권\t60\n"
        "[000001]\t테스트\t포괄손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_ProfitLoss\t당기순이익\t100\n"
        "[000001]\t테스트\t포괄손익계산서연결\t사업보고서\t2024-12-31\tifrs-full_BasicEarningsLossPerShare\t기본주당이익\t10\n"
    )
    history_file = tmp_path / "history.tsv"
    history_file.write_text(content, encoding="utf-8")

    change = build_operating_day_change("000001", tmp_path, history_file=history_file, metric="dso")

    assert change["metric_name"] == "DSO"
    assert change["latest_basis_date"] == "2025-03-31"
    assert change["previous_basis_date"] == "2024-12-31"
    assert change["delta_metric_value"] < 0


def test_compute_chart_y_bounds_does_not_force_zero_baseline() -> None:
    points = [
        type("Point", (), {
            "day": date(2024, 1, 1),
            "close": 80000.0,
            "low_band": 76000.0,
            "q1_band": 82000.0,
            "mid_band": 88000.0,
            "q3_band": 94000.0,
            "high_band": 100000.0,
        })(),
        type("Point", (), {
            "day": date(2025, 1, 1),
            "close": 100000.0,
            "low_band": 78000.0,
            "q1_band": 86000.0,
            "mid_band": 94000.0,
            "q3_band": 102000.0,
            "high_band": 110000.0,
        })(),
    ]
    y_min, y_max = _compute_chart_y_bounds(points)

    assert y_min > 0.0
    assert y_min < 80000.0
    assert y_max > 100000.0


def test_compute_chart_y_bounds_centers_on_right_mid_band_for_rising_series() -> None:
    points = [
        type("Point", (), {
            "day": date(2024, 1, 1),
            "close": 100.0,
            "low_band": 90.0,
            "q1_band": 100.0,
            "mid_band": 110.0,
            "q3_band": 120.0,
            "high_band": 130.0,
        })(),
        type("Point", (), {
            "day": date(2025, 1, 1),
            "close": 180.0,
            "low_band": 150.0,
            "q1_band": 165.0,
            "mid_band": 200.0,
            "q3_band": 215.0,
            "high_band": 230.0,
        })(),
    ]

    y_min, y_max = _compute_chart_y_bounds(points)

    assert y_min > 0.0
    assert y_min < 100.0
    assert y_max > 200.0


def test_compute_band_levels_uses_percentiles_to_avoid_extreme_outliers() -> None:
    levels = _compute_band_levels([4.0, 5.0, 6.0, 7.0, 8.0, 150.0])

    assert levels[0] >= 4.0
    assert levels[-1] < 150.0


def test_fetch_naver_daily_prices_reuses_fresh_cache(tmp_path) -> None:
    cache_dir = tmp_path / "prices"
    cache_dir.mkdir()
    cache_file = cache_dir / "005180.csv"
    cache_file.write_text(
        "date,close,open,high,low,volume\n2026-04-23,75100,75000,76000,74000,1000\n",
        encoding="utf-8",
    )

    rows = fetch_naver_daily_prices("005180", cache_dir, years=5, refresh=False, ttl_seconds=300)

    assert len(rows) == 1
    assert rows[0].close == 75100


def test_compute_overlay_axis_bounds_allows_negative_metric_range() -> None:
    lower, upper = _compute_overlay_axis_bounds([-35.0, -10.0, 5.0, 20.0])

    assert lower < 0.0
    assert upper > 20.0


def test_build_price_score_snapshot_blends_momentum_and_valuation(monkeypatch, tmp_path) -> None:
    prices = [
        type("Price", (), {"day": date(2025, 1, 1) + timedelta(days=idx), "close": 100 + idx, "open": 100 + idx, "high": 100 + idx, "low": 100 + idx, "volume": 1})()
        for idx in range(160)
    ]

    monkeypatch.setattr("valuation_band.fetch_naver_daily_prices", lambda *args, **kwargs: prices)
    monkeypatch.setattr(
        "valuation_band._build_valuation_score_snapshot",
        lambda *args, **kwargs: {
            "valuation_score": 20.0,
            "per_score": 10.0,
            "pbr_score": 20.0,
            "psr_score": 30.0,
            "valuation_metric_count": 2.0,
        },
    )

    snapshot = build_price_score_snapshot("005180", tmp_path)

    assert snapshot["return_1m"] > 0
    assert snapshot["momentum_score"] > 20.0
    assert snapshot["valuation_score"] == 20.0
    assert snapshot["per_score"] == 10.0
    assert snapshot["pbr_score"] == 20.0
    assert snapshot["psr_score"] == 30.0
    assert snapshot["valuation_metric_count"] == 2
    assert snapshot["price_score"] == pytest.approx(round(snapshot["momentum_score"] * 0.5 + 10.0, 2))
    assert snapshot["price_score_points"] == snapshot["price_score"]


def test_build_financial_score_snapshot_uses_only_dio_and_ccc(monkeypatch, tmp_path) -> None:
    requested_metrics = []

    monkeypatch.setattr(
        "valuation_band._build_quality_score_snapshot",
        lambda code, data_dir, history_file: {"quality_score": 80.0, "quality_metric_count": 5.0},
    )

    def fake_change(code: str, data_dir, history_file=None, metric: str = ""):
        requested_metrics.append(metric)
        return {"delta_metric_value": 4.0 if metric == "dio" else -2.0}

    monkeypatch.setattr("valuation_band.build_operating_day_change", fake_change)

    snapshot = build_financial_score_snapshot("005180", tmp_path, tmp_path)

    dio_score = _score_centered_improvement(-4.0, scale=10.0)
    ccc_score = _score_centered_improvement(2.0, scale=10.0)
    expected_operating = (dio_score + ccc_score) / 2
    expected_financial = expected_operating * 0.30 + 80.0 * 0.70

    assert requested_metrics == ["dio", "ccc"]
    assert snapshot["operating_metric_count"] == 2
    assert snapshot["operating_score"] == pytest.approx(round(expected_operating, 2))
    assert snapshot["financial_score"] == pytest.approx(round(expected_financial, 2))
    assert snapshot["financial_score_points"] == snapshot["financial_score"]


def test_build_company_score_snapshot_reweights_points(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "valuation_band.build_financial_score_snapshot",
        lambda *args, **kwargs: {
            "financial_score": 80.0,
            "financial_score_points": 80.0,
            "operating_score": 60.0,
            "operating_metric_count": 2,
            "quality_score": 88.0,
            "quality_metric_count": 5,
        },
    )
    monkeypatch.setattr(
        "valuation_band.build_price_score_snapshot",
        lambda *args, **kwargs: {
            "price_score": 60.0,
            "price_score_points": 60.0,
            "return_1m": 1.0,
            "return_3m": 2.0,
            "return_6m": 3.0,
            "high_52w_ratio": 0.9,
            "momentum_score": 70.0,
            "valuation_score": 50.0,
            "per_score": 40.0,
            "pbr_score": 50.0,
            "psr_score": 60.0,
            "valuation_metric_count": 2,
        },
    )

    snapshot = build_company_score_snapshot("005180", tmp_path, tmp_path)

    assert snapshot["financial_score"] == 80.0
    assert snapshot["financial_score_points"] == 40.0
    assert snapshot["price_score"] == 60.0
    assert snapshot["price_score_points"] == 30.0
    assert snapshot["composite_score"] == 70.0
    assert snapshot["valuation_score"] == 50.0
    assert snapshot["label"] == "동행 강화"


def test_score_label_uses_rebalanced_thresholds() -> None:
    assert _score_label(SCORE_LABEL_HIGH, SCORE_LABEL_HIGH) == "설명되는 상승"
    assert _score_label(SCORE_LABEL_HIGH, SCORE_LABEL_LOW - 0.1) == "저평가 대기"
    assert _score_label(SCORE_LABEL_LOW - 0.1, SCORE_LABEL_HIGH) == "기대 선반영"
    assert _score_label(55.0, 55.0) == "동행 강화"
    assert _score_label(54.9, 54.9) == "관찰 필요"


def test_build_valuation_score_snapshot_defaults_missing_metrics_to_50(monkeypatch, tmp_path) -> None:
    prices = [
        type("Price", (), {"day": date(2025, 1, 1) + timedelta(days=idx), "close": 100 + idx, "open": 100 + idx, "high": 100 + idx, "low": 100 + idx, "volume": 1})()
        for idx in range(5)
    ]

    monkeypatch.setattr("valuation_band._load_matched_rows", lambda *args, **kwargs: [object()])
    monkeypatch.setattr("valuation_band._select_income_report_type", lambda rows: "손익계산서")
    monkeypatch.setattr("valuation_band._select_balance_report_type", lambda rows: "재무상태표")
    monkeypatch.setattr("valuation_band._estimate_share_counts", lambda rows, report_type: {date(2024, 12, 31): 10.0})
    monkeypatch.setattr("valuation_band._quarterize_flow_item", lambda rows, report_type, item_key: {})
    monkeypatch.setattr("valuation_band._build_quarterly_eps", lambda quarterly_profit, annual_shares: {})
    monkeypatch.setattr("valuation_band._build_ttm_eps", lambda metric: {})
    monkeypatch.setattr("valuation_band._build_quarterly_metric_per_share", lambda metric, annual_shares: {})
    monkeypatch.setattr("valuation_band._build_book_value_per_share", lambda rows, report_type, annual_shares: {})

    snapshot = __import__("valuation_band")._build_valuation_score_snapshot("005180", tmp_path, prices)

    assert snapshot["per_score"] == 50.0
    assert snapshot["pbr_score"] == 50.0
    assert snapshot["psr_score"] == 50.0
    assert snapshot["valuation_score"] == 50.0
    assert snapshot["valuation_metric_count"] == 0.0


def test_render_band_html_includes_latest_values() -> None:
    points = [
        type("Point", (), {
            "day": date(2025, 1, 1),
            "close": 100.0,
            "metric_basis": 10.0,
            "multiple": 10.0,
            "low_band": 80.0,
            "q1_band": 90.0,
            "mid_band": 100.0,
            "q3_band": 110.0,
            "high_band": 120.0,
        })(),
        type("Point", (), {
            "day": date(2025, 12, 31),
            "close": 120.0,
            "metric_basis": 12.0,
            "multiple": 10.0,
            "low_band": 96.0,
            "q1_band": 108.0,
            "mid_band": 120.0,
            "q3_band": 132.0,
            "high_band": 144.0,
        })(),
    ]
    summary = {
        "high_multiple": 12.0,
        "q3_multiple": 11.0,
        "mid_multiple": 10.0,
        "q1_multiple": 9.0,
        "low_multiple": 8.0,
        "latest_close": 120.0,
        "basis_name": "TTM EPS",
        "latest_metric_basis": 12.0,
        "latest_multiple": 10.0,
        "metric_name": "PER",
        "report_type": "손익계산서",
    }
    html = render_band_html("test", points, summary)

    assert "최근 종가 120원" in html
    assert "12.0x" in html
    assert "<svg" in html


def test_render_metric_overlay_html_includes_latest_values() -> None:
    points = [
        type("Point", (), {"day": date(2025, 1, 1), "close": 100.0, "metric_value": 45.0})(),
        type("Point", (), {"day": date(2025, 12, 31), "close": 120.0, "metric_value": 52.0})(),
    ]
    summary = {
        "latest_close": 120.0,
        "metric_name": "DSO",
        "latest_metric_value": 52.0,
        "report_type": "재무상태표연결",
    }
    html = render_metric_overlay_html("test", points, summary)

    assert "최근 종가 120원" in html
    assert "최근 DSO 52.00일" in html
    assert "<svg" in html
