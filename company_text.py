from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path


ITEM_SPECS = [
    ("revenue", "매출액", ("ifrs-full_Revenue", "ifrs_Revenue")),
    ("profit_loss", "당기순이익", ("ifrs-full_ProfitLoss", "ifrs_ProfitLoss")),
    ("basic_eps", "기본주당이익", ("ifrs-full_BasicEarningsLossPerShare", "ifrs_BasicEarningsLossPerShare")),
    ("operating_income_loss", "영업이익", ("dart_OperatingIncomeLoss",)),
    ("profit_before_tax", "법인세비용차감전순이익", ("ifrs-full_ProfitLossBeforeTax", "ifrs_ProfitLossBeforeTax")),
    (
        "income_tax_expense",
        "법인세비용",
        (
            "ifrs-full_IncomeTaxExpenseContinuingOperations",
            "ifrs_IncomeTaxExpenseContinuingOperations",
        ),
    ),
    ("finance_costs", "금융원가", ("ifrs-full_FinanceCosts", "ifrs_FinanceCosts")),
    ("short_term_borrowings", "단기차입금", ("_ShorttermBorrowings",)),
    ("long_term_borrowings_gross", "장기차입금", ("dart_LongTermBorrowingsGross",)),
    ("liabilities", "부채총계", ("ifrs-full_Liabilities", "ifrs_Liabilities")),
    ("equity", "자본총계", ("ifrs-full_Equity", "ifrs_Equity")),
    ("current_assets", "유동자산", ("ifrs-full_CurrentAssets", "ifrs_CurrentAssets")),
    ("current_liabilities", "유동부채", ("ifrs-full_CurrentLiabilities", "ifrs_CurrentLiabilities")),
    (
        "property_plant_and_equipment",
        "유형자산",
        ("ifrs-full_PropertyPlantAndEquipment", "ifrs_PropertyPlantAndEquipment"),
    ),
    (
        "share_of_profit_loss",
        "지분법손익",
        ("ifrs-full_ShareOfProfitLossOfAssociatesAndJointVenturesAccountedForUsingEquityMethod",),
    ),
    ("assets", "자산총계", ("ifrs_Assets", "ifrs-full_Assets")),
    ("cash_and_cash_equivalents", "현금및현금성자산", ("ifrs_CashAndCashEquivalents", "ifrs-full_CashAndCashEquivalents")),
    ("trade_receivable", "매출채권", ("TradeReceivable", "_TradeAndOtherCurrentReceivables")),
    ("cost_of_sales", "매출원가", ("ifrs_CostOfSales", "ifrs-full_CostOfSales")),
    ("inventories", "재고자산", ("ifrs_Inventories", "ifrs-full_Inventories")),
    ("trade_payable", "매입채무", ("TradePayable", "_TradeAndOtherCurrentPayables")),
    ("gross_profit", "매출총이익", ("ifrs_GrossProfit", "ifrs-full_GrossProfit")),
    (
        "cashflow_operating",
        "영업활동현금흐름",
        ("ifrs_CashFlowsFromUsedInOperatingActivities", "ifrs-full_CashFlowsFromUsedInOperatingActivities"),
    ),
    (
        "dividends_received_operating",
        "영업활동내배당금수취",
        ("ifrs_DividendsReceivedClassifiedAsOperatingActivities",),
    ),
    (
        "cashflow_investing",
        "투자활동현금흐름",
        ("ifrs_CashFlowsFromUsedInInvestingActivities", "ifrs-full_CashFlowsFromUsedInInvestingActivities"),
    ),
    ("cash_end_period_cf", "기말현금및현금성자산", ("dart_CashAndCashEquivalentsAtEndOfPeriodCf",)),
    (
        "dividends_paid_financing",
        "재무활동내배당금지급",
        ("ifrs_DividendsPaidClassifiedAsFinancingActivities",),
    ),
    (
        "purchase_of_property_plant",
        "유형자산취득",
        (
            "_PurchaseOfOtherPropertyPlantAndEquipment",
            "ifrs_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
            "ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
        ),
    ),
    (
        "depreciation_expense",
        "감가상각비",
        (
            "_DepreciationExpense",
            "dart_AdjustmentsForDepreciationExpense",
            "dart_AdjustmentsForAmortisationExpense",
        ),
    ),
]


