from pathlib import Path

import company_web


def test_mark_company_access_uses_separate_recent_log(tmp_path: Path, monkeypatch):
    history_file = tmp_path / "by_code" / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")
    original_mtime_ns = history_file.stat().st_mtime_ns

    monkeypatch.setattr(company_web, "RECENT_ACCESS_PATH", tmp_path / "metadata" / "recent_company_access.json")

    company_web.mark_company_access("123456", history_file)

    assert history_file.stat().st_mtime_ns == original_mtime_ns
    access_map = company_web.load_recent_access_map()
    assert "123456" in access_map


def test_financial_score_snapshot_uses_disk_cache(tmp_path: Path, monkeypatch):
    history_file = tmp_path / "by_code" / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")
    monkeypatch.setattr(company_web, "FINANCIAL_SCORE_CACHE_DIR", tmp_path / "metadata" / "financial_scores")
    company_web.FINANCIAL_SCORE_CACHE.clear()

    calls = []

    def fake_build_financial_score_snapshot(company_code: str, data_dir, price_cache_dir, history_file=None):
        calls.append(company_code)
        return {"financial_score": 77.0}

    monkeypatch.setattr(company_web, "build_financial_score_snapshot", fake_build_financial_score_snapshot)

    first = company_web.financial_score_snapshot("123456", history_file)
    company_web.FINANCIAL_SCORE_CACHE.clear()
    second = company_web.financial_score_snapshot("123456", history_file)

    assert first == {"financial_score": 77.0}
    assert second == {"financial_score": 77.0}
    assert calls == ["123456"]


def test_financial_score_snapshot_force_refresh_bypasses_memory_cache(tmp_path: Path, monkeypatch):
    history_file = tmp_path / "by_code" / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")
    monkeypatch.setattr(company_web, "FINANCIAL_SCORE_CACHE_DIR", tmp_path / "metadata" / "financial_scores")
    company_web.FINANCIAL_SCORE_CACHE.clear()

    calls = []

    def fake_build_financial_score_snapshot(company_code: str, data_dir, price_cache_dir, history_file=None):
        calls.append(company_code)
        return {"financial_score": 70.0 + len(calls)}

    monkeypatch.setattr(company_web, "build_financial_score_snapshot", fake_build_financial_score_snapshot)

    first = company_web.financial_score_snapshot("123456", history_file)
    second = company_web.financial_score_snapshot("123456", history_file, force_refresh=True)

    assert first == {"financial_score": 71.0}
    assert second == {"financial_score": 72.0}
    assert calls == ["123456", "123456"]


def test_build_financial_score_cache_force_refresh_rebuilds_cached_entry(tmp_path: Path, monkeypatch):
    by_code_dir = tmp_path / "by_code"
    history_file = by_code_dir / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")
    monkeypatch.setattr(company_web, "BY_CODE_DIR", by_code_dir)
    monkeypatch.setattr(company_web, "FINANCIAL_SCORE_CACHE_DIR", tmp_path / "metadata" / "financial_scores")
    company_web.FINANCIAL_SCORE_CACHE.clear()

    force_flags = []

    def fake_financial_score_snapshot(code: str, history_file_arg: Path, force_refresh: bool = False):
        force_flags.append(force_refresh)
        return {"financial_score": 90.0}

    monkeypatch.setattr(company_web, "financial_score_snapshot", fake_financial_score_snapshot)

    stats = company_web.build_financial_score_cache(force=True)

    assert stats == {"computed": 1, "skipped": 0}
    assert force_flags == [True]


def test_refresh_score_caches_rebuilds_deciles_and_composite_rankings(monkeypatch):
    calls = []

    monkeypatch.setattr(company_web, "financial_score_deciles", lambda force_refresh=False: calls.append(("deciles", force_refresh)) or [])
    monkeypatch.setattr(company_web, "composite_score_ranking", lambda limit=None, force_refresh=False, decile=1: calls.append(("composite", force_refresh, decile)) or [])
    company_web.COMPANY_SCORE_CACHE["stale"] = {"composite_score": 1.0}

    company_web.refresh_score_caches()

    assert calls[0] == ("deciles", True)
    assert calls[1:] == [("composite", True, decile) for decile in range(1, 11)]
    assert company_web.COMPANY_SCORE_CACHE == {}


