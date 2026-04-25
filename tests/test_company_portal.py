from pathlib import Path

from company_portal import (
    build_latest_mapping_from_files,
    collect_rows_by_codes,
    search_companies,
    collect_rows_by_code,
    history_file_needs_rebuild,
    rebuild_history_cache_batch,
    write_history_rows_tsv,
)


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="cp949")


def test_latest_name_mapping_uses_most_recent_date(tmp_path: Path):
    data_dir = tmp_path / "data"

    header = "\t".join([
        "재무제표종류", "종목코드", "회사명", "시장구분", "업종", "업종명",
        "결산월", "결산기준일", "보고서종류", "통화", "항목코드", "항목명",
    ])

    old_row = "\t".join([
        "재무상태표", "[123456]", "옛회사명", "코스닥", "123", "테스트업",
        "12", "2019-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산",
    ])
    new_row = "\t".join([
        "재무상태표", "[123456]", "새회사명", "코스닥", "123", "테스트업",
        "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산",
    ])

    _write(data_dir / "2019_sample.txt", header + "\n" + old_row + "\n")
    _write(data_dir / "2025_sample.txt", header + "\n" + new_row + "\n")

    mapping = build_latest_mapping_from_files(sorted(data_dir.glob("*.txt")))

    assert mapping["123456"]["latest_company_name"] == "새회사명"
    assert mapping["123456"]["latest_basis_date"] == "2025-12-31"


def test_search_companies_returns_all_matches(tmp_path: Path):
    data_dir = tmp_path / "data"

    header = "\t".join([
        "재무제표종류", "종목코드", "회사명", "시장구분", "업종", "업종명",
        "결산월", "결산기준일", "보고서종류", "통화", "항목코드", "항목명",
    ])

    rows = [
        ["재무상태표", "[111111]", "가나다홀딩스", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "a", "b"],
        ["재무상태표", "[222222]", "가나다테크", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "a", "b"],
        ["재무상태표", "[333333]", "다라마바사", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "a", "b"],
    ]

    body = "\n".join("\t".join(r) for r in rows)
    _write(data_dir / "2025_all.txt", header + "\n" + body + "\n")

    mapping = build_latest_mapping_from_files([data_dir / "2025_all.txt"])
    result = search_companies(mapping, "가나다")

    assert [r["stock_code"] for r in result] == ["111111", "222222"]


def test_collect_rows_by_code_finds_history_even_when_name_changed(tmp_path: Path):
    data_dir = tmp_path / "data"

    header = "\t".join([
        "재무제표종류", "종목코드", "회사명", "시장구분", "업종", "업종명",
        "결산월", "결산기준일", "보고서종류", "통화", "항목코드", "항목명", "당기",
    ])

    row_old = "\t".join([
        "재무상태표", "[654321]", "옛이름", "코스닥", "1", "업종", "12", "2018-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "100",
    ])
    row_new = "\t".join([
        "재무상태표", "[654321]", "새이름", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "300",
    ])

    _write(data_dir / "2018_a.txt", header + "\n" + row_old + "\n")
    _write(data_dir / "2025_b.txt", header + "\n" + row_new + "\n")

    rows = collect_rows_by_code(data_dir, "654321")

    assert len(rows) == 2
    assert rows[0]["회사명"] in {"옛이름", "새이름"}
    assert {r["결산기준일"] for r in rows} == {"2018-12-31", "2025-12-31"}


def test_collect_rows_by_codes_batches_multiple_targets(tmp_path: Path):
    data_dir = tmp_path / "data"

    header = "\t".join([
        "재무제표종류", "종목코드", "회사명", "시장구분", "업종", "업종명",
        "결산월", "결산기준일", "보고서종류", "통화", "항목코드", "항목명", "당기",
    ])
    rows = [
        ["재무상태표", "[111111]", "회사A", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "100"],
        ["재무상태표", "[222222]", "회사B", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "200"],
        ["재무상태표", "[333333]", "회사C", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "300"],
    ]
    _write(data_dir / "2025_all.txt", header + "\n" + "\n".join("\t".join(row) for row in rows) + "\n")

    batched = collect_rows_by_codes(data_dir, ["111111", "333333"])

    assert sorted(batched.keys()) == ["111111", "333333"]
    assert len(batched["111111"]) == 1
    assert len(batched["333333"]) == 1
    assert batched["111111"][0]["회사명"] == "회사A"
    assert batched["333333"][0]["회사명"] == "회사C"


def test_rebuild_history_cache_batch_writes_multiple_targets(tmp_path: Path):
    data_dir = tmp_path / "data"
    by_code_dir = tmp_path / "by_code"

    header = "\t".join([
        "재무제표종류", "종목코드", "회사명", "시장구분", "업종", "업종명",
        "결산월", "결산기준일", "보고서종류", "통화", "항목코드", "항목명", "당기",
    ])
    rows = [
        ["재무상태표", "[111111]", "회사A", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "100"],
        ["재무상태표", "[222222]", "회사B", "코스닥", "1", "업종", "12", "2025-12-31", "사업보고서", "KRW", "ifrs_CurrentAssets", "유동자산", "200"],
    ]
    _write(data_dir / "2025_all.txt", header + "\n" + "\n".join("\t".join(row) for row in rows) + "\n")

    stats = rebuild_history_cache_batch(data_dir, by_code_dir, ["111111", "222222"])

    assert stats == {"rebuilt": 2, "rows_written": 2}
    assert (by_code_dir / "111111" / "history_rows.tsv").exists()
    assert (by_code_dir / "222222" / "history_rows.tsv").exists()
    assert "회사A" in (by_code_dir / "111111" / "history_rows.tsv").read_text(encoding="utf-8")
    assert "회사B" in (by_code_dir / "222222" / "history_rows.tsv").read_text(encoding="utf-8")


def test_write_history_rows_tsv_normalizes_headers(tmp_path: Path):
    out_file = tmp_path / "by_code" / "123456" / "history_rows.tsv"
    rows = [
        {
            "source_file": "a.txt",
            "종목코드": "[123456]",
            "회사명": "테스트",
            "결산기준일": "2025-12-31",
            "재무제표종류": "손익계산서",
            "항목코드": "ifrs_ProfitLoss",
            "항목명": "당기순이익",
            "당기": "100",
            "": "drop-me",
            "임의컬럼": "x",
        }
    ]

    write_history_rows_tsv(out_file, rows)
    text = out_file.read_text(encoding="utf-8")

    assert text.splitlines()[0].startswith("source_file\t재무제표종류\t종목코드\t회사명")
    assert "\t\t" not in text.splitlines()[0]
    assert "drop-me" not in text


def test_history_file_needs_rebuild_for_malformed_header(tmp_path: Path):
    path = tmp_path / "history_rows.tsv"
    path.write_text("source_file\t\t결산기준일\nbad\tdata\n", encoding="utf-8")

    assert history_file_needs_rebuild(path) is True


def test_history_file_needs_rebuild_for_row_longer_than_header(tmp_path: Path):
    path = tmp_path / "history_rows.tsv"
    path.write_text(
        "source_file\t종목코드\t회사명\t결산기준일\t재무제표종류\t항목코드\t항목명\n"
        "a.txt\t[123456]\t테스트\t2025-12-31\t손익계산서\tifrs_ProfitLoss\t당기순이익\t100\n",
        encoding="utf-8",
    )

    assert history_file_needs_rebuild(path) is True
