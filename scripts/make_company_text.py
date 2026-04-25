#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from company_text import write_company_text_csv


def main() -> None:
    parser = argparse.ArgumentParser(
        description="특정 종목코드의 핵심 재무 항목 시계열 CSV를 생성합니다."
    )
    parser.add_argument("company_code", help="6자리 종목코드. 예: 005930")
    parser.add_argument(
        "--data-dir",
        default=str(ROOT / "data"),
        help="원본 재무 TXT 폴더 경로",
    )
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "output"),
        help="결과 CSV를 저장할 폴더 경로",
    )
    args = parser.parse_args()

    out_path = write_company_text_csv(
        company_code=args.company_code,
        data_dir=Path(args.data_dir),
        output_dir=Path(args.output_dir),
    )
    print(out_path)


if __name__ == "__main__":
    main()
