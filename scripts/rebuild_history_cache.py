#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path('/Users/yoyobebe/project/company')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from company_portal import history_file_needs_rebuild, rebuild_history_cache_batch

DATA_DIR = ROOT / 'data'
BY_CODE_DIR = ROOT / 'by_code'


def rebuild_one(stock_code: str, force: bool = False) -> tuple[str, str, int]:
    out_file = BY_CODE_DIR / stock_code / 'history_rows.tsv'
    if not force and not history_file_needs_rebuild(out_file):
        return stock_code, 'skipped', 0

    stats = rebuild_history_cache_batch(DATA_DIR, BY_CODE_DIR, [stock_code])
    return stock_code, 'rebuilt', int(stats['rows_written'])


def discover_codes() -> list[str]:
    codes = sorted(p.name for p in BY_CODE_DIR.iterdir() if p.is_dir() and p.name.isdigit() and len(p.name) == 6)
    return codes


def main() -> None:
    parser = argparse.ArgumentParser(description='by_code history_rows.tsv 캐시를 표준 포맷으로 재생성합니다.')
    parser.add_argument('codes', nargs='*', help='재생성할 6자리 종목코드. 비우면 by_code 전체를 대상으로 함')
    parser.add_argument('--dry-run', action='store_true', help='실제 재생성 없이 대상만 출력')
    parser.add_argument('--force', action='store_true', help='정상 캐시도 강제로 재생성')
    args = parser.parse_args()

    codes = sorted(set(args.codes)) if args.codes else discover_codes()
    if not codes:
        print('no codes found')
        return

    if not args.dry_run:
        target_codes = []
        skipped = 0
        for code in codes:
            out_file = BY_CODE_DIR / code / 'history_rows.tsv'
            needs_rebuild = args.force or history_file_needs_rebuild(out_file)
            if needs_rebuild:
                target_codes.append(code)
            else:
                skipped += 1

        if len(target_codes) > 1:
            stats = rebuild_history_cache_batch(DATA_DIR, BY_CODE_DIR, target_codes)
            for code in target_codes:
                print(f'{code}\trebuilt')
            for code in codes:
                if code not in target_codes:
                    print(f'{code}\tskipped\trows=0')
            print(f"rebuilt={stats['rebuilt']}")
            print(f"rows_written={stats['rows_written']}")
            print(f"skipped={skipped}")
            return

    total_rebuilt = 0
    total_rows = 0
    for code in codes:
        out_file = BY_CODE_DIR / code / 'history_rows.tsv'
        needs_rebuild = args.force or history_file_needs_rebuild(out_file)
        if args.dry_run:
            print(f'{code}\t{"rebuild" if needs_rebuild else "keep"}')
            continue

        stock_code, status, row_count = rebuild_one(code, force=args.force)
        print(f'{stock_code}\t{status}\trows={row_count}')
        if status == 'rebuilt':
            total_rebuilt += 1
            total_rows += row_count

    if not args.dry_run:
        print(f'rebuilt={total_rebuilt}')
        print(f'rows_written={total_rows}')


if __name__ == '__main__':
    main()