REPORT_ORDER = [
    "재무상태표",
    "재무상태표연결",
    "손익계산서",
    "손익계산서연결",
    "포괄손익계산서",
    "포괄손익계산서연결",
    "현금흐름표",
    "현금흐름표연결",
]

FLOW_REPORTS = {
    "손익계산서",
    "손익계산서연결",
    "포괄손익계산서",
    "포괄손익계산서연결",
    "현금흐름표",
    "현금흐름표연결",
}

ITEM_INDEX = {spec[0]: idx for idx, spec in enumerate(ITEM_SPECS)}
DATE_SUFFIX_RE = re.compile(r"_(\d{8})\.txt$")
STRICT_ALIAS_ITEMS = {
    "revenue",
    "profit_loss",
    "basic_eps",
    "operating_income_loss",
    "profit_before_tax",
    "income_tax_expense",
    "finance_costs",
    "liabilities",
    "equity",
    "current_assets",
    "current_liabilities",
    "property_plant_and_equipment",
    "assets",
    "cash_and_cash_equivalents",
    "cost_of_sales",
    "inventories",
    "gross_profit",
    "cashflow_operating",
    "cashflow_investing",
    "cash_end_period_cf",
}


@dataclass(frozen=True)
class MatchedRow:
    report_type: str
    item_key: str
    item_label: str
    basis_date: date
    period_label: str
    value: int
    source_file: str
    source_snapshot: str


def open_text(path: Path):
    for enc in ("cp949", "euc-kr", "utf-8"):
        try:
            return path.open("r", encoding=enc, errors="strict", newline="")
        except UnicodeDecodeError:
            continue
    return path.open("r", encoding="cp949", errors="ignore", newline="")


