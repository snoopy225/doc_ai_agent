# 도큐먼트 AI × 직무 페르소나 — HR·프로젝트 통합 대시보드 (목업)

HR 엑셀(인력·프로젝트·WBS·M/M 투입계획)과 주간·일일·PM 보고서(txt/pdf)를 읽어
**프로젝트 진행도(계획 대비 실적)**, **인력 포화도**, **간트 차트**를 만들고,
`personas/` 폴더의 md 파일마다 **직무 관점(HR·PM·BU …)의 인사이트와 차주 액션 플랜**을 생성합니다.

- 보고서 파싱은 **규칙 파서 + LLM 하이브리드**입니다. 규칙 파서가 자신 없는 문서만 LLM으로 다시 읽습니다.
- LLM을 꺼도(`rule_only`) 모든 화면이 동작합니다 (토큰 0).
- LLM은 Gemini(기본)·OpenAI·Claude 중 `config.yaml`로 고르며, 파싱용 모델과 판단용 모델을 따로 지정합니다.
- 데이터는 전부 가상 목업입니다 (인력 18명, 프로젝트 6개, 보고서 33개, 기준일 2026-12-04).

---

## 빠른 시작 (Windows PowerShell)

```powershell
cd doc_ai_agent
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

copy .env.example .env          # 쓸 프로바이더의 키만 채움 (없으면 규칙기반으로 동작)

.venv\Scripts\python -m scripts.generate_mock_data      # 목업 HR 엑셀 + 보고서 생성 (data/raw/)
.venv\Scripts\python -m core.pipeline                   # 분석 실행 → data/processed/
.venv\Scripts\streamlit run app.py                      # 대시보드 (http://localhost:8501)
```

| 명령 | 설명 |
|---|---|
| `python -m core.pipeline --mode rule_only` | LLM 없이 규칙기반만 (토큰 0) |
| `python -m core.pipeline --mode llm_only` | 모든 문서를 LLM으로 파싱 |
| `python -m core.pipeline --no-insights` | 페르소나 인사이트 생략 (판단 모델 호출 0) |
| `python -m core.pipeline --base-date 2026-11-27` | 기준일 변경 |
| `python scripts\eval_parser.py --mode hybrid` | 목업 정답 대비 파서 정확도 |
| `python -m scripts.generate_mock_data --out demo_upload` | 업로드 시연용 파일만 별도 폴더에 생성 |
| `python -m pytest -q` | 테스트 (먼저 파이프라인을 한 번 실행해야 대시보드 테스트가 돎) |

---

## 화면 구성

| 페이지 | 내용 |
|---|---|
| 🏠 개요 | KPI(진행·지연 프로젝트, 평균 진행도, 과부하 인원, 보고 제출률), 계획 vs 실적 막대, 주요 알림 |
| 📅 프로젝트 간트 | 프로젝트 → 태스크 간트, 실적 채움, 기준일선, 지연 강조, 주차별 진행도 추이 |
| 👥 인력 간트·포화도 | 인원별 투입 구간(M/M), 인원×월 포화도 히트맵, 과부하·여유 인원 |
| 📄 보고서 분석 | 문서별 **원문 ↔ 추출 결과**, 파서(규칙/LLM)·신뢰도, LLM 문서는 규칙 결과와 비교, 보고 제출 현황, 매칭 실패·충돌, 이슈 |
| 🧭 페르소나 인사이트 | 페르소나 md마다 탭: 핵심 요약 · 리스크 · 차주 액션 플랜, LLM/규칙 템플릿 재생성 |
| 📤 데이터 업로드 | HR 엑셀·보고서·페르소나 md 업로드/삭제(업로드 즉시 형식 검사·미리보기), 파이프라인 실행, LLM 설정 저장, 목업 복원 |

