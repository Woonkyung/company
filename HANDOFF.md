# HANDOFF

Last updated: 2026-04-24
Workspace: `/Users/yoyobebe/project/company`

## 목적

이 프로젝트는 한국 상장사 재무 TXT 원본을 기반으로 회사 검색, 종목코드별 이력 캐시, 멀티플 밴드 차트, 운영일수 차트, 운영일수 변화 순위를 제공하는 로컬 웹 도구다.

핵심 사용자 흐름:
- 회사명 검색
- 회사 선택
- 차트 바로 확인
- 필요 시 재무 이력 표 보기
- 메인에서 최근 조회 회사 재진입
- 메인에서 운영일수 변화 순위 확인

## 현재 진입점

- 웹 서버: `company_web.py`
- 재무 항목 추출/정규화: `company_text.py`
- 차트/가격/운영일수 계산: `valuation_band.py`
- 히스토리 캐시 재생성: `scripts/rebuild_history_cache.py`

실행:

```bash
cd /Users/yoyobebe/project/company
python3 company_web.py
```

기본 동작:
- 서버는 즉시 뜬다.
- `history_rows.tsv`는 요청 시 자동 재생성된다.
- 가격 캐시는 5분 TTL을 사용한다.

선택 환경변수:

```bash
COMPANY_WARM_HISTORY_CACHE=1 python3 company_web.py
COMPANY_FORCE_REBUILD_HISTORY=1 python3 company_web.py
```

## 현재 구현된 기능

### 1. 검색/캐시

- `metadata/latest_code_name_map.csv` 기준 회사명 검색
- `by_code/<code>/history_rows.tsv` 캐시 자동 사용
- 캐시 포맷이 깨졌으면 자동 재생성
- 메인페이지에 최근 조회 회사 노출
  - 기준: `by_code/<code>/history_rows.tsv`의 `mtime`

### 2. 가격 데이터

- 소스: 네이버 일별시세
- 저장 위치: `market_data/naver_prices/<code>.csv`
- TTL: 5분
- 같은 회사에서 탭 전환 시 재다운로드하지 않음
- 5분이 지나면 다음 요청 시 재조회

주의:
- 현재는 일별 데이터다. 실시간/분봉 데이터가 아니다.

### 3. 밸류에이션 밴드 차트

현재 지원:
- `PER`
- `PBR`
- `PSR`
- `P/OCF`
- `P/FCF`
- `EV/EBITDA`
- `EV/Sales`
- `EV/EBIT`
- `EV/NOPAT`
- `EV/IC`
- `EV/(EBITDA-CapEx)`

구현 메모:
- 주가와 밴드는 같은 단위 가격/EV 레벨로 환산해서 같은 축에 그림
- 밴드 레벨은 `min/max`가 아니라 `10%~90% percentile` 기반
- y축은 음수 금지
- y축 하단은 무조건 0이 아니라 최근/분위 기반 저점 근처를 사용

### 4. 운영일수 차트

현재 지원:
- `DSO`
- `DIO`
- `DPO`
- `CCC`

표시 방식:
- 주가: 좌측 축
- 운영일수: 우측 축
- 밴드 차트와 별개 렌더러 사용

정의:
- `DSO = 평균 매출채권 / TTM 매출 × 365`
- `DIO = 평균 재고자산 / TTM 매출원가 × 365`
- `DPO = 평균 매입채무 / TTM 매출원가 × 365`
- `CCC = DIO + DSO - DPO`

평균 잔액:
- 직전 분기와 현재 분기 평균

### 5. 운영일수 순위

메인페이지 링크:
- `DSO 순위`
- `DIO 순위`
- `DPO 순위`
- `CCC 순위`

현재 순위 기준:
- 최신 절대값이 아니라 전분기 대비 변화량
- `DSO`, `DIO`, `CCC`: 감소할수록 개선
- `DPO`: 증가할수록 개선

즉:
- `DSO/DIO/CCC`: `delta = current - previous`가 더 작을수록 상위
- `DPO`: `delta`가 더 클수록 상위

비교 대상 제한:
- `metadata/latest_code_name_map.csv`에서 최신 기준일인 회사만 후보
- 실제 운영일수 최신 기준일도 같은 회사만 포함
- 계산 불가 회사 제외

현재 의도:
- 예: 최신이 `2025-12-31`이면 `2025-09-30` 대비 변화 비교
- 다음 분기 데이터가 들어오면 자동으로 최신 분기 vs 직전 분기로 넘어감

순위 캐시:
- 위치: `metadata/rankings/<metric>_<basis_date>.csv`
- 캐시 무효화 조건:
  - 후보 회사의 `history_rows.tsv`가 순위 캐시보다 새로우면 재계산

### 6. 순위표 왕복

- 순위표에서 회사 클릭 시 `return_to=/ranking?...` 전달
- 회사 화면, 탭 전환, 재무 이력 화면에서도 계속 유지
- 사용자는 순위표에서 회사 점검 후 다시 순위표로 돌아갈 수 있음

## 주요 파일별 역할

### `company_web.py`

