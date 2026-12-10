# 도큐먼트 AI × 직무 페르소나 기반 HR·프로젝트 관리 대시보드 — 목업 구현 계획

> 기간: 약 1주 (5~6 영업일) / 형태: 동작하는 목업(Mock-up)
> 기술 스택: Python 3.13, Streamlit, Plotly, pandas/openpyxl, pdfplumber, LLM SDK — `google-genai`(Gemini, 기본) / `openai`(GPT) / `anthropic`(Claude) 중 config로 선택
> 작업 경로: `e:\vscode_project\bistelligence\doc_ai_agent\` (모든 코드·데이터·문서는 이 폴더 안에 생성)

---

## 0. 확정된 의사결정

| 항목 | 결정 내용 |
|---|---|
| LLM | **멀티 프로바이더**: Gemini(기본, 무료 API) / OpenAI GPT / Anthropic Claude를 `config.yaml`로 선택. **문서 파싱용 모델**과 **판단용 모델(페르소나 인사이트·액션 플랜)**을 분리해 역할마다 다른 회사 모델도 지정 가능하며, 모델별 호출 제한(RPM/RPD)을 따로 관리 |
| 보고서 파싱 | **LLM 구조화 추출 + 규칙기반 폴백**. `config.yaml`의 `llm.enabled`로 on/off하며, off일 때는 **규칙기반만으로 전 기능 동작** |
| 페르소나 | `personas/` 폴더에 업로드된 `*.md`(예: `HR.md`, `BU.md`, `PM.md`)만 로드·실행. 파일이 없으면 해당 페르소나는 동작하지 않음 |
| 대시보드 | Streamlit (+ Plotly 간트/히트맵) |
| 진행도 산정 | **계획 대비 일정 경과 비교**: 실적 진행도(보고 기반) vs 계획 진행도(일정 경과 기반) → 지연 여부 판정 |
| 투입 단위 | **M/M** (1.0 / 0.75 / 0.5 / 0.25 단위). 시간 단위는 사용하지 않음 |
| 포화도 기준 | 월별 M/M 합계 `< 0.75` 여유 / `0.75 ~ 1.0` 적정 / `> 1.0` 과부하 (config에서 수정 가능) |
| 보고서 작성 단위 | **개인별 보고 + PM(프로젝트)별 보고 혼재** |
| 보고서 형식 | 반정형 템플릿 + 일부 자유서술, `.txt` / `.pdf` |
| 목업 규모 | 인력 18명 / 프로젝트 6개 |
| 기간 | 2026-07 ~ 2027-06, **기준일 2026-12-04(금)**, 보고서는 최근 4주치(11월 2주 차~12월 1주 차) |

---

## 1. 전체 아키텍처

```
[입력]                         [처리 파이프라인]                          [출력]
HR 엑셀 (.xlsx) ──┐
                  ├─▶ ① Ingest ─▶ ② Parse ─▶ ③ Normalize/Match ─▶ ④ Compute ─▶ ⑤ Persona ─▶ Streamlit 대시보드
주간/일일 보고    │    (수집)      (규칙 or LLM)  (인명·프로젝트·태스크    (진행도·포화도·   (HR/PM/BU…    - 개요 KPI
(.txt / .pdf) ────┘                              매칭, 충돌 해소)       간트 데이터)      인사이트·액션플랜) - 간트(프로젝트/인력)
                                                                                                         - 포화도 히트맵
