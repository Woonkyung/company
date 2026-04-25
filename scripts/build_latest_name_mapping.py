#!/usr/bin/env python3
from __future__ import annotations

import csv
import re
from pathlib import Path
from datetime import datetime

DATA_DIR = Path('/Users/yoyobebe/project/company/data')
META_DIR = Path('/Users/yoyobebe/project/company/metadata')
META_DIR.mkdir(parents=True, exist_ok=True)

CODE_RE = re.compile(r"\[(\d{6})\]")


def iter_lines(path: Path):
    # 대부분 cp949/euc-kr
    for enc in ('cp949', 'euc-kr', 'utf-8'):
        try:
            with path.open('r', encoding=enc, errors='strict', newline='') as f:
                for line in f:
                    yield line
            return
        except UnicodeDecodeError:
            continue

    # 최후 fallback
    with path.open('r', encoding='cp949', errors='ignore', newline='') as f:
        for line in f:
            yield line


def main() -> None:
    files = sorted(DATA_DIR.glob('2025*.txt'))
    if not files:
        raise SystemExit('2025*.txt 파일을 찾지 못했습니다.')

    # code -> {latest_date, latest_name, source_file}
    latest: dict[str, dict] = {}

    scanned_rows = 0
    for fp in files:
        it = iter_lines(fp)
        header = None
        for raw in it:
            header = raw.rstrip('\n\r').split('\t')
            break
        if not header:
            continue

        idx = {name: i for i, name in enumerate(header)}
        req = ('종목코드', '회사명', '결산기준일')
        if not all(k in idx for k in req):
            continue

        i_code = idx['종목코드']
        i_name = idx['회사명']
        i_date = idx['결산기준일']

        for raw in it:
            scanned_rows += 1
            row = raw.rstrip('\n\r').split('\t')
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
                d = datetime.strptime(date_s, '%Y-%m-%d').date()
            except ValueError:
                continue

            prev = latest.get(code)
            if prev is None or d > prev['latest_date']:
                latest[code] = {
                    'latest_date': d,
                    'latest_name': name,
                    'source_file': fp.name,
                }

    out_code_map = META_DIR / 'latest_code_name_map.csv'
    out_name_map = META_DIR / 'latest_name_code_map.csv'

    with out_code_map.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['stock_code', 'latest_company_name', 'latest_basis_date', 'source_file'])
        for code in sorted(latest.keys()):
            rec = latest[code]
            w.writerow([code, rec['latest_name'], rec['latest_date'].isoformat(), rec['source_file']])

    # 이름 -> 코드 역매핑 (동명이인/법인명변형 대응 위해 1:N 허용)
    name_to_codes: dict[str, set[str]] = {}
    for code, rec in latest.items():
        name_to_codes.setdefault(rec['latest_name'], set()).add(code)

    with out_name_map.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['latest_company_name', 'stock_codes'])
        for name in sorted(name_to_codes.keys()):
            codes = sorted(name_to_codes[name])
            w.writerow([name, '|'.join(codes)])

    print(f'files_scanned={len(files)}')
    print(f'rows_scanned={scanned_rows}')
    print(f'unique_stock_codes={len(latest)}')
    print(f'output={out_code_map}')
    print(f'output={out_name_map}')


if __name__ == '__main__':
    main()
