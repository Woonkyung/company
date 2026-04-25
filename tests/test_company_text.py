from datetime import date
from pathlib import Path

from company_text import (
    MatchedRow,
    build_period_values,
    classify_report_type,
    collect_company_metrics,
    normalize_code,
    write_company_text_csv,
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="cp949")


def test_normalize_code_accepts_brackets() -> None:
    assert normalize_code("[005930]") == "005930"
    assert normalize_code("005930") == "005930"


def test_classify_report_type_handles_variants() -> None:
    assert classify_report_type("재무상태표, 유동/비유동법-별도재무제표") == "재무상태표"
    assert classify_report_type("손익계산서 - 연결재무제표") == "손익계산서연결"
    assert classify_report_type("포괄손익계산서(세후기타포괄손익) - 연결재무제표") == "포괄손익계산서연결"


def test_collect_company_metrics_prefers_latest_snapshot(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    header = "\t".join(
        [
            "재무제표종류",
            "종목코드",
            "회사명",
            "시장구분",
            "업종",
            "업종명",
            "결산월",
            "결산기준일",
            "보고서종류",
            "통화",
            "항목코드",
            "항목명",
            "당기",
            "전기",
            "전전기",
        ]
    )
    old_row = "\t".join(
        [
            "재무상태표, 유동/비유동법-별도재무제표",
            "[123456]",
            "테스트",
            "코스닥",
            "1",
            "업종",
            "12",
            "2024-12-31",
            "사업보고서",
            "KRW",
            "ifrs_CurrentAssets",
            "유동자산",
            "100",
            "",
            "",
        ]
    )
    new_row = old_row.replace("\t100\t", "\t300\t")
    _write(data_dir / "2024_sample_20250101.txt", header + "\n" + old_row + "\n")
    _write(data_dir / "2024_sample_20250115.txt", header + "\n" + new_row + "\n")

    rows = collect_company_metrics(data_dir, "123456")

    assert len(rows) == 1
    assert rows[0].value == 300
    assert rows[0].source_snapshot == "20250115"


def test_build_period_values_quarterizes_flow_rows() -> None:
    rows = [
        MatchedRow(
            report_type="손익계산서",
            item_key="profit_loss",
            item_label="당기순이익",
            basis_date=date(2025, 3, 31),
            period_label="2025Q1",
            value=100,
            source_file="a.txt",
            source_snapshot="20250101",
        ),
        MatchedRow(
            report_type="손익계산서",
            item_key="profit_loss",
            item_label="당기순이익",
            basis_date=date(2025, 6, 30),
            period_label="2025Q2",
            value=250,
            source_file="b.txt",
            source_snapshot="20250701",
        ),
    ]
    periods, output_rows = build_period_values(rows)

    assert periods == ["2025Q1", "2025Q2"]
    assert output_rows == [
        {
            "report_type": "손익계산서",
            "item_key": "profit_loss",
            "item_label": "당기순이익",
            "2025Q1": "100",
            "2025Q2": "150",
        }
    ]


def test_write_company_text_csv_creates_output(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "out"
    header = "\t".join(
        [
            "재무제표종류",
            "종목코드",
            "회사명",
            "시장구분",
            "업종",
            "업종명",
            "결산월",
            "결산기준일",
            "보고서종류",
            "통화",
            "항목코드",
            "항목명",
            "당기",
            "전기",
            "전전기",
        ]
    )
    rows = [
        [
            "재무상태표, 유동/비유동법-별도재무제표",
            "[654321]",
            "테스트",
            "코스닥",
            "1",
            "업종",
            "03",
            "2025-03-31",
            "1분기보고서",
            "KRW",
            "ifrs_CurrentAssets",
            "유동자산",
            "100",
            "",
            "",
        ],
        [
            "손익계산서, 기능별 분류-별도재무제표",
            "[654321]",
            "테스트",
            "코스닥",
            "1",
            "업종",
            "06",
            "2025-06-30",
            "반기보고서",
            "KRW",
            "ifrs_ProfitLoss",
            "당기순이익",
            "300",
            "",
            "",
        ],
        [
            "손익계산서, 기능별 분류-별도재무제표",
            "[654321]",
            "테스트",
            "코스닥",
            "1",
            "업종",
            "03",
            "2025-03-31",
            "1분기보고서",
            "KRW",
            "ifrs_ProfitLoss",
            "당기순이익",
            "100",
            "",
            "",
        ],
    ]
    body = "\n".join("\t".join(row) for row in rows)
    _write(data_dir / "sample_20260101.txt", header + "\n" + body + "\n")

    out_path = write_company_text_csv("654321", data_dir, output_dir)
    text = out_path.read_text(encoding="utf-8")

    assert out_path.exists()
    assert "report_type,item_key,item_label,2025Q1,2025Q2" in text
    assert "재무상태표,current_assets,유동자산,100," in text
    assert "손익계산서,profit_loss,당기순이익,100,200" in text
