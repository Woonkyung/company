#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from valuation_band import write_per_band_html


def main() -> None:
    parser = argparse.ArgumentParser(description="PER 밴드 차트 HTML을 생성합니다.")
    parser.add_argument("company_code", help="6자리 종목코드. 예: 049720")
    parser.add_argument("--years", type=int, default=5, help="표시할 연수")
    parser.add_argument("--refresh-prices", action="store_true", help="주가 캐시를 무시하고 다시 다운로드")
    parser.add_argument("--data-dir", default=str(ROOT / "data"))
    parser.add_argument("--price-cache-dir", default=str(ROOT / "market_data" / "naver_prices"))
    parser.add_argument("--output-dir", default=str(ROOT / "output"))
    parser.add_argument("--history-file", default=None, help="by_code/<code>/history_rows.tsv 경로")
    args = parser.parse_args()

    history_file = Path(args.history_file) if args.history_file else ROOT / "by_code" / args.company_code / "history_rows.tsv"

    out_path = write_per_band_html(
        company_code=args.company_code,
        data_dir=Path(args.data_dir),
        price_cache_dir=Path(args.price_cache_dir),
        output_dir=Path(args.output_dir),
        history_file=history_file,
        years=args.years,
        refresh_prices=args.refresh_prices,
    )
    print(out_path)


if __name__ == "__main__":
    main()