핵심 역할:
- 홈/검색/차트/히스토리/순위 HTTP 핸들러
- 최근 조회 회사 목록
- 운영일수 순위 계산과 순위 캐시
- `return_to` 기반 복귀 링크 유지

중요 함수:
- `ensure_history_file()`
- `recent_companies()`
- `current_latest_mapping_basis_date()`
- `rankable_cached_codes()`
- `operating_day_ranking()`
- `ranking_cache_path()`
- `ranking_cache_is_fresh()`
- `with_return_to()`

### `valuation_band.py`

핵심 역할:
- 네이버 가격 수집/캐시
- 모든 밴드 차트 계산
- 운영일수 차트 계산
- 운영일수 최신값/변화량 계산
- SVG 렌더링

중요 함수:
- `fetch_naver_daily_prices()`
- `build_*_band_series()`
- `build_dso_series()`, `build_dio_series()`, `build_dpo_series()`, `build_ccc_series()`
- `build_operating_day_latest()`
- `build_operating_day_change()`
- `_build_operating_day_quarterly_days()`
- `render_band_html()`
- `render_metric_overlay_html()`

### `company_text.py`

핵심 역할:
- 원본 TXT에서 항목코드 매칭
- 회사별 `MatchedRow` 구성
- 핵심 항목 alias 관리

중요 항목:
- `revenue`
- `profit_loss`
- `basic_eps`
- `operating_income_loss`
- `profit_before_tax`
- `income_tax_expense`
- `cashflow_operating`
- `purchase_of_property_plant`
- `depreciation_expense`
- `trade_receivable`
- `trade_payable`
- `inventories`
- `property_plant_and_equipment`

## 확인된 동작

실제 작업 중 확인했던 대표 코드:
- `049720`
- `000120`
- `005180`

특히 `005180` 빙그레는 PER 축/밴드 이상치를 직접 점검했고,
현재는 퍼센타일 밴드 + 수정된 y축 규칙으로 이전보다 보기 좋아진 상태다.

## 테스트 상태

마지막 확인:

```bash
PYTHONPATH=. pytest -q
```

결과:
- `29 passed`

주의:
- 이 프로젝트는 git repo가 아닐 수 있다. `git status`는 실패할 수 있다.

## 설계상 중요한 규칙

### 1. 순위는 절대값보다 변화량

운영일수 순위는 최신값 자체가 아니라 개선 정도를 본다.

### 2. 순위는 같은 기준일끼리만 비교

최신 기준일이 다른 회사를 섞으면 의미가 깨진다.

### 3. 가격은 일별, 재무는 분기별

가격은 TTL 캐시, 재무는 파일 캐시로 관리한다.

### 4. 탭 이동에서 네트워크 낭비 금지

같은 회사에서 차트 탭 전환 시 가격 재조회 반복은 피한다.

### 5. 차트 y축은 음수 금지

가격/EV 차트에서 음수 축은 사용자 해석을 망친다.

## 알려진 한계 / 다음 후보 작업

### A. 운영일수 순위 첫 계산 속도

지금은 결과 캐시가 있지만,
최초 생성 시 후보 회사 수가 많으면 느릴 수 있다.

다음 개선 후보:
- 순위 캐시를 미리 생성하는 배치 스크립트
- 회사별 운영일수 최신/직전 값을 별도 캐시에 저장

### B. 가격 소스 한계

현재는 네이버 일별시세 기반이라 실시간이 아니다.

다음 개선 후보:
- 실시간 또는 장중 소스 붙이기
- 장 마감 이후/장중 동작 방식 분리

### C. 차트 UX

지금은 SVG 직접 렌더링이다.

다음 개선 후보:
- hover tooltip
- 기간 선택
- 순위표에서 다음/이전 회사 이동

### D. 순위 화면 고도화

다음 개선 후보:
- 업종 필터
- 시총/시장 필터
- 최소 매출 규모 필터
- 정렬 기준 토글

## 새 세션에서 바로 시작하는 방법

### 서버 실행

```bash
cd /Users/yoyobebe/project/company
python3 company_web.py
```

### 빠른 확인 포인트

1. 홈에서 최근 조회 회사가 보이는지
2. `005180` PER 차트가 과도하게 뜨지 않는지
3. `Operating Days`의 `DSO/DIO/DPO/CCC` 차트가 뜨는지
4. 메인의 운영일수 순위가 열리는지
5. 순위표에서 회사 들어갔다가 다시 순위표로 돌아오는지

## 핸드오프 전략 템플릿

다른 프로젝트에서도 아래 구조를 재사용하면 좋다.

1. 목적
2. 현재 진입점
3. 현재 구현된 기능
4. 데이터 소스와 캐시 규칙
5. 주요 파일별 역할
6. 마지막 검증 명령과 결과
7. 설계상 절대 깨지면 안 되는 규칙
8. 알려진 한계
9. 다음 후보 작업
10. 새 세션에서 바로 확인할 체크리스트

핸드오프 파일은 가능한 한:
- 추상 설명보다 실제 파일/함수명을 쓸 것
- 마지막으로 검증한 명령을 포함할 것
- 캐시/TTL/기준일 같은 운영 규칙을 명확히 적을 것
- “왜 이렇게 설계했는지”를 짧게라도 남길 것