config.yaml ─────────────── (LLM on/off, 모델, 임계값, 기준일, 경로) ───────────────────────────────────── - 보고서 분석 / 인사이트
personas/*.md ──────────────────────────────────────────────────────────────────────▶ ⑤
```

- 각 단계는 독립 모듈이며 결과는 `data/processed/`에 JSON/Parquet으로 캐시 → 대시보드는 캐시만 읽어 빠르게 렌더링.
- LLM 결과는 **원문 파일 해시 기준으로 캐싱**하여 같은 파일을 다시 처리할 때 토큰을 쓰지 않음.
- LLM 호출은 역할별로 두 모델로 나눔: ② Parse → **파싱 모델**(경량·한도 넉넉), ⑤ Persona → **판단 모델**(추론 성능 우선·호출 횟수 적음).

---

## 2. 디렉터리 구조

```
bistelligence/
├─ CLAUDE.md
└─ doc_ai_agent/                # ★ 작업 루트 (이하 모든 파일은 이 폴더 기준)
├─ plan.md
├─ README.md                    # 실행 방법·설정·페르소나 추가·데모 시나리오
├─ config.yaml                  # 전역 설정 (아래 §3)
├─ requirements.txt
├─ .env.example                 # GEMINI_API_KEY= / OPENAI_API_KEY= / ANTHROPIC_API_KEY=
├─ app.py                       # Streamlit 엔트리포인트 (st.navigation, 사이드바: 기준일·모드·파이프라인 실행)
├─ .streamlit/config.toml       # 라이트 테마
├─ dashboard/
│  ├─ style.py                  # 색(프로젝트=categorical 고정, 상태=status+아이콘, 포화도)·공통 레이아웃
│  ├─ charts.py                 # Plotly 그림 생성 (순수 함수: bullet·간트·추이·히트맵·인력 간트)
│  └─ common.py                 # 결과 로딩(캐시)·사이드바
├─ views/                       # 페이지 (st.Page)
│  ├─ overview.py               # 1. 개요
│  ├─ project_gantt.py          # 2. 프로젝트 간트
│  ├─ people.py                 # 3. 인력 간트·포화도
│  ├─ reports.py                # 4. 보고서 분석 (Day 6)
│  ├─ insights.py               # 5. 페르소나 인사이트 (Day 5)
│  └─ upload.py                 # 6. 데이터 업로드 (Day 6)
├─ core/
│  ├─ config.py                 # config.yaml 로딩
│  ├─ models.py                 # pydantic 데이터 모델 (Employee, Project, Task, Allocation, ReportItem …)
│  ├─ ingest/
│  │  ├─ excel_loader.py        # HR 엑셀 → 정형 데이터
│  │  └─ report_loader.py       # .txt/.pdf → 원문 텍스트 + 메타(파일명, 날짜)
│  ├─ parse/
│  │  ├─ matcher.py             # 보고서 표현 ↔ 인력·프로젝트·태스크 퍼지 매칭 (규칙/LLM 공용)
│  │  ├─ rule_parser.py         # 정규식/키워드 기반 파서
│  │  ├─ llm_parser.py          # LLM 구조화 추출 (프로바이더 무관, pydantic 스키마로 JSON 강제)
│  │  └─ router.py              # config에 따라 rule / llm / hybrid 선택
│  ├─ llm/
│  │  ├─ client.py              # 역할(parsing / reasoning) → config의 provider·model로 클라이언트 생성 (팩토리)
│  │  ├─ providers/
│  │  │  ├─ base.py             # 공통 인터페이스: generate_text(), generate_json(schema)
│  │  │  ├─ gemini.py           # google-genai (response_schema)
│  │  │  ├─ openai.py           # openai (Structured Outputs / json_schema), base_url로 호환 서버도 지원
│  │  │  └─ anthropic.py        # anthropic (Structured Outputs: output_config.format)
│  │  ├─ rate_limiter.py        # 모델별 RPM·RPD 제한, 429 재시도(지수 백오프), 일일 사용량 기록
│  │  └─ cache.py               # 입력 해시 기반 응답 캐시
│  ├─ normalize.py              # 태스크별 최신 실적 확정, 개인/PM 보고 충돌 해소, 보고 제출 현황
│  ├─ metrics/
│  │  ├─ progress.py            # 계획 vs 실적 진행도, SPI, 상태 판정
│  │  └─ saturation.py          # 인원별 월간 M/M 합계, 포화도 등급
│  ├─ persona/
│  │  ├─ loader.py              # personas/*.md 스캔·파싱
│  │  └─ engine.py              # LLM 모드 / 규칙 모드 인사이트 생성
│  └─ pipeline.py               # ①~⑤ 일괄 실행 (CLI: python -m core.pipeline)
├─ personas/                    # ★ 여기에 올린 md만 활성화
│  ├─ HR.md
│  ├─ PM.md
│  └─ BU.md
├─ samples/personas/QA.md       # 페르소나 추가 시연용 샘플 (personas/에 넣어야 활성화)
├─ scripts/
│  ├─ mock_spec.py              # 목업 인력·프로젝트·WBS·투입계획·시나리오 정의
│  ├─ generate_mock_data.py     # 목업 엑셀·보고서 생성기 (재현 가능, seed 고정) + 정답(data/mock_truth)
│  └─ eval_parser.py            # 파서 정확도 평가 (정답 대비, rule/hybrid/llm 모드 비교)
├─ data/
│  ├─ raw/
│  │  ├─ hr/HR_프로젝트_인력분포_2026H2.xlsx
│  │  └─ reports/               # weekly_*.txt, daily_*.txt, *.pdf
│  └─ processed/                # 파이프라인 결과 캐시 (+ llm_cache/)
└─ tests/                       # 파서·지표 계산 단위 테스트
```

---

## 3. 설정 파일 (`config.yaml`) 초안

```yaml
base_date: 2026-12-04            # 기준일 (진행도·경과율 계산 기준)

paths:
  hr_excel: data/raw/hr/
  reports: data/raw/reports/
  personas: personas/            # 이 폴더의 *.md만 페르소나로 로드
  processed: data/processed/

llm:
  enabled: true                  # false → 규칙기반만 사용 (토큰 0)
  mode: hybrid                   # rule_only | llm_only | hybrid
                                 #  hybrid: 규칙 파서 먼저 → 신뢰도 낮은 문서만 LLM
  hybrid_confidence_threshold: 0.7
  cache: true                    # 입력 해시 기준 결과 캐시
  persona_insights: true         # 페르소나 인사이트에 LLM 사용 여부 (false면 규칙 템플릿)

  # 1) 사용할 수 있는 프로바이더 목록 — API 키는 .env의 환경변수 이름으로만 참조
  providers:
    gemini:    { api_key_env: GEMINI_API_KEY }      # Google AI Studio (무료 등급)
    openai:    { api_key_env: OPENAI_API_KEY }      # GPT 계열
    anthropic: { api_key_env: ANTHROPIC_API_KEY }   # Claude 계열
    # openai_compatible: { api_key_env: LOCAL_LLM_KEY, base_url: http://localhost:11434/v1 }  # (선택) Ollama·vLLM 등

  # 2) 역할별 모델 — provider + name만 바꾸면 회사·모델 교체 (역할마다 다른 회사 사용 가능)
  models:
    parsing:                     # 문서 파싱(구조화 추출): 호출 많음 → 경량·한도 넉넉한 모델
      provider: gemini
      name: gemini-2.5-flash-lite
      rpm: 15                    # 분당 요청 수 제한 (null이면 제한 없음)
      rpd: 1000                  # 일일 요청 수 제한 (null이면 제한 없음)
      temperature: 0.0
      max_output_tokens: 4096
    reasoning:                   # 페르소나 판단·인사이트·액션 플랜: 호출 적음 → 추론 성능 우선
      provider: gemini
      name: gemini-2.5-flash
      rpm: 10
      rpd: 250
      temperature: 0.3
      max_output_tokens: 8192

  # 3) (참고) 교체 예시 — 주석 해제 후 models.* 에 덮어쓰기
  # parsing:   { provider: openai,    name: gpt-5-mini,        rpm: null, rpd: null }
  # reasoning: { provider: anthropic, name: claude-sonnet-5-5, rpm: null, rpd: null }

  fallback_chain: []             # (선택) 1순위 모델 실패·한도 초과 시 순서대로 시도할 대체 모델 목록
                                 #  예: [{ provider: openai, name: gpt-5-mini }]

  on_quota_exceeded: fallback_rule   # 한도 초과 시: fallback_rule(규칙기반 전환) | wait(대기 후 재시도)
  max_retries: 3                     # 429/5xx 지수 백오프 재시도

saturation:                      # 월별 M/M 합계 기준
  low: 0.75                      # 미만: 여유
  high: 1.0                      # 초과: 과부하 (0.75~1.0 적정)

progress:
  warn_gap: 0.10                 # 계획-실적 차이 10%p 이상 → 주의
  delay_gap: 0.20                # 20%p 이상 → 지연
  report_priority: personal      # 개인/PM 보고 충돌 시 우선순위 (personal | pm | latest)
```

`llm.enabled: false`이거나 API 키가 없으면 자동으로 `rule_only`로 동작하며, 대시보드 상단에 현재 모드(🟢 LLM / ⚪ 규칙기반)와 **모델별 오늘 사용량 / 일일 한도**를 표시한다.

> 위 모델명·RPM·RPD는 초기값입니다. 기본값은 Gemini 무료 등급이며, 한도가 수시로 바뀌므로 구현 첫날 Google AI Studio에서 현재 제공 모델과 한도를 확인해 반영합니다. GPT·Claude 예시 모델명도 사용 시점의 각 사 모델 목록에서 확인 후 기입합니다. 프로바이더·모델명은 config로만 관리하므로 코드 수정 없이 교체할 수 있습니다.
>
> 선택한 역할의 프로바이더 API 키가 없으면 해당 역할만 규칙기반으로 동작합니다(예: 파싱은 Gemini로, 판단은 키가 없어 규칙 템플릿으로).

---

## 4. 목업 HR 엑셀 설계

파일: `HR_프로젝트_인력분포_2026H2.xlsx` — 4개 시트 + 선택 시트 `보고대상`(주간보고 제출 대상: 보고종류·사번/이름·프로젝트코드·시작일·종료일·비고)

### 4.1 `인력` 시트 (18명)
| 사번 | 이름 | 직무 | 직급 | 소속팀 | 입사일 |
|---|---|---|---|---|---|
| E001 | (가상 인명) | AI에이전트 개발 | 책임 | AI플랫폼팀 | … |

- 직무 구성: **AI에이전트 개발 7명, 백엔드 5명, 프론트엔드 4명, PM 2명**
- 직급: 선임/책임/수석 혼합

### 4.2 `프로젝트` 시트 (6개)
| 코드 | 프로젝트명 | 고객/구분 | 시작일 | 종료일 | PM | 상태 |
|---|---|---|---|---|---|---|
| P01 | 제조 설비 이상탐지 AI 에이전트 | 외부 고객 | 2026-07-01 | 2026-12-31 | … | 진행 |
| P02 | 사내 문서 RAG 검색 어시스턴트 | 사내 | 2026-08-01 | 2027-01-31 | … | 진행 |
| P03 | 고객 상담 멀티에이전트 플랫폼 | 외부 고객 | 2026-09-01 | 2027-03-31 | … | 진행 |
| P04 | MLOps 모니터링 대시보드 | 사내 | 2026-07-15 | 2026-11-30 | … | 완료 |
| P05 | 공정 데이터 수집 API 고도화 | 외부 고객 | 2026-10-01 | 2027-04-30 | … | 진행 |
| P06 | 에이전트 오케스트레이션 SDK | 사내 R&D | 2026-12-01 | 2027-06-30 | … | 착수 |

### 4.3 `WBS` 시트 (프로젝트별 6~10개 태스크)
| 프로젝트코드 | 태스크ID | 태스크명 | 담당자 | 시작일 | 종료일 | 가중치 | 진척률(10/31 기준) |
|---|---|---|---|---|---|---|---|
| P01 | P01-T03 | 이상탐지 에이전트 프롬프트·툴 설계 | … | 2026-08-01 | 2026-09-15 | 0.15 | 100% |

- 가중치 합계 = 1.0 (프로젝트별)
- `진척률(10/31 기준)`: 본사가 월말에 갱신하는 기준값(추가 결정). 보고서가 없는 태스크(보고 기간 이전에 끝난 태스크 등)는 이 값을 실적으로 쓰고, 이후 보고서가 들어오면 덮어씀
- 태스크 유형: 요구분석 / 설계 / 에이전트 개발 / API 개발 / UI 개발 / 통합테스트 / 배포

### 4.4 `투입계획` 시트 (M/M, 월 단위 매트릭스)
| 사번 | 이름 | 프로젝트코드 | 2026-07 | 2026-08 | … | 2027-06 |
|---|---|---|---|---|---|---|
| E003 | … | P01 | 0.5 | 0.5 | … | |
| E003 | … | P03 | | 0.25 | 0.5 | … |

- 값은 `1.0 / 0.75 / 0.5 / 0.25`만 사용
- **의도적으로 넣는 시나리오** (데모 포인트)
  - 과부하 2명: 11~12월 합계 1.25 M/M (P01 마감 + P03 병행)
  - 여유 1~2명: P04 종료 후 12월 합계 0.5 M/M 이하
  - 지연 프로젝트 1개(P03 계열): 실적이 계획보다 20%p 이상 뒤처짐
  - 선행 프로젝트 1개(P02): 계획보다 빠름

---

## 5. 목업 보고서 설계

### 5.1 종류 (총 약 25~30개 파일)
| 종류 | 작성자 | 형식 | 수량 |
|---|---|---|---|
| 개인 주간보고 | 개인 | .txt | 4주 × 대상 16명(PM 제외) − 미제출 6 = 58 |
| 개인 일일보고 | 개인 | .txt | 기준 주간 며칠분 ≈ 6 |
| PM 프로젝트 주간보고 | PM | .txt / .pdf | 4주 × 2~3 프로젝트 ≈ 8 (그중 3~4개 PDF) |

### 5.2 반정형 템플릿 예시 (개인 주간보고)
```
제목: [주간보고] 2026.11.30 ~ 12.04 / 홍길동(AI플랫폼팀)

1. 금주 실적
 - [P01] 이상탐지 에이전트 툴 연동 : 진척 80% → 90%, 설비 알람 API 연동 완료
 - [P03] 상담 라우팅 에이전트 : 평가셋 구축 중 (약 절반 정도 진행)

2. 차주 계획
 - [P01] 통합테스트 시나리오 작성
3. 이슈/요청사항
 - P01 마감과 P03 일정이 겹쳐 리소스 부족, 백엔드 지원 요청
```
- **자유서술 요소**를 의도적으로 섞음: "약 절반", "거의 마무리", 프로젝트 코드 없이 이름 축약("상담 플랫폼"), 태스크명 표현 불일치 등 → 규칙기반 vs LLM 정확도 차이를 데모에서 보여줄 수 있음.
- PM 보고는 프로젝트 단위 태스크 표(태스크 / 진척률 / 상태 / 리스크) + 총평 서술.

### 5.3 추출 대상 스키마 (공통 출력)
```json
{
  "report_type": "personal_weekly | personal_daily | pm_weekly",
  "author": "홍길동", "period": {"start": "2026-11-30", "end": "2026-12-04"},
  "items": [
    {"project": "P01", "task": "P01-T05", "task_text": "툴 연동",
     "progress": 0.9, "status": "진행|완료|지연|보류",
     "next_plan": "...", "issues": ["..."], "confidence": 0.85}
  ],
  "issues": ["..."], "requests": ["..."]
}
```

---

## 6. 처리 로직 상세

### 6.1 규칙기반 파서 (`rule_parser.py`)
- 섹션 헤더 탐지(`금주 실적`, `차주 계획`, `이슈`), 프로젝트 태그 `[P\d\d]` 및 프로젝트명 사전 매칭
- 진척률: `\d+%`, `A% → B%`(뒤 값 채택), 키워드 사전(`완료`=1.0, `거의 마무리`=0.9, `절반`=0.5, `착수`=0.1 …)
- 태스크 매칭: WBS 태스크명과 **퍼지 매칭**(rapidfuzz), 임계값 미만이면 `confidence` 하락
- 문서 전체 `confidence` 산출 → hybrid 모드에서 LLM 재처리 여부 판단 근거

### 6.2 LLM 파서 (`llm_parser.py`) — 파싱 모델 사용
- **파싱 모델**(`llm.models.parsing`)에 **원문 + 해당 기간 WBS 태스크 목록 + 인력 목록**을 컨텍스트로 제공 → §5.3 스키마로 구조화 출력
- 파서는 공통 인터페이스 `generate_json(prompt, schema)`만 호출하고, JSON 강제 방식은 프로바이더 어댑터가 처리:
  - Gemini: `response_mime_type: application/json` + `response_schema`
  - OpenAI: Structured Outputs(`json_schema`)
  - Claude: Structured Outputs (`output_config.format` json_schema) — 현재 Claude 모델은 강제 tool_choice를 받지 않으므로 tool use 대신 사용, temperature 미전송
- 프롬프트는 프로바이더 공통으로 하나만 관리 (`core/parse/prompts/`)
- 응답은 pydantic으로 검증, 스키마 불일치·실패·타임아웃 시 규칙 파서 결과로 자동 폴백
- 결과는 `data/processed/llm_cache/{sha256}.json`에 저장

### 6.2.1 호출 제한 관리 (`core/llm/rate_limiter.py`)
- 모델별로 분당(RPM)·일일(RPD) 호출 수를 따로 계산 → RPM 도달 시 다음 슬롯까지 자동 대기
- 일일 사용량은 `data/processed/llm_usage.json`에 **프로바이더·모델별**로 기록 (일일 초기화 시각은 프로바이더별 설정, Gemini 무료 등급은 태평양 시간 자정)
- `rpm`/`rpd`가 null인 모델(유료 GPT·Claude 등)은 대기 없이 호출하되, 429 응답 시 동일하게 재시도
- 1순위 모델이 한도 초과·장애일 때 `fallback_chain`에 대체 모델이 있으면 순서대로 시도하고, 모두 실패하면 규칙기반으로 전환
- 429 응답 시 지수 백오프 재시도(`max_retries`), 5xx(서버 과부하)는 1회만 재시도 후 그 실행 동안 해당 모델을 건너뛰고 대체 모델로 전환
- Gemini 무료 등급은 503/504 실패도 일일 한도에 잡히는 것이 확인되어 **모든 시도를 로컬 집계에 차감**, 서버가 일일 한도 소진(429 PerDay)을 알리면 로컬 집계도 한도까지 맞춰 이후 호출 없이 건너뜀
- 기본 `fallback_chain`: 판단 모델(3.8-flash) 과부하·소진 시 파싱 모델(3.5-flash-lite)로 대체 → 그래도 실패하면 규칙 템플릿
- 파싱 모델 한도가 소진돼도 판단 모델 한도는 별도이므로 페르소나 인사이트는 계속 생성 가능 (반대도 동일)

### 6.3 정규화·충돌 해소 (`normalize.py`)
- 동일 태스크에 대해 개인 보고와 PM 보고가 모두 있을 때: `config.progress.report_priority` 규칙 적용 (기본 `personal`, 같은 날짜면 최신 문서 우선)
- 일일보고는 같은 주의 주간보고보다 최신이면 덮어씀
- 보고가 한 번도 없는 태스크는 "보고 누락"으로 표시
- **보고 제출 현황**: 주차마다 제출 대상을 먼저 정하고(HR 엑셀 `보고대상` 시트, 없으면 투입 기준) 실제 제출과 대조 → 한 번도 안 낸 사람도 미제출로 잡음. 목업 시나리오: 황태민 4주 전부 미제출, 서유나 11/20 주·권나연 12/04 주 미제출

### 6.4 진행도 계산 (`progress.py`) — 계획 대비 일정 경과 비교
- **태스크 계획 진행도** = `clip((기준일 - 시작일) / (종료일 - 시작일), 0, 1)`
- **태스크 실적 진행도** = 최신 보고 진척률 (보고 없으면 엑셀 `진척률(기준일)` 값 사용)
- **프로젝트 진행도** = Σ(태스크 가중치 × 진행도) — 계획/실적 각각
- **차이(Gap)** = 계획 − 실적 → `< warn_gap` 정상 / `≥ warn_gap` 주의 / `≥ delay_gap` 지연
- 보조 지표: SPI = 실적/계획 (참고용, 계획 진행도 5% 미만이면 표시 생략)
- **일정 편차(일)**: 현재 실적에 계획상 도달했어야 하는 날짜와 기준일의 차이 (Earned Schedule 방식, +늦음/−앞섬) → "P03 약 41일 지연"처럼 표시
- **주차별 추이**: 보고 주차마다 그 시점까지의 보고만으로 다시 계산한 계획/실적 진행도 (대시보드 추이 차트용)

### 6.5 포화도 계산 (`saturation.py`)
- 인원별·월별 `투입계획` M/M 합계 → 여유 / 적정 / 과부하 등급
- 기준월(12월) 및 향후 3개월 과부하·여유 예상 인원 목록 산출 (사전 감지, 기준월부터 연속 개월 수 포함)
- 직무별 월간 가용 M/M(Σ max(0, 1.0 − 개인 합계))과 초과 M/M → HR 재배치·BU 추가 수주 여력 판단 근거

### 6.6 파이프라인 (`core/pipeline.py`)
- `python -m core.pipeline [--mode rule_only|hybrid|llm_only] [--base-date YYYY-MM-DD]`
- 산출물: `data/processed/pipeline_result.json`(대시보드 입력), `task_metrics.csv`, `project_metrics.csv`, `saturation.csv`(엑셀에서 바로 열람 가능)

---

## 7. 직무 페르소나 시스템

### 7.1 동작 규칙
- 실행 시 `personas/` 폴더를 스캔하여 **존재하는 `*.md`만** 활성 페르소나로 등록
- 파일 추가/삭제만으로 페르소나 확장·축소 (코드 수정 없음) → 타 부서 확산 시나리오
- 대시보드 "데이터 업로드" 페이지에서 md 파일 업로드/삭제 가능

### 7.2 페르소나 md 형식
```markdown
---
name: HR 인사 담당자
id: HR
focus: [saturation, allocation, report_missing]   # 규칙 모드에서 사용할 지표
output: [인력 배분 인사이트, 차주 액션 플랜]
---
# 역할
당신은 SW 회사의 HR 인사 담당자입니다. 인력 과부하/저투입을 감지하고 …

# 판단 기준
- 2개월 연속 1.0 M/M 초과 인원은 재배치 우선 대상 …

# 출력 형식
1. 핵심 요약 (3줄)  2. 리스크 인원  3. 차주 액션 플랜 (담당/기한)
```

### 7.3 기본 제공 페르소나 3종
| 파일 | 관점 | 주요 출력 |
|---|---|---|
| `HR.md` | 인력 포화도·재배치·보고 누락 | 과부하/여유 인원, 재배치 제안, 면담 필요 인원 |
| `PM.md` | 일정·지연·리스크 | 지연 태스크, 크리티컬 이슈, 차주 우선순위 |
| `BU.md` | 영업·고객 납기 | 외부 고객 프로젝트 납기 리스크, 고객 커뮤니케이션 포인트, 추가 수주 여력(가용 M/M) |

### 7.4 실행 모드
- **LLM 모드**: **판단 모델**(`llm.models.reasoning`, 프로바이더 무관)에 페르소나 md 본문을 시스템 프롬프트로, §6의 계산 결과(JSON 요약)를 입력으로 넣어 인사이트 + 액션 플랜 생성. 페르소나 1개당 1회 호출(3종 기준 파이프라인 1회 실행에 3회), 입력 해시가 같으면 캐시 재사용
- **규칙 모드** (`llm.enabled: false` 또는 `persona_insights: false`): frontmatter의 `focus` 지표를 기반으로 **템플릿 문장 생성** (예: "김OO 님은 12월 1.25 M/M로 과부하입니다. P04 종료 인원 중 여유 인원(이OO, 0.5 M/M)으로 일부 이관을 검토하세요.")

---

## 8. 대시보드 화면 구성 (Streamlit)

| 페이지 | 주요 구성 |
|---|---|
| **1. 개요** | KPI 카드(진행 프로젝트 수 / 지연 프로젝트 수 / 과부하 인원 수 / 이번 주 보고 제출률), 프로젝트별 계획 vs 실적 진행도 막대, 처리 모드 표시 |
| **2. 프로젝트 간트** | 프로젝트 → 태스크 계층 간트(Plotly timeline), 실적 진행도 채움 표시, 기준일 세로선, 지연 태스크 빨간색 강조, 프로젝트 필터 |
| **3. 인력 간트·포화도** | ① 인력 단위 간트(인원별 프로젝트 투입 구간, 막대 라벨에 M/M) ② 인원×월 포화도 히트맵(여유/적정/과부하 3색) ③ 과부하·여유 인원 목록 |
| **4. 보고서 분석** | 업로드된 보고서 목록, 원문 ↔ 추출 결과 나란히 보기, 파서 종류(규칙/LLM)·신뢰도 표시(LLM 문서는 규칙 결과와 비교), 보고 제출 현황, 매칭 실패·충돌, 이슈 |
| **5. 페르소나 인사이트** | 활성 페르소나 탭(HR/PM/BU…), 각 탭에 요약·리스크·차주 액션 플랜, "재생성" 버튼 |
| **6. 데이터 업로드** | HR 엑셀/보고서(txt·pdf)/페르소나 md 업로드·삭제(업로드 시 형식 검사·규칙 파서 미리보기), "파이프라인 실행" 버튼, LLM on/off 토글(사이드바, 세션 한정 → "config.yaml에 저장"으로 반영), 목업 데이터 복원 |

---

## 9. 일정 (1주)

| 일차 | 작업 | 산출물 |
|---|---|---|
| **Day 1** | 프로젝트 골격, config, 데이터 모델 / 목업 데이터 생성기(엑셀 4시트 + 보고서 txt·pdf) | `generate_mock_data.py`, 목업 엑셀·보고서 |
| **Day 2** | 엑셀 로더, 보고서 로더(txt/pdf), 규칙기반 파서, 정규화·매칭 | 규칙 모드 end-to-end 추출 |
| **Day 3** | 진행도·포화도 계산, 파이프라인 CLI, 단위 테스트 | `data/processed/` 결과 |
| **Day 4** | Streamlit 대시보드 (개요·프로젝트 간트·인력 간트·포화도) | 규칙 모드로 동작하는 대시보드 |
| **Day 5** ✅ | LLM 프로바이더 추상화(Gemini 우선 구현 → OpenAI·Claude 어댑터), 역할별 모델 분리, 호출 제한·재시도·캐시, LLM 파서(hybrid/폴백), 페르소나 로더·엔진(LLM/규칙 모드), 인사이트 페이지 | LLM on/off 모두 동작 |
| **Day 6** ✅ | 업로드 페이지, 보고서 분석 페이지, UI 다듬기(세션 LLM 토글·입력 변경 감지), 데모 시나리오 리허설, README | 데모 가능한 목업 |
| **Day 7** ✅ | AI 어시스턴트(챗봇) 페이지: 질문 해석(LLM JSON / 규칙) → 조회 기능 11종 → 근거 기반 답변 + 차트·표, 후속 질문, `chat` 모델 역할 추가 | 자연어 질의 |
| (버퍼) | 이메일(.eml) 수집, 보고서 기반 실투입 M/M 추정 등 확장 항목 | — |

> **우선순위 원칙**: 규칙 모드만으로 Day 4까지 대시보드가 완성되도록 하여, LLM 연동이 늦어져도 데모가 가능하게 한다.

---

## 10. 데모 시나리오 (발표용)

1. 업로드 페이지에서 HR 엑셀 + 4주치 보고서 업로드 → 파이프라인 실행 (시연용 파일: `python -m scripts.generate_mock_data --out demo_upload`, 상세 순서는 README)
2. 개요: "P03 지연, 과부하 인원 2명" 즉시 확인
3. 프로젝트 간트: P03 지연 태스크 확인 → 인력 간트·포화도: 담당자가 P01과 겹쳐 1.25 M/M
4. 페르소나 인사이트: HR(재배치 제안) / PM(차주 우선순위) / BU(고객 납기 리스크)가 같은 데이터를 각자 관점으로 해석
5. `personas/BU.md` 삭제 → BU 탭 사라짐 / 새 md 추가 → 즉시 반영 (확장성 시연)
6. LLM off 전환 → 규칙기반으로도 동작 (토큰 0), 자유서술 보고서에서 정확도 차이 비교

---

## 11. 남은 가정 및 추후 확인 사항

아래는 기본값으로 진행하며, 변경이 필요하면 알려주세요.

- **충돌 해소 우선순위**: 같은 태스크에 개인/PM 보고가 다를 때 기본값은 개인 보고 우선 (`report_priority`로 변경 가능)
- **포화도 산정 근거**: 목업에서는 엑셀 `투입계획`(계획 M/M) 기준. 보고서 기반 "실투입" 추정은 확장 항목
- **인명·고객사명**: 모두 가상 데이터로 생성 (실존 인물/고객사 사용 안 함)
- **이메일 수집**: 이번 목업 범위는 txt/pdf. 메일 본문은 txt로 저장된 형태로 간주하고, `.eml` 파싱은 버퍼 일정에 진행
- **인증/권한**: 목업이므로 로그인·권한 관리는 제외
- **API 키**: `.env`의 `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` 중 config에서 선택한 프로바이더의 키만 필요. 없으면 해당 역할은 자동으로 규칙 모드
- **프로바이더 검증 범위**: 목업 기간에는 Gemini(기본)로 전 기능을 검증하고, OpenAI·Claude 어댑터는 키가 있을 때 파싱 1건·페르소나 1건 수준의 동작 확인만 진행
- **데이터 취급**: Gemini 무료 등급은 입력 데이터가 Google의 서비스 개선에 쓰일 수 있음. 목업은 전부 가상 데이터라 문제없지만, 실데이터에 적용할 때는 유료 등급 또는 사내 승인된 프로바이더 사용과 사내 정책 검토가 필요