def test_render_financial_score_cache_build_refreshes_rankings(monkeypatch):
    handler = company_web.Handler.__new__(company_web.Handler)
    monkeypatch.setattr(company_web, "build_financial_score_cache", lambda force=False: {"computed": 2, "skipped": 1})
    refresh_calls = []
    monkeypatch.setattr(company_web, "refresh_score_caches", lambda force_financial=False: refresh_calls.append(force_financial))

    html_text = handler.render_financial_score_cache_build("force")

    assert "재무 점수 캐시 재계산 완료" in html_text
    assert refresh_calls == [False]


def test_render_cache_build_rebuilds_score_caches(monkeypatch):
    handler = company_web.Handler.__new__(company_web.Handler)
    monkeypatch.setattr(company_web, "warm_history_cache", lambda force=False: {"rebuilt": 3, "skipped": 1})
    monkeypatch.setattr(company_web, "build_missing_history_cache", lambda: {"rebuilt": 0, "skipped": 4})
    monkeypatch.setattr(
        company_web,
        "precompute_operating_day_rankings",
        lambda force_refresh=False, limit=100: {
            "dso": {"row_count": 1, "last_computed_at": "x"},
            "dio": {"row_count": 1, "last_computed_at": "x"},
            "dpo": {"row_count": 1, "last_computed_at": "x"},
            "ccc": {"row_count": 1, "last_computed_at": "x"},
        },
    )
    build_calls = []
    refresh_calls = []
    monkeypatch.setattr(company_web, "build_financial_score_cache", lambda force=False: build_calls.append(force) or {"computed": 5, "skipped": 0})
    monkeypatch.setattr(company_web, "refresh_score_caches", lambda force_financial=False: refresh_calls.append(force_financial))

    html_text = handler.render_cache_build("force")

    assert "전체 히스토리 캐시 재생성 완료" in html_text
    assert build_calls == [True]
    assert refresh_calls == [False]


def test_composite_score_ranking_sorts_by_composite_score(tmp_path: Path, monkeypatch):
    by_code_dir = tmp_path / "by_code"
    for code in ("111111", "222222"):
        history_file = by_code_dir / code / "history_rows.tsv"
        history_file.parent.mkdir(parents=True, exist_ok=True)
        history_file.write_text("header\nrow\n", encoding="utf-8")

    monkeypatch.setattr(company_web, "BY_CODE_DIR", by_code_dir)
    monkeypatch.setattr(company_web, "current_latest_mapping_basis_date", lambda: "2025-12-31")
    monkeypatch.setattr(company_web, "rankable_cached_codes", lambda latest_only=False: ["111111", "222222"])
    monkeypatch.setattr(
        company_web,
        "MAPPING_BY_CODE",
        {
            "111111": {"latest_company_name": "회사A", "latest_basis_date": "2025-12-31"},
            "222222": {"latest_company_name": "회사B", "latest_basis_date": "2025-12-31"},
        },
    )
    monkeypatch.setattr(company_web, "score_ranking_cache_path", lambda basis_date: tmp_path / "rankings" / "composite.csv")
    monkeypatch.setattr(company_web, "score_ranking_meta_path", lambda basis_date: tmp_path / "rankings" / "composite.meta.json")
    monkeypatch.setattr(company_web, "price_cache_signature", lambda code: (0, 0))
    monkeypatch.setattr(company_web, "path_and_meta_match", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        company_web,
        "financial_score_deciles",
        lambda force_refresh=False: [
            {"stock_code": "111111", "decile": 1, "financial_score": 70.0},
            {"stock_code": "222222", "decile": 1, "financial_score": 80.0},
        ],
    )

    def fake_score_snapshot(code: str, history_file: Path, refresh_prices: bool = False):
        if code == "111111":
            return {"financial_score": 70.0, "price_score": 60.0, "composite_score": 65.0, "label": "A", "return_1m": 1.0, "return_3m": 2.0, "return_6m": 3.0}
        return {"financial_score": 60.0, "price_score": 90.0, "composite_score": 75.0, "label": "B", "return_1m": 4.0, "return_3m": 5.0, "return_6m": 6.0}

    monkeypatch.setattr(company_web, "company_score_snapshot", fake_score_snapshot)

    rows = company_web.composite_score_ranking(limit=10, force_refresh=False, decile=1)

    assert [row["stock_code"] for row in rows] == ["222222", "111111"]