**사이드바**에서 기준일, **LLM 사용 토글**, 처리 모드를 바꾸고 파이프라인을 실행합니다.
이 설정은 브라우저 세션에만 적용되므로 페이지를 새로고침하면 `config.yaml` 값으로 돌아갑니다.
계속 쓰려면 업로드 페이지의 **config.yaml에 저장** 버튼을 누릅니다.
분석 이후 입력 파일이 바뀌면 사이드바에 "다시 실행" 안내가 뜹니다.
사이드바 아래쪽에는 모델별 **오늘 LLM 사용량 / 일일 한도**가 표시됩니다.

---

## 설정 (`config.yaml`)

| 항목 | 의미 |
|---|---|
| `llm.enabled` | `false`면 규칙기반만 사용 |
| `llm.mode` | `rule_only` / `hybrid`(규칙 신뢰도 < `hybrid_confidence_threshold`인 문서만 LLM) / `llm_only` |
| `llm.models.parsing` | 문서 파싱 모델: 호출이 많으므로 경량 모델 |
| `llm.models.reasoning` | 페르소나 판단 모델: 호출이 적으므로 추론 성능 우선 |
| `llm.fallback_chain` | 1순위 모델이 과부하·한도 초과일 때 순서대로 시도할 대체 모델. 모두 실패하면 규칙기반 |
| `rpm` / `rpd` | 모델별 분당·일일 호출 한도. 로컬에서 세어 초과 전에 대체 모델로 넘어감 |
| `saturation.low/high` | 포화도 기준 (월 M/M `< 0.75` 여유 / `0.75~1.0` 적정 / `> 1.0` 과부하) |
| `progress.warn_gap/delay_gap` | 계획-실적 차이 10%p 주의 / 20%p 지연 |
| `progress.report_priority` | 같은 날 개인·PM 보고가 다를 때 우선순위 (`personal` / `pm` / `latest`) |

다른 회사 모델로 바꿀 때는 `provider`와 `name`만 고치면 됩니다. 예: `reasoning: { provider: anthropic, name: claude-sonnet-5-5, rpm: null, rpd: null }`.
키는 `.env`의 `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`에 넣습니다.
역할에 맞는 키가 없으면 그 역할만 규칙기반으로 동작합니다.

LLM 응답은 `data/processed/llm_cache/`에 캐시됩니다. 같은 입력을 다시 실행하면 호출하지 않습니다.

---

## 페르소나 추가·삭제

`personas/`에 md 파일을 넣으면 인사이트 탭이 생기고, 지우면 사라집니다 (코드 수정 없음).
업로드 페이지에서도 할 수 있으며, 샘플 `samples/personas/QA.md`가 있습니다.

```markdown
---
name: QA 품질 담당자          # 탭 이름
id: QA                        # 고유 id (생략 시 파일명)
icon: 🧪
order: 4                      # 탭 순서
owner: QA팀                   # 규칙 모드 액션 플랜의 기본 담당자
focus: [schedule, issues, report_missing]   # 입력으로 쓸 지표 묶음
output: [품질 리스크, 테스트 준비 상태, 차주 검증 계획]
---
# 역할 / # 판단 기준 / # 출력 형식      ← LLM 모드의 시스템 프롬프트
```

`focus` 키: `saturation` 포화도 · `allocation` 재배치 후보 · `report_missing` 보고 누락 · `schedule` 일정·지연 ·
`issues` 이슈·요청 · `conflicts` 보고 충돌 · `delivery` 외부 고객 납기 · `capacity` 직무별 가용 M/M

LLM이 꺼져 있거나 실패하면 `focus`를 기준으로 **규칙 템플릿**이 같은 형식(요약·리스크·액션 플랜)을 만듭니다.

---

## 데모 시나리오

