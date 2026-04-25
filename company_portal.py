from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable

CODE_RE = re.compile(r"\[(\d{6})\]")
HISTORY_REQUIRED_COLUMNS = {"source_file", "종목코드", "회사명", "결산기준일", "재무제표종류", "항목코드", "항목명"}
HISTORY_HEADER_PRIORITY = [
    "source_file",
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


def _open_text(path: Path):
    for enc in ("cp949", "euc-kr", "utf-8"):
        try:
            return path.open("r", encoding=enc, errors="strict", newline="")
        except UnicodeDecodeError:
            continue
    return path.open("r", encoding="cp949", errors="ignore", newline="")


def build_latest_mapping_from_files(files: Iterable[Path]) -> dict[str, dict[str, str]]:
    """종목코드별 최신 회사명 매핑 생성.

    반환 형식:
      {
        "049720": {
          "stock_code": "049720",
          "latest_company_name": "고려신용정보",
          "latest_basis_date": "2025-12-31"
        },
        ...
      }
    """
    latest: dict[str, dict] = {}

    for fp in files:
        with _open_text(fp) as rf:
            reader = csv.reader(rf, delimiter="\t")
            try:
                header = next(reader)
            except StopIteration:
                continue

            if not {"종목코드", "회사명", "결산기준일"}.issubset(set(header)):
                continue

            i_code = header.index("종목코드")
            i_name = header.index("회사명")
            i_date = header.index("결산기준일")

            for row in reader:
                if len(row) <= max(i_code, i_name, i_date):
                    continue
                m = CODE_RE.search(row[i_code])
                if not m:
                    continue

                code = m.group(1)
                name = row[i_name].strip()
                date_s = row[i_date].strip()
                if not name or not date_s:
                    continue

                try:
                    basis_date = datetime.strptime(date_s, "%Y-%m-%d").date()
                except ValueError:
                    continue

                prev = latest.get(code)
                if prev is None or basis_date > prev["_basis_date_obj"]:
                    latest[code] = {
                        "stock_code": code,
                        "latest_company_name": name,
                        "latest_basis_date": basis_date.isoformat(),
                        "_basis_date_obj": basis_date,
                    }

    # 내부 키 제거
    result = {}
    for code, rec in latest.items():
        out = dict(rec)
        out.pop("_basis_date_obj", None)
        result[code] = out

    return result


def search_companies(mapping: dict[str, dict[str, str]], query: str, limit: int = 100) -> list[dict[str, str]]:
    q = (query or "").strip().lower()
    if not q:
        return []

    matches = [
        rec
        for rec in mapping.values()
        if q in rec["latest_company_name"].lower()
    ]
    matches.sort(key=lambda r: r["stock_code"])
    return matches[:limit]


def collect_rows_by_code(data_dir: Path, stock_code: str) -> list[dict[str, str]]:
    if not re.fullmatch(r"\d{6}", stock_code or ""):
        raise ValueError("stock_code must be 6 digits")

    return collect_rows_by_codes(data_dir, [stock_code]).get(stock_code, [])


def collect_rows_by_codes(data_dir: Path, stock_codes: Iterable[str]) -> dict[str, list[dict[str, str]]]:
    code_set = {code for code in stock_codes if re.fullmatch(r"\d{6}", code or "")}
    invalid_codes = sorted(set(stock_codes) - code_set)
    if invalid_codes:
        raise ValueError(f"invalid stock codes: {', '.join(invalid_codes)}")

    rows_by_code: dict[str, list[dict[str, str]]] = {code: [] for code in sorted(code_set)}
    if not code_set:
        return rows_by_code

    for fp in sorted(data_dir.glob("*.txt")):
        with _open_text(fp) as rf:
            reader = csv.reader(rf, delimiter="\t")
            try:
                header = next(reader)
            except StopIteration:
                continue

            if "종목코드" not in header:
                continue

            i_code = header.index("종목코드")
            for row in reader:
                if len(row) <= i_code:
                    continue
                m = CODE_RE.search(row[i_code])
                if not m:
                    continue
                code = m.group(1)
                if code not in code_set:
                    continue

                rec = {header[i]: (row[i] if i < len(row) else "") for i in range(len(header))}
                rec["source_file"] = fp.name
                rows_by_code[code].append(rec)

    return rows_by_code


def build_history_headers(rows: list[dict[str, str]]) -> list[str]:
    all_headers = {key for row in rows for key in row.keys() if key}
    ordered = [name for name in HISTORY_HEADER_PRIORITY if name in all_headers]
    tail = sorted(all_headers - set(ordered))
    return ordered + tail


def write_history_rows_tsv(out_file: Path, rows: list[dict[str, str]]) -> Path:
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        out_file.write_text("", encoding="utf-8")
        return out_file

    headers = build_history_headers(rows)
    with out_file.open("w", encoding="utf-8", newline="") as wf:
        writer = csv.DictWriter(wf, fieldnames=headers, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            clean_row = {key: value for key, value in row.items() if key}
            writer.writerow(clean_row)
    return out_file


def rebuild_history_cache_batch(data_dir: Path, by_code_dir: Path, stock_codes: Iterable[str]) -> dict[str, int]:
    codes = sorted(set(stock_codes))
    rows_by_code = collect_rows_by_codes(data_dir, codes)
    rebuilt = 0
    total_rows = 0

    for code in codes:
        out_file = by_code_dir / code / "history_rows.tsv"
        rows = rows_by_code.get(code, [])
        write_history_rows_tsv(out_file, rows)
        rebuilt += 1
        total_rows += len(rows)

    return {"rebuilt": rebuilt, "rows_written": total_rows}


def history_file_needs_rebuild(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return True

    with path.open(encoding="utf-8", newline="") as rf:
        try:
            header_line = next(rf)
        except StopIteration:
            return True

        headers = [part.strip() for part in header_line.rstrip("\r\n").split("\t")]
        if "" in headers:
            return True
        if not HISTORY_REQUIRED_COLUMNS.issubset(set(headers)):
            return True

        header_len = len(headers)
        for _ in range(20):
            try:
                line = next(rf)
            except StopIteration:
                break
            if not line.strip():
                continue
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) > header_len:
                return True

    return False
