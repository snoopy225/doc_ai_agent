![Document AI Agent — HR & Project Analytics](docs/banner.svg)

<div align="center">

**어떤 업무가 늦어지고, 누구의 일정을 조정해야 할까요?**

HR 엑셀의 배치 계획과 업무 보고서의 실적을 작업별로 연결해 지연된 업무와 담당자의 월별 업무량을 함께 보여줍니다.

[![가상 데이터로 본 통합 현황 — 지연 프로젝트 1개, 12월 과부하 인원 2명](docs/overview.png)](docs/overview.png)

[빠른 시작](#빠른-시작) · [화면 구성](#화면-구성) · [폴더 구조](#폴더-구조)

</div>

## 41일 지연된 P03, 무엇부터 확인할까요?

보고서와 인력 배치표를 함께 보면 다음 회의에서 확인할 사항이 구체적으로 드러납니다.

| 확인할 항목 | 분석 결과 | 다음 조치 |
| --- | --- | --- |
| 어떤 작업이 늦었나? | 상담 라우팅 개발은 계획 45%에 실적 0% | PM이 담당자와 착수 조건 및 일정을 확인 |
| 담당자에게 여력이 있나? | 담당자 이서연의 12월 전체 배치 계획은 1.25 M/M으로 한 달 기준 용량의 125% | HR이 다른 프로젝트와 겹치는 배정을 검토 |

### 프로젝트 상세 · 주차별 진행도와 담당 업무

[![P03 진행 추이와 작업별 계획 대비 실적](docs/gantt.png)](docs/gantt.png)

### HR은 P03의 인력 과부하를 어떻게 조정할까요?

페르소나 인사이트는 같은 분석 결과를 **인사(HR) · 프로젝트 관리(PM) · 영업(BU)** 관점에서 보여줍니다. 아래 이미지를 누르면 원본을 볼 수 있습니다.

| 인력 포화도 · 월별 투입량과 과부하 | 페르소나 인사이트 · HR의 업무 조정 제안 |
| :---: | :---: |
| [![12월 투입량이 1.25 M/M인 두 사람을 빨간색으로 표시한 히트맵](docs/capacity.png)](docs/capacity.png) | [![HR 탭의 핵심 요약과 다음 주 업무 조정 계획](docs/persona-hr.png)](docs/persona-hr.png) |
| 12월에 **2명**의 배정량이 각각 **1.25 M/M**입니다. | P03 업무 중 **0.25 M/M**을 같은 직무의 다른 담당자에게 넘기는 방안을 제안합니다. |

### AI 어시스턴트 · “그 프로젝트 인원은 어떻게 배정돼 있어?”

먼저 **“P03 상황 요약해줘”**라고 물은 뒤 프로젝트 코드 없이 질문을 이어갑니다. 어시스턴트는 ‘그 프로젝트’를 P03으로 이해하고, 투입 인원 10명 중 다른 프로젝트와 배정이 겹쳐 과부하인 두 사람을 짚어 줍니다.

[![P03 진행도 차트와 인력 배정 후속 질문에 대한 실제 답변](docs/chat-preview.png)](docs/assistant-chat.png)

[인력 배치 간트 차트까지 보기](docs/assistant-chat.png)

## 빠른 시작

Windows PowerShell에서 아래 명령을 실행하세요. 이미 저장소를 열었다면 `python -m venv` 줄부터 시작하세요.

```powershell
git clone https://github.com/snoopy225/doc_ai_agent.git
cd doc_ai_agent
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

새로 설치한 환경에서 가상 데이터를 생성하고 규칙 기반으로 분석합니다. 기존에 `data/raw/`에 업무 자료를 넣었다면 데이터 생성 단계는 건너뛰세요.

```powershell
.\.venv\Scripts\python -m scripts.generate_mock_data
.\.venv\Scripts\python -m core.pipeline --mode rule_only
.\.venv\Scripts\python -m streamlit run app.py
```

**AI 어시스턴트**에서 **P03 간트차트 보여줘**를 입력하세요. **보고서 분석** 화면에서는 추출한 값과 원문을 나란히 비교할 수 있습니다.

<details>
<summary><strong>LLM 연결과 추가 실행 옵션</strong></summary>

기본 하이브리드 모드에서는 규칙으로 해석하기 어려운 보고서만 LLM으로 다시 읽습니다. [config.yaml](config.yaml)에서 Gemini(기본), OpenAI, Claude 중 하나를 선택하고 파싱용 모델과 판단용 모델을 각각 지정할 수 있습니다.

`.env`가 없다면 [예시 파일](.env.example)을 복사한 뒤 사용할 서비스의 키만 입력하세요. 아래 명령은 가상환경을 활성화한 상태에서 실행합니다.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\Activate.ps1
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

</details>

---

## 화면 구성

| 페이지 | 내용 |
|---|---|
| 💬 AI 어시스턴트 (첫 화면) | 자연어 질문 → 답변 + 간트·투입·포화도 차트/표. 후속 질문("그 프로젝트 인원은?") 지원, LLM이 꺼져 있으면 키워드 해석 + 템플릿 답변 |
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
| `llm.models.chat` | AI 어시스턴트 모델: 질문당 최대 2회(질문 해석 + 답변) → 한도 넉넉한 경량 모델 |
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

## AI 어시스턴트 동작 방식

질문과 앞선 대화에서 조회 대상을 파악한 뒤, [조회 모듈](core/chat/tools.py)이 미리 계산한 수치와 차트를 가져옵니다. LLM은 질문 해석과 답변 작성에 사용하며, 꺼져 있거나 호출에 실패하면 키워드 매칭과 답변 템플릿을 사용합니다.

## 주간보고 제출 대상

매주 제출 대상과 실제 제출자를 대조해 한 번도 보고하지 않은 사람도 찾습니다. HR 엑셀에 `보고대상` 시트가 있으면 지정된 대상과 기간을 따릅니다. 없으면 개인은 해당 월의 투입 계획, PM은 프로젝트 진행 기간을 기준으로 정합니다. 대상 외 보고는 제출률에서 제외합니다.

## 페르소나 추가·삭제

[QA 샘플](samples/personas/QA.md)처럼 직무별 마크다운 파일을 [personas/](personas/)에 추가하면 새 탭이 생기고, 삭제하면 사라집니다. **데이터 업로드** 화면에서도 관리할 수 있습니다.

`focus`로 분석할 지표를, `output`으로 원하는 결과를 지정합니다. LLM 없이도 선택한 지표에 따라 핵심 요약과 리스크, 다음 주 실행 계획을 생성합니다.

## 폴더 구조

```
doc_ai_agent/
├─ app.py                 Streamlit 엔트리 (페이지 등록 + 사이드바)
├─ config.yaml            전역 설정        ├─ .env  API 키 (git 제외)
├─ views/                 페이지 7개 (chat = AI 어시스턴트)
├─ dashboard/             공통 로딩·사이드바(common), 차트(charts), 색(style)
├─ core/
│  ├─ ingest/             HR 엑셀 / 보고서(txt·pdf) 로더
│  ├─ parse/              규칙 파서 · LLM 파서 · 라우터(hybrid) · 퍼지 매처 · 프롬프트
│  ├─ llm/                프로바이더 어댑터(Gemini·OpenAI·Claude) · 호출 제한 · 캐시 · 대체 모델
│  ├─ normalize.py        태스크별 최신 실적 확정, 개인/PM 보고 충돌 해소, 제출 현황
│  ├─ metrics/            진행도(계획 vs 실적, 일정 편차) · 포화도
│  ├─ persona/            페르소나 로더 · 인사이트 엔진(LLM/규칙)
│  ├─ chat/               AI 어시스턴트: 대상 추출(entities) · 조회 기능(tools) · 해석·답변(agent)
│  └─ pipeline.py         ① 수집 → ② 파싱 → ③ 정규화 → ④ 지표 → ⑤ 인사이트 (CLI)
├─ personas/              ★ 여기의 md만 활성 페르소나
├─ samples/personas/      추가용 샘플 (QA.md)
├─ scripts/               목업 생성기, 파서 평가
├─ data/raw/              입력 (hr/, reports/)  ·  data/processed/  결과·캐시·사용량
└─ tests/
```