def normalize_code(code: str) -> str:
    value = (code or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if not re.fullmatch(r"\d{6}", value):
        raise ValueError("company code must be 6 digits")
    return value


def normalize_bracket_code(code: str) -> str:
    return f"[{normalize_code(code)}]"


def extract_snapshot_date(filename: str) -> str:
    m = DATE_SUFFIX_RE.search(filename)
    return m.group(1) if m else ""


def classify_report_type(raw: str) -> str | None:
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


def parse_basis_date(value: str) -> date | None:
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def period_label_from_date(value: date) -> str:
    quarter = ((value.month - 1) // 3) + 1
    return f"{value.year}Q{quarter}"


def parse_number(value: str) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.replace(",", "").replace(" ", "")
    if not re.fullmatch(r"-?\d+", text):
        return None
    number = int(text)
    return -number if negative else number


def match_item(item_code: str) -> tuple[str, str, int] | None:
    text = (item_code or "").strip()
    if not text or "Abstract" in text:
        return None

    for item_key, item_label, aliases in ITEM_SPECS:
        for alias_index, alias in enumerate(aliases):
            if item_key in STRICT_ALIAS_ITEMS:
                if text != alias:
                    continue
            else:
                if alias not in text:
                    continue
            if item_key == "profit_loss" and any(token in text for token in ("Before", "From", "AttributableTo")):
                return None
            if item_key == "equity" and "Liabilities" in text:
                return None
            return item_key, item_label, alias_index
    return None


def collect_company_metrics(data_dir: Path, company_code: str) -> list[MatchedRow]:
    bracket_code = normalize_bracket_code(company_code)
    best_rows: dict[tuple[str, str, date], tuple[MatchedRow, int]] = {}

    for fp in sorted(data_dir.glob("*.txt")):
        snapshot = extract_snapshot_date(fp.name)
        with open_text(fp) as rf:
            reader = csv.DictReader(rf, delimiter="\t")
            for row in reader:
                if row.get("종목코드", "").strip() != bracket_code:
                    continue

                report_type = classify_report_type(row.get("재무제표종류", ""))
                if report_type is None:
                    continue

                matched = match_item(row.get("항목코드", ""))
                if matched is None:
                    continue
                item_key, item_label, alias_index = matched

                basis_date = parse_basis_date(row.get("결산기준일", ""))
                if basis_date is None:
                    continue

                value = parse_number(row.get("당기", ""))
                if value is None:
                    continue

                rec = MatchedRow(
                    report_type=report_type,
                    item_key=item_key,
                    item_label=item_label,
                    basis_date=basis_date,
                    period_label=period_label_from_date(basis_date),
                    value=value,
                    source_file=fp.name,
                    source_snapshot=snapshot,
                )

                key = (report_type, item_key, basis_date)
                prev = best_rows.get(key)
                if prev is None:
                    best_rows[key] = (rec, alias_index)
                    continue

                prev_rec, prev_alias_index = prev
                if alias_index < prev_alias_index:
                    best_rows[key] = (rec, alias_index)
                elif alias_index == prev_alias_index and snapshot >= prev_rec.source_snapshot:
                    best_rows[key] = (rec, alias_index)

    rows = [rec for rec, _alias in best_rows.values()]
    rows.sort(key=lambda r: (r.basis_date, REPORT_ORDER.index(r.report_type), ITEM_INDEX[r.item_key]))
    return rows


def build_period_values(rows: list[MatchedRow]) -> tuple[list[str], list[dict[str, str]]]:
    periods = sorted({row.period_label for row in rows})
    grouped: dict[tuple[str, str, str], dict[str, int]] = {}

    for row in rows:
        key = (row.report_type, row.item_key, row.item_label)
        grouped.setdefault(key, {})[row.period_label] = row.value

    output_rows: list[dict[str, str]] = []
    for report_type in REPORT_ORDER:
        report_items = [key for key in grouped if key[0] == report_type]
        report_items.sort(key=lambda key: ITEM_INDEX[key[1]])
        for key in report_items:
            period_map = grouped[key]
            values: dict[str, str] = {
                "report_type": key[0],
                "item_key": key[1],
                "item_label": key[2],
            }

            if report_type in FLOW_REPORTS:
                values.update(_quarterize_flow_periods(periods, period_map))
            else:
                for period in periods:
                    values[period] = str(period_map.get(period, ""))

            output_rows.append(values)

    return periods, output_rows


def _quarterize_flow_periods(periods: list[str], period_map: dict[str, int]) -> dict[str, str]:
    values: dict[str, str] = {period: "" for period in periods}
    yearly_periods: dict[str, list[tuple[int, str]]] = {}

    for period in periods:
        year = period[:4]
        quarter = int(period[-1])
        yearly_periods.setdefault(year, []).append((quarter, period))

    for year in sorted(yearly_periods):
        previous_ytd: int | None = None
        for quarter, period in sorted(yearly_periods[year]):
            raw = period_map.get(period)
            if raw is None:
                continue
            if previous_ytd is None or quarter == 1:
                values[period] = str(raw)
            else:
                values[period] = str(raw - previous_ytd)
            previous_ytd = raw

    return values


def write_company_text_csv(company_code: str, data_dir: Path, output_dir: Path) -> Path:
    rows = collect_company_metrics(data_dir, company_code)
    if not rows:
        raise ValueError(f"no matched rows found for {normalize_code(company_code)}")

    periods, output_rows = build_period_values(rows)
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{normalize_code(company_code)}_company_text.csv"

    with out_path.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.DictWriter(
            wf,
            fieldnames=["report_type", "item_key", "item_label"] + periods,
        )
        writer.writeheader()
        writer.writerows(output_rows)

    return out_path
