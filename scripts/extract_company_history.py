#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path('/Users/yoyobebe/project/company')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from company_portal import collect_rows_by_code, write_history_rows_tsv

DATA_DIR = ROOT / 'data'
META_MAP = ROOT / 'metadata' / 'latest_code_name_map.csv'
BY_CODE_DIR = ROOT / 'by_code'
CODE_RE = re.compile(r"\[(\d{6})\]")


def resolve_code(code: str | None, name: str | None) -> tuple[str, str]:
    if code:
        code = code.strip()
        if not re.fullmatch(r'\d{6}', code):
            raise ValueError('종목코드는 6자리 숫자여야 합니다.')
        # 이름 조회
        latest_name = ''
        with META_MAP.open(encoding='utf-8') as f:
            for row in csv.DictReader(f):
                if row['stock_code'] == code:
                    latest_name = row['latest_company_name']
                    break
        return code, latest_name

    if not name:
        raise ValueError('--code 또는 --name 중 하나는 필수입니다.')

    name = name.strip()
    matches = []
    with META_MAP.open(encoding='utf-8') as f:
        for row in csv.DictReader(f):
            if row['latest_company_name'] == name:
                matches.append(row)

    if not matches:
        # 부분일치 fallback
        with META_MAP.open(encoding='utf-8') as f:
            for row in csv.DictReader(f):
                if name in row['latest_company_name']:
                    matches.append(row)

    if not matches:
        raise ValueError(f'회사명을 찾지 못했습니다: {name}')
    if len(matches) > 1:
        names = ', '.join([f"{m['latest_company_name']}({m['stock_code']})" for m in matches[:10]])
        raise ValueError(f'동일/유사 회사명이 여러 개입니다. --code로 지정하세요: {names}')

    m = matches[0]
    return m['stock_code'], m['latest_company_name']


def open_text(path: Path):
    for enc in ('cp949', 'euc-kr', 'utf-8'):
        try:
            return path.open('r', encoding=enc, errors='strict', newline='')
        except UnicodeDecodeError:
            continue
    return path.open('r', encoding='cp949', errors='ignore', newline='')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--code', help='6자리 종목코드')
    ap.add_argument('--name', help='회사명(최신 재무제표 기준)')
    args = ap.parse_args()

    code, latest_name = resolve_code(args.code, args.name)

    out_dir = BY_CODE_DIR / code
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / 'history_rows.tsv'

    rows = collect_rows_by_code(DATA_DIR, code)
    write_history_rows_tsv(out_file, rows)

    print(f'stock_code={code}')
    print(f'latest_name={latest_name}')
    print(f'output={out_file}')
    print(f'matched_rows={len(rows)}')


if __name__ == '__main__':
    main()
