# company 프로젝트

회사명 검색으로 종목코드를 찾고, 종목코드 기준으로 과거 전체 재무행을 조회하는 로컬 도구입니다.

## 핵심 규칙
- **기본 키는 종목코드(6자리)**
- 회사명은 변경될 수 있으므로 검색용으로만 사용
- 검색 시 최신 재무제표 기준 회사명→종목코드 매핑을 사용
- 과거 데이터 조회는 종목코드로 수행

## 준비된 파일
- 원본 데이터: `data/*.txt`
- 최신 매핑:
  - `metadata/latest_code_name_map.csv`
  - `metadata/latest_name_code_map.csv`
- 코드별 이력: `by_code/<종목코드>/history_rows.tsv`

## 실행 방법 (웹)
```bash
cd /Users/yoyobebe/project/company
python3 company_web.py
```
브라우저에서 `http://127.0.0.1:8787` 접속

## 제공 기능
1. 회사명 검색
2. 검색 결과(여러 회사) 표시
3. 종목코드 선택 시 전체 기간 재무 이력 조회
   - 최초 조회 시 `data`를 스캔해 `by_code/<code>/history_rows.tsv` 생성
   - 이후에는 캐시된 TSV를 재사용

## 테스트
```bash
cd /Users/yoyobebe/project/company
python3 -m pytest -q
```