| # | 화면 | 보여 줄 것 |
|---|---|---|
| 1 | 📤 데이터 업로드 | 보고서 전체 삭제 → `demo_upload/`의 HR 엑셀·보고서 업로드. 미리보기에서 유형·작성자·규칙 신뢰도와 "hybrid면 LLM 재처리" 표시 확인 → 저장 → 파이프라인 실행 |
| 2 | 🏠 개요 | P03 지연(약 41일), 12월 과부하 2명(이서연·장하은) |
| 3 | 📅 → 👥 | P03 지연 태스크 담당 이서연이 P01 마감과 겹쳐 12월 1.25 M/M |
| 4 | 📄 보고서 분석 | 자유서술 보고(최지우 주간보고)를 LLM이 다시 읽은 결과, 규칙 결과와 비교, 미제출 1건(서유나 11/20 주) |
| 5 | 🧭 인사이트 | HR(재배치: 이서연→강서윤) / PM(P03 만회) / BU(고객 납기 커뮤니케이션)가 같은 데이터를 각자 해석 |
| 6 | 📤 → 🧭 | BU.md 삭제 → BU 탭 사라짐 / 샘플 QA.md 추가 → QA 탭 생기고 "생성" |
| 7 | 사이드바 | LLM 사용 끄기 → 파이프라인 실행 → 보고서 분석의 LLM 처리 문서 0개, 인사이트는 규칙 템플릿 (토큰 0) |

**리허설 팁**
- 발표 당일 아침에 `python -m core.pipeline`을 한 번 돌려 LLM 결과를 캐시해 둡니다. 시연 중 재실행은 캐시를 쓰므로 빠르고 한도를 쓰지 않습니다.
- 인사이트 페이지의 **재생성** 버튼은 캐시를 무시하고 판단 모델을 새로 호출합니다.
- 6번 시연 뒤에는 BU.md를 다시 올리고(업로드 페이지의 "받기"로 미리 내려받아 두기) QA.md를 삭제해 원래 상태로 돌립니다.
- 데이터가 꼬이면 업로드 페이지 맨 아래 **목업 데이터 복원**을 누릅니다.

---

## 폴더 구조

```
doc_ai_agent/
├─ app.py                 Streamlit 엔트리 (페이지 등록 + 사이드바)
├─ config.yaml            전역 설정        ├─ .env  API 키 (git 제외)
├─ views/                 페이지 6개
├─ dashboard/             공통 로딩·사이드바(common), 차트(charts), 색(style)
├─ core/
│  ├─ ingest/             HR 엑셀 / 보고서(txt·pdf) 로더
│  ├─ parse/              규칙 파서 · LLM 파서 · 라우터(hybrid) · 퍼지 매처 · 프롬프트
│  ├─ llm/                프로바이더 어댑터(Gemini·OpenAI·Claude) · 호출 제한 · 캐시 · 대체 모델
│  ├─ normalize.py        태스크별 최신 실적 확정, 개인/PM 보고 충돌 해소, 제출 현황
│  ├─ metrics/            진행도(계획 vs 실적, 일정 편차) · 포화도
│  ├─ persona/            페르소나 로더 · 인사이트 엔진(LLM/규칙)
│  └─ pipeline.py         ① 수집 → ② 파싱 → ③ 정규화 → ④ 지표 → ⑤ 인사이트 (CLI)
├─ personas/              ★ 여기의 md만 활성 페르소나
├─ samples/personas/      추가용 샘플 (QA.md)
├─ scripts/               목업 생성기, 파서 평가
├─ data/raw/              입력 (hr/, reports/)  ·  data/processed/  결과·캐시·사용량
└─ tests/
```

---

## 알려진 제약

- **Gemini 무료 등급**은 한도가 작고(판단 모델 하루 20회), 과부하(503)일 때도 실패한 시도가 한도에 차감됩니다.
  1순위 모델이 실패하면 `fallback_chain`(기본: flash-lite)으로 넘어가고, 그것도 실패하면 규칙 템플릿을 씁니다.
  어떤 모델로 만들었는지는 인사이트 탭 상단에 표시됩니다.
- 무료 등급은 입력이 Google 서비스 개선에 쓰일 수 있습니다. 실데이터에는 유료 등급이나 사내 승인된 프로바이더를 사용해야 합니다.
- 스캔 이미지 PDF(텍스트 없음)는 읽지 못합니다 (OCR 미지원). 업로드할 때 오류로 표시됩니다.
- 포화도는 엑셀의 **계획 M/M** 기준입니다. 보고서 기반 실투입 추정은 확장 항목입니다.
- 로그인·권한 관리는 없습니다 (목업).