def test_composite_score_ranking_force_refresh_propagates_to_deciles(tmp_path: Path, monkeypatch):
    by_code_dir = tmp_path / "by_code"
    history_file = by_code_dir / "111111" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")
    monkeypatch.setattr(company_web, "BY_CODE_DIR", by_code_dir)
    monkeypatch.setattr(company_web, "current_latest_mapping_basis_date", lambda: "2025-12-31")
    monkeypatch.setattr(company_web, "path_and_meta_match", lambda *args, **kwargs: False)
    monkeypatch.setattr(company_web, "MAPPING_BY_CODE", {"111111": {"latest_company_name": "회사A", "latest_basis_date": "2025-12-31"}})
    decile_flags = []
    monkeypatch.setattr(company_web, "financial_score_deciles", lambda force_refresh=False: decile_flags.append(force_refresh) or [{"stock_code": "111111", "decile": 1, "financial_score": 70.0}])
    monkeypatch.setattr(company_web, "company_score_snapshot", lambda *args, **kwargs: {"financial_score": 70.0, "price_score": 60.0, "composite_score": 65.0, "label": "A", "return_1m": 1.0, "return_3m": 2.0, "return_6m": 3.0})

    company_web.composite_score_ranking(force_refresh=True, decile=1)

    assert decile_flags == [True]


def test_ranking_cache_freshness_uses_signature_sidecar(tmp_path: Path, monkeypatch):
    by_code_dir = tmp_path / "by_code"
    cache_path = tmp_path / "rankings" / "dso_2025-12-31.csv"
    meta_path = tmp_path / "rankings" / "dso_2025-12-31.meta.json"

    history_file = by_code_dir / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")

    monkeypatch.setattr(company_web, "BY_CODE_DIR", by_code_dir)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("stock_code\n123456\n", encoding="utf-8")
    signature = company_web.ranking_cache_signature(["123456"], "2025-12-31")
    company_web.write_ranking_cache_meta(meta_path, signature)

    assert company_web.ranking_cache_is_fresh(cache_path, meta_path, ["123456"], "2025-12-31") is True

    history_file.write_text("header\nrow\nrow2\n", encoding="utf-8")

    assert company_web.ranking_cache_is_fresh(cache_path, meta_path, ["123456"], "2025-12-31") is False


def test_ranking_last_computed_at_reads_cache_mtime(tmp_path: Path, monkeypatch):
    ranking_dir = tmp_path / "rankings"
    cache_path = ranking_dir / "dso_2025-12-31.csv"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("stock_code\n123456\n", encoding="utf-8")

    monkeypatch.setattr(company_web, "RANKING_CACHE_DIR", ranking_dir)

    value = company_web.ranking_last_computed_at("dso", "2025-12-31")

    assert value
    assert len(value) == 19


def test_precompute_operating_day_rankings_collects_all_metrics(monkeypatch):
    calls = []

    def fake_operating_day_ranking(metric: str, limit: int = 100, force_refresh: bool = False):
        calls.append((metric, limit, force_refresh))
        return [{"stock_code": "123456"}]

    monkeypatch.setattr(company_web, "operating_day_ranking", fake_operating_day_ranking)
    monkeypatch.setattr(company_web, "current_latest_mapping_basis_date", lambda: "2025-12-31")
    monkeypatch.setattr(company_web, "ranking_last_computed_at", lambda metric, basis_date: f"{metric}:{basis_date}")

    stats = company_web.precompute_operating_day_rankings(force_refresh=True, limit=50)

    assert calls == [
        ("dso", 50, True),
        ("dio", 50, True),
        ("dpo", 50, True),
        ("ccc", 50, True),
    ]
    assert stats["dso"]["row_count"] == 1
    assert stats["ccc"]["last_computed_at"] == "ccc:2025-12-31"


def test_first_available_metric_falls_back_from_per(tmp_path: Path, monkeypatch):
    history_file = tmp_path / "by_code" / "123456" / "history_rows.tsv"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("header\nrow\n", encoding="utf-8")

    def fake_build_metric_payload(code: str, metric: str, history_file_arg: Path):
        if metric == "per":
            raise ValueError("per unavailable")
        return "band", [], {"report_type": "연결"}

    monkeypatch.setattr(company_web, "build_metric_payload", fake_build_metric_payload)
    monkeypatch.setattr(company_web, "ALL_METRICS", ["per", "pbr", "psr"])
    company_web.METRIC_AVAILABILITY_CACHE.clear()

    assert company_web.first_available_metric("123456", history_file) == "pbr"


def test_render_metric_header_disables_unavailable_metric():
    handler = company_web.Handler.__new__(company_web.Handler)
    html_text = handler.render_metric_header(
        "005180",
        "pbr",
        {"report_type": "연결", "basis_name": "TTM"},
        availability={"per": False, "pbr": True, "psr": True},
    )

    assert "cursor:not-allowed" in html_text
    assert ">PER</span>" in html_text
