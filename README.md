# ai-gitgen — 내가 고친 코드 설명을 AI가 대신 써주는 도우미

Git 변경 사항(`git status`, `git diff`)을 모아 AI API에 보내고, **커밋 메시지**와 **Pull Request 제목/본문 초안**을 터미널에 출력하는 Python CLI 도구입니다.

- 외부 라이브러리 없이 **Python 표준 라이브러리만** 사용합니다 (AI API도 `urllib`로 REST 호출).
- 지원 AI: **Anthropic Claude / OpenAI GPT / Google Gemini** (API Key 형식으로 자동 판별)
- 생성 결과를 **길이·형식 규칙으로 검증하고 자동으로 다듬습니다** (커밋 제목 50자 권장/72자 최대, PR 제목 80자, Why/What/How to Test 섹션).
- **safe-mode(기본 ON)**: API Key·이메일·전화번호 등을 가리고, 보낼 diff를 최대 10개 파일 / 200줄로 제한합니다.
- 1회 실행에 **AI API는 1회 호출**(일시 오류일 때만 1회 재시도, 최대 2회)하며 호출 횟수를 로그로 보여 줍니다.

> 생성된 커밋/PR 문구는 **정답이 아닌 초안**입니다. 사실 오류·누락·표현 편향(과장 등)이 있을 수 있으니 반드시 diff와 대조해 검토한 뒤 적용하세요. ([9-6](#9-6-ai-초안을-사람이-검토해야-하는-이유) 참고)
> 이 도구는 초안 텍스트 출력까지만 하며, `git commit`·`git push`·GitHub PR 생성은 하지 않습니다.

---

## 목차
1. [설치 방법](#1-설치-방법)
2. [환경변수(API Key) 설정 방법](#2-환경변수api-key-설정-방법)
3. [실행 방법과 명령 사용 예시](#3-실행-방법과-명령-사용-예시)
4. [출력 예시](#4-출력-예시)
5. [CLI 옵션 전체 목록](#5-cli-옵션-전체-목록)
6. [민감정보 대응 (safe-mode)](#6-민감정보-대응-safe-mode)
7. [비용과 요청 횟수 제한, 권장 사용법](#7-비용과-요청-횟수-제한-권장-사용법)
8. [팀 컨벤션 커스터마이징](#8-팀-컨벤션-커스터마이징)
9. [동작 원리 (구현 설명)](#9-동작-원리-구현-설명)
10. [프로젝트 구조와 테스트](#10-프로젝트-구조와-테스트)
11. [문제 해결](#11-문제-해결)

---

## 1. 설치 방법

**필요 환경**: Python 3.10 이상, Git, 인터넷 연결, AI API Key 1개

```bash
# 1) 버전 확인
python3 --version     # Python 3.10 이상인지 확인 (Windows는 python --version)
git --version

# 2) 저장소 내려받기
git clone https://github.com/yj-min-i/codyssey-B3-2.git
cd codyssey-B3-2

# 3) 설치 확인 (외부 패키지 설치는 필요 없음)
python3 main.py --help
```

## 2. 환경변수(API Key) 설정 방법

API Key는 **코드에 적지 않고 환경변수 `AI_API_KEY`로만** 전달합니다.

| 제공자 | Key 발급 위치 | Key 모양 | 기본 모델 |
|---|---|---|---|
| Anthropic | console.anthropic.com → API Keys | `sk-ant-...` | `claude-haiku-4-5` |
| OpenAI | platform.openai.com → API keys | `sk-...` / `sk-proj-...` | `gpt-4.1-mini` |
| Google Gemini | aistudio.google.com → Get API key | `AIza...` | `gemini-3.5-flash-lite` |

```bash
# macOS / Linux (현재 터미널 창에서만 유효)
export AI_API_KEY="YOUR_KEY"

# Windows PowerShell
$env:AI_API_KEY="YOUR_KEY"

# 설정 확인 (값 전체를 화면에 띄우지 않도록 앞 6글자만 확인)
echo ${AI_API_KEY:0:6}
```

선택 환경변수:

| 변수 | 설명 | 예 |
|---|---|---|
| `AI_PROVIDER` | Key 모양으로 판별이 안 될 때 제공자 지정 | `anthropic` / `openai` / `gemini` |
| `AI_MODEL` | 기본 모델 대신 사용할 모델 | `claude-sonnet-4-5` |
| `AI_BASE_URL` | 교육기관·회사가 제공한 **게이트웨이(중계 서버) 주소**. 그곳에서 발급한 Key(예: `sk-cody-...`)는 AI 회사 공식 서버가 아니라 이 주소로 보내야 함 | `https://안내받은-주소/v1` |

> **게이트웨이 Key를 쓰는 경우**: 코디세이처럼 기관이 발급한 Key는 AI 회사 공식 서버에서 `HTTP 401`(잘못된 Key)이 납니다. Key와 함께 안내받은 API 주소를 `AI_BASE_URL`에 넣으세요. `sk-cody-`로 시작하는 Key인데 주소가 없으면 도구가 실행 전에 안내 메시지를 출력합니다.

터미널을 열 때마다 자동 설정하려면 `~/.zshrc`(macOS) 끝에 `export AI_API_KEY="..."` 한 줄을 추가합니다.
**`.env` 파일이나 `~/.zshrc`를 GitHub에 올리지 않도록 주의하세요** (`.gitignore`에 `.env`가 포함되어 있습니다).

> 모델 이름은 제공자 사정에 따라 바뀔 수 있습니다. `HTTP 404` 오류가 나면 각 제공자 문서에서 현재 모델 이름을 확인해 `--model`로 지정하세요.

## 3. 실행 방법과 명령 사용 예시

**반드시 Git이 초기화된 프로젝트의 루트 폴더(`.git`이 있는 곳)에서 실행합니다.**

```bash
# 커밋 메시지 만들기 (git add 한 변경 = 실제로 커밋될 내용을 기준으로 생성)
git add .
python3 main.py commit

# 제목 1줄만 (본문 없이)
python3 main.py commit --no-body

# PR 제목/본문 만들기 (feature 브랜치에서 실행하면 main과 비교)
python3 main.py pr
python3 main.py pr --base develop          # 비교 기준 브랜치 직접 지정

# 파라미터 바꾸기
python3 main.py commit --model claude-sonnet-4-5 --temperature 0.2 --max-tokens 600

# 결과를 파일로 저장해서 바로 커밋에 사용
python3 main.py commit --save .gitgen_commit.txt
git commit -F .gitgen_commit.txt

# API 호출 없이 AI에게 보낼 프롬프트만 확인 (Key 불필요, 비용 0)
python3 main.py commit --dry-run

# 다른 저장소에 적용: 그 저장소 루트로 이동한 뒤 이 도구의 main.py 경로로 실행
cd ~/codyssey-B2-1
python3 ~/codyssey-B3-2/main.py commit
```

어떤 변경을 기준으로 생성하나요?

| 명령 | 상황 | 사용하는 diff |
|---|---|---|
| `commit` | `git add` 한 파일이 있음 | `git diff --cached` (커밋될 내용) |
| `commit` | `git add` 한 파일이 없음 | `git diff` (작업 트리, 경고 출력) |
| `pr` | `--base X` 지정 | `git diff X...HEAD` |
| `pr` | feature 브랜치에서 실행 | `git diff main...HEAD` (없으면 `master`) |
| `pr` | 그 외 | `git diff HEAD` (커밋 전 변경) |

## 4. 출력 예시

> 아래는 실제 실행 화면 예시입니다. AI가 만드는 문구는 실행할 때마다 달라질 수 있습니다.

### 커밋 메시지 생성 — `python3 main.py commit`

```text
[INFO] 현재 브랜치: main
[INFO] Git status 수집 완료: 17개 파일 변경 감지 (staged 3, unstaged 0, untracked 14)
[INFO] Git diff 수집 완료: 65줄 (기준: staged (git diff --cached))
[SAFE] safe-mode ON: 마스킹 0건(없음), 제외 파일 0개, 전송 3/3개 파일, 65/65줄
[INFO] AI API 요청 중... (provider=openai, model=gpt-5.4-mini, temperature=0.3, max_tokens=800, base_url=https://copa.codyssey.kr/v1)
[INFO] AI API 호출 횟수: 1회 (최대 2회)
[DONE] 커밋 메시지 생성 완료

==================== Commit Message ====================
chore: 기본 패키지와 예외 구조 추가

- gitgen/__init__.py, gitgen/errors.py에 패키지 버전과 공통 예외 클래스를 추가
- AI API 오류에 상태 코드, 재시도 가능 여부, 파라미터 오류 여부를 담도록 구성
- .gitignore에 Python, 환경변수, 편집기 산출물 제외 규칙을 추가
========================================================

---- 형식 검증 결과 ----
[CHECK] 커밋 제목 1줄, 23자 (권장 50자 이내 / 최대 72자) ✔
[CHECK] 제목 형식 'type(scope): 요약' (type: feat, fix, docs, refactor, test, chore, style) ✔
[CHECK] 본문 불릿 3개 (변경 파일/핵심 변경 포함) ✔
[INFO] 결과를 파일로 저장했습니다: .gitgen_commit.txt

[NOTE] AI가 만든 초안입니다. 내용이 실제 변경과 맞는지 검토한 뒤 적용하세요.
[TIP] 적용 방법: git add <파일> → git commit -F .gitgen_commit.txt
```

### PR 제목/본문 생성 — `python3 main.py pr`

```text
[INFO] 현재 브랜치: feature/commit-pr-generator
[INFO] Git status 수집 완료: 7개 파일 변경 감지 (staged 0, unstaged 0, untracked 7)
[INFO] Git diff 수집 완료: 1036줄 (기준: main...HEAD (git diff main...HEAD))
[SAFE] safe-mode ON: 마스킹 4건(secret_assignment 4), 제외 파일 0개, 전송 4/4개 파일, 200/1036줄, 일부 잘림
[INFO] AI API 요청 중... (provider=openai, model=gpt-5.4-mini, temperature=0.3, max_tokens=800, base_url=https://copa.codyssey.kr/v1)
[INFO] AI API 호출 횟수: 1회 (최대 2회)
[DONE] PR 초안 생성 완료

======================= PR Title =======================
feat: AI 커밋·PR 생성기와 안전한 diff 처리 추가
========================================================

======================= PR Body ========================
## Why
- 변경 내용으로 미루어 볼 때, AI를 이용해 커밋 메시지와 PR 초안을 생성하는 기능을 새로 제공하기 위해 필요한 변경으로 보입니다.
- 외부 API로 보내기 전에 민감정보를 가리고 전송량을 제한하는 안전장치가 필요했던 것으로 보입니다.
- 팀별 규칙을 반영해 출력 형식과 검증 기준을 조정할 수 있도록 설정 로딩이 추가된 것으로 보입니다.

## What
- main.py에 CLI 진입점을 추가해 commit/pr 명령, AI 제공자 옵션, 출력/검증 흐름을 한 번에 실행할 수 있게 했습니다.
- gitgen/convention.py에서 .ai-gitgen.yml 설정을 읽는 Convention 모델과 간단한 YAML 파서를 구현해 언어, 커밋 타입, PR 섹션, 체크리스트 등을 구성할 수 있게 했습니다.
- gitgen/formatter.py에서 AI 응답을 해석한 뒤 제목/본문 길이와 형식을 검사하고, 필요 시 자동 수정한 결과를 터미널 출력용 텍스트로 정리하도록 했습니다.
- gitgen/safety.py에서 diff 전송 전 민감정보 마스킹, 파일 제외, 줄 수/파일 수 제한을 적용하는 safe-mode 처리를 추가했습니다.

## How to Test
- 프로젝트 루트에서 `python main.py --help`를 실행해 commit/pr 하위 명령과 공통 옵션이 노출되는지 확인합니다.
- `python main.py commit` 또는 `python main.py pr`를 실행해 Git 변경사항을 바탕으로 결과가 생성되는지 확인합니다.
- `.ai-gitgen.yml`을 임시로 작성한 뒤 다시 실행해 설정값이 반영되는지 확인합니다.
- 민감정보가 포함된 예시 diff를 대상으로 실행해 `[MASKED:...]` 형태로 가려지고 제외 규칙이 적용되는지 확인합니다.
========================================================

---- 형식 검증 결과 ----
[CHECK] PR 제목 1줄, 34자 (최대 80자) ✔
[CHECK] ## Why 섹션 불릿 3개 ✔
[CHECK] ## What 섹션 불릿 4개 ✔
[CHECK] ## How to Test 섹션 불릿 4개 ✔
[INFO] 결과를 파일로 저장했습니다: .gitgen_pr.txt

[NOTE] AI가 만든 초안입니다. 내용이 실제 변경과 맞는지 검토한 뒤 적용하세요.
```

### API Key가 없을 때

```text
[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.
## 예) export AI_API_KEY="YOUR_KEY"
##     (Windows PowerShell) $env:AI_API_KEY="YOUR_KEY"
##     API Key 없이 프롬프트만 확인하려면 --dry-run 옵션을 사용하세요.
```

### 변경 사항이 없을 때

```text
[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.
```

### API 호출이 실패했을 때 (원인 포함)

```text
[ERROR] AI API 호출 실패 — 인증 실패(HTTP 401): API Key가 올바른지, 사용 권한/결제 상태가 정상인지 확인하세요.
        서버 응답: invalid x-api-key
[INFO] AI API 호출 횟수: 1회
```

| 상황 | 출력되는 원인 | 재시도 |
|---|---|---|
| Key 오류 (401/403) | 인증 실패 | 안 함 |
| 모델 이름 오류 (404) | 모델 또는 주소를 찾을 수 없음 | 안 함 |
| 한도 초과 (429) | 요청 한도 초과 | 안 함 |
| 서버 오류 (5xx), 시간 초과 | AI 서버 오류 / 요청 시간 초과 | 2초 후 1회 |
| 모델이 temperature 미지원 (400) | 경고 후 temperature 없이 | 1회 |
| 인터넷 끊김 | 네트워크 오류 | 안 함 |

### temperature / max-tokens 실제 비교

같은 변경(예시 설정 파일 한 줄 추가, `git add` 상태)에 옵션만 바꿔 실행한 **실제 결과**입니다. 모델 `gpt-5.4-mini`, 실행일 2026-12-26.

```bash
python3 main.py commit --temperature 0     # 2번
python3 main.py commit --temperature 1.2   # 2번
python3 main.py pr --base HEAD~1 --max-tokens 800
python3 main.py pr --base HEAD~1 --max-tokens 100
```

#### temperature 0 vs 1.2 (각 2회)

**temperature 0 — 1회차**

```text
docs: 예제 설정 파일에 비교용 주석 추가

- examples/ai-gitgen.example.yml에 비교용 임시 변경 주석을 추가함
```

**temperature 0 — 2회차**

```text
docs: 예제 설정 파일에 비교용 주석 추가

- examples/ai-gitgen.example.yml에 비교용 임시 변경 주석을 추가함
```

**temperature 1.2 — 1회차**

```text
docs: 예제 설정 파일에 비교용 주석 추가

- examples/ai-gitgen.example.yml에 비교용 임시 변경 주석을 추가함
- 설정 예제의 하단에 단일 주석 행만 보강함
```

**temperature 1.2 — 2회차**

```text
docs: 예제 설정 파일에 비교용 주석 추가

- examples/ai-gitgen.example.yml에 비교용 임시 변경 주석을 추가함
- 설정 예제의 하단에 단일 주석 행만 보강함
```

| 비교 | 두 결과 | 문자 유사도 |
|---|---|---|
| temperature 0, 1회차 vs 2회차 | 완전히 같음 | 100% |
| temperature 1.2, 1회차 vs 2회차 | 완전히 같음 | 100% |

> 문자 유사도는 Python `difflib`로 계산한 두 결과의 겹침 정도(100% = 같음)입니다. temperature가 높을수록 같은 입력에서도 표현이 달라지는 정도가 커지는 것이 기대 동작입니다.

#### max-tokens 800 vs 100 (PR 본문 기준)

커밋 메시지는 약 78자로 짧아서 `--max-tokens 100`으로도 잘리지 않았습니다(같은 결과, 잘림 경고 없음). 그래서 답이 긴 **PR 본문**으로 다시 측정했습니다. 같은 diff(마지막으로 병합한 PR의 변경, `--base HEAD~1`)에 max-tokens만 바꿔 실행한 실제 결과입니다. 실행일 2026-12-26.

```bash
python3 main.py pr --base HEAD~1 --max-tokens 800
python3 main.py pr --base HEAD~1 --max-tokens 100
```

**max-tokens 800**

```text
fix: max-tokens로 끊긴 AI 응답 복구 및 문서 보강

## Why
- 변경 내용으로 미루어 볼 때, max-tokens가 낮아져 AI 응답이 중간에 끊기는 경우에도 가능한 범위의 결과를 활용할 필요가 있었습니다.
- README의 파라미터 설명과 실제 비교 예시를 보강해 temperature와 max-tokens의 동작 차이를 더 명확히 전달하려는 목적이 있어 보입니다.

## What
- gitgen/formatter.py에서 `salvage_json()`을 추가해, JSON 응답이 완전히 닫히지 않아도 `title`과 목록형 필드의 읽을 수 있는 부분을 복구하도록 했습니다.
- `finalize_commit()`과 `finalize_pr()`가 `extract_json()` 실패 시 `salvage_json()`을 먼저 시도하고, 복구가 이뤄졌을 때는 끊긴 응답을 사용했다는 경고 체크를 남기도록 변경했습니다.
- `Check.render()`의 `[WARN] ` 태그를 `[WARN]`으로 정리해 경고 출력 형식을 통일했습니다.
- tests/test_units.py에 잘린 JSON 응답을 커밋/PR 각각에서 복구하는 단위 테스트를 추가했습니다.
- README.md에 temperature / max-tokens 실제 비교 섹션과 9-2 설명을 보강해, 옵션이 결과에 미치는 영향을 예시와 함께 설명했습니다.

## How to Test
- `python -m unittest tests.test_units`를 실행해 추가된 잘린 JSON 복구 테스트가 통과하는지 확인합니다.
- `python3 main.py commit --max-tokens 100`처럼 낮은 max-tokens 조건에서 실행해, 응답이 끊겨도 가능한 범위의 제목/본문이 생성되고 경고가 표시되는지 확인합니다.
- `python3 main.py pr --max-tokens 100`으로 실행해, PR 초안에서도 잘린 JSON이 부분 복구되는지 확인합니다.
```

**max-tokens 100**

```text
fix: max-tokens로 끊긴 AI 응답 복구 및 문서 보강

## Why
- 변경 내용으로 미루어 볼 때, max-tokens가 작아져 JSON 응답이 중간에 끊기는 경우에도 가능한 범위의 결과를 살려야 했습니다.

## What
- 변경 파일: README.md, gitgen/formatter.py, tests/test_units.py

## How to Test
- 변경된 기능을 로컬에서 실행해 기존 동작과 새 동작을 확인
```

```text
[WARN] 응답이 --max-tokens 한도에 걸려 잘렸을 수 있습니다. 필요하면 --max-tokens 값을 늘리세요.
[CHECK] AI 응답이 중간에 끊겨 읽을 수 있는 부분만 사용함 ✎ 자동 수정
[CHECK] ## What 섹션이 비어 있어 기본 불릿을 넣음 ✎ 자동 수정
[CHECK] ## How to Test 섹션이 비어 있어 기본 불릿을 넣음 ✎ 자동 수정
```

| 비교 | 잘림 경고 | AI가 직접 채운 섹션 | 비어서 기본 불릿으로 채운 섹션 |
|---|---|---|---|
| max-tokens 800 | 없음 | 3 / 3 | 0 |
| max-tokens 100 | 있음 | 1 / 3 | 2 |

> 한도가 작으면 응답이 중간에 끊기고, 도구는 `[WARN]`으로 알린 뒤 끊긴 응답에서 읽을 수 있는 부분(제목, 완성된 불릿)만 살리고 빈 섹션은 기본 불릿으로 채워 규칙(Why/What/How to Test 각 1개 이상)을 지킵니다(9-2 참고). 반대로 답이 한도보다 짧으면 max-tokens를 줄여도 결과가 달라지지 않습니다.

## 5. CLI 옵션 전체 목록

`python3 main.py commit --help` 로도 볼 수 있습니다.

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--provider` | 자동 판별 | `anthropic` / `openai` / `gemini` |
| `--model` | 제공자별 기본 모델 | 사용할 모델 이름 |
| `--base-url` | `AI_BASE_URL` 또는 공식 주소 | 게이트웨이(중계 서버) 주소 |
| `--temperature` | `0.3` | 무작위성. 낮을수록 같은 입력에 비슷한 결과 |
| `--max-tokens` | `800` | AI 응답 최대 길이(토큰) |
| `--max-calls` | `2` | 1회 실행당 최대 API 호출 (1 또는 2) |
| `--dry-run` | 꺼짐 | API를 호출하지 않고 보낼 프롬프트만 출력 |
| `--safe-mode` / `--no-safe-mode` | 켜짐 | 민감정보 마스킹 + 전송량 제한 |
| `--max-files` | `10` | safe-mode에서 보낼 최대 파일 수 |
| `--max-lines` | `200` | safe-mode에서 보낼 최대 diff 줄 수 |
| `--mask-pattern 이름=정규식` | - | 마스킹 규칙 추가 (여러 번 사용 가능) |
| `--convention PATH` | `.ai-gitgen.yml` 자동 | 팀 컨벤션 파일 지정 |
| `--no-convention` | 꺼짐 | 컨벤션 파일 무시 |
| `--save PATH` | - | 결과를 파일로도 저장 |
| `--no-body` (commit) | 꺼짐 | 커밋 제목 1줄만 생성 |
| `--base BRANCH` (pr) | 자동 | PR 비교 기준 브랜치 |

## 6. 민감정보 대응 (safe-mode)

`git diff`에는 실수로 넣은 API Key, 이메일, 개인정보가 섞일 수 있습니다. diff는 외부 AI 서버로 전송되므로, **safe-mode가 기본으로 켜져** 전송 전에 아래 정책을 적용합니다.

### safe-mode 정책 (숫자 기준)

| 구분 | 정책 | 기본값 | 바꾸는 방법 |
|---|---|---|---|
| (A) 마스킹 | 아래 패턴을 `[MASKED:종류]`로 치환 | 12종 + 비밀값 대입문 | `--mask-pattern`, 컨벤션 `safe_mode.mask_patterns` |
| (B) 파일 수 제한 | 파일 단위로 앞에서부터 전송 | **최대 10개 파일** | `--max-files`, `safe_mode.max_files` |
| (B) 줄 수 제한 | 전체 diff 줄 수 상한. 파일마다 고르게 나눠(작은 파일은 전부, 큰 파일은 남은 몫만큼) 한 파일이 예산을 독차지하지 않게 함. 넘는 부분은 생략 표시 | **최대 200줄** | `--max-lines`, `safe_mode.max_lines` |
| (C) 파일 제외 | 민감/잡음 파일은 diff 내용 자체를 보내지 않음 | `.env`, `*.pem`, `*.key`, `id_rsa*`, `*credentials*.json`, lock 파일 등 | `safe_mode.exclude_files` |
| 파일 이름 | 파일 경로에 든 이메일 등도 마스킹 | 켜짐 | - |

기본 마스킹 패턴: 개인키 블록(`-----BEGIN ... PRIVATE KEY-----`), Anthropic/OpenAI/Google/GitHub/AWS/Slack 키·토큰, JWT, 이메일, 주민등록번호, 카드번호, 휴대전화 번호, 그리고 `password = ...`, `api_key: ...`, `token=...` 같은 **비밀값 대입문의 값 부분**.

```bash
# 학번(20으로 시작하는 10자리)을 추가로 가리기
python3 main.py commit --mask-pattern 'student_id=\b20\d{8}\b'

# 전송량을 더 줄이기 (비용 절감)
python3 main.py commit --max-files 5 --max-lines 100

# safe-mode 끄기 (권장하지 않음, 경고 출력)
python3 main.py commit --no-safe-mode
```

### safe-mode ON / OFF 비교

`--dry-run`으로 실제 전송 내용을 비교할 수 있습니다(비용 0).

```bash
python3 main.py commit --dry-run               # ON
python3 main.py commit --dry-run --no-safe-mode  # OFF
```

같은 변경(`app.py`에 Key·이메일 추가 + `.env` 추가)을 넣었을 때:

| 항목 | safe-mode ON | safe-mode OFF |
|---|---|---|
| 로그 | `마스킹 2건(email 1, openai_key 1), 제외 파일 1개(.env), 전송 1/2개 파일, 9/16줄` | `마스킹/제한 없이 diff 전체 전송 (2개 파일, 16줄)` + 경고 |
| `app.py`의 Key | `API_KEY = "[MASKED:openai_key]"` | `API_KEY = "sk-proj-abcd..."` 원문 |
| 이메일 | `"[MASKED:email]"` | `"hong@example.com"` 원문 |
| `.env` 내용 | `[SAFE-MODE] ... diff 내용을 제외함: .env` | `SECRET=1234567` 원문 |

> safe-mode는 **위험을 줄이는 장치이지 완벽한 차단이 아닙니다.** 정규식에 걸리지 않는 형태의 비밀값은 통과할 수 있으므로, 애초에 비밀값을 코드에 넣지 말고 커밋 전에 `--dry-run`으로 확인하는 습관을 권장합니다.

## 7. 비용과 요청 횟수 제한, 권장 사용법

- **1회 실행 = API 1회 호출**이 기본입니다. 서버 오류(5xx)·시간 초과·temperature 미지원 오류일 때만 1회 재시도하여 **최대 2회**를 넘지 않습니다. `--max-calls 1`로 재시도를 끌 수 있습니다.
- 형식 규칙 위반은 **재생성 대신 후처리**로 고칩니다. 규칙을 지키게 하려고 API를 다시 부르지 않으므로 비용이 늘지 않습니다.
- 매 실행마다 `[INFO] AI API 호출 횟수: N회`가 출력됩니다.
- 비용은 대략 **(보낸 diff 길이 + 응답 길이)**에 비례합니다. safe-mode의 200줄 제한은 비용 상한 역할도 합니다.
- 권장 사용법
  - 커밋은 작게 나누어 하기 (diff가 짧을수록 요약 품질이 좋고 저렴함)
  - 처음에는 `--dry-run`으로 보낼 내용을 확인
  - 저렴한 소형 모델(기본값)로 충분하며, 결과가 부족할 때만 큰 모델 사용
  - 반복 실행으로 '마음에 드는 문구 뽑기'를 하지 말고, 초안을 직접 다듬기
  - 각 제공자 콘솔에서 월 사용 한도(budget limit)를 설정해 두기

## 8. 팀 컨벤션 커스터마이징

### 8-1. 컨벤션 예시

예시 설정 파일(examples/ai-gitgen.example.yml)에 담은 컨벤션입니다. 팀에 맞게 바꿔 쓸 수 있습니다.

| 항목 | 컨벤션 |
|---|---|
| 커밋 prefix | `feat` 기능, `fix` 버그, `docs` 문서, `refactor` 구조 개선, `test` 테스트, `chore` 설정, `style` 포맷 |
| scope | 필수. 변경된 모듈/폴더 영어 소문자 — `feat(cli): ...` |
| 커밋 제목 | 50자 이내, 명사형 종결(`~ 추가/수정/삭제`), 마침표 없음 |
| 커밋 본문 | 불릿 1~3개, 변경 파일 이름 포함 |
| PR 제목 | `[미션명] type: 요약` |
| PR 섹션 | Why / What / How to Test / Screenshots + Checklist |
| PR 톤 | `~했습니다` 존댓말 |

### 8-2. 도구에 반영하는 방법

1. **설정 파일**: 적용할 저장소 루트에 `.ai-gitgen.yml`을 두면 자동 적용 (예시: [`examples/ai-gitgen.example.yml`](examples/ai-gitgen.example.yml))
2. **옵션**: `--convention 경로` 로 다른 파일 지정, `--no-convention` 으로 끄기

```bash
cp examples/ai-gitgen.example.yml ~/codyssey-B2-1/.ai-gitgen.yml
cd ~/codyssey-B2-1
python3 ~/codyssey-B3-2/main.py commit                    # 컨벤션 적용
python3 ~/codyssey-B3-2/main.py commit --no-convention    # 적용 전(기본 규칙)
```

컨벤션 파일은 프롬프트 규칙(type 목록, scope 규칙, 톤, 추가 규칙)과 검증 규칙(제목 형식 검사), PR 템플릿(추가 섹션, 체크리스트), safe-mode 정책을 함께 바꿉니다. 체크리스트는 AI가 만들지 않고 프로그램이 그대로 붙이므로 항상 같은 형식이 보장됩니다.

## 9. 동작 원리 (구현 설명)

```
git status / git diff ──▶ safe-mode(마스킹·제한) ──▶ 프롬프트 구성 ──▶ AI API(REST) ──▶ JSON 해석 ──▶ 검증·후처리 ──▶ 터미널 출력
```

### 9-1. REST API 연동 흐름 (`gitgen/ai_client.py`)
1. **요청 구성**: URL + 헤더(인증 Key, `Content-Type: application/json`) + JSON 바디(model, system, messages, temperature, max_tokens)
2. **전송**: `urllib.request`로 HTTPS `POST`, 60초 타임아웃
3. **응답 처리**: 응답 JSON에서 생성 텍스트와 종료 사유(`max_tokens`에 걸렸는지) 추출
4. **예외 처리**: HTTP 상태 코드별로 원인을 설명하는 메시지 출력, 일시적 오류만 1회 재시도, 오류 메시지에 Key가 섞이면 가림

### 9-2. 주요 파라미터가 결과에 주는 영향

- **model**: 요약 품질과 비용·속도를 결정합니다. 커밋 요약처럼 짧고 정형화된 작업은 소형 모델로 충분합니다.

**temperature (기본 0.3)**
- 원리: AI는 다음 단어 후보마다 확률을 매기고 그중에서 고릅니다. temperature는 이 확률 분포를 뾰족하게(낮음) 또는 평평하게(높음) 만드는 값입니다.
- **낮출 때 (0~0.3)**: 확률이 가장 높은 단어를 거의 항상 고릅니다 → 같은 입력에 비슷한 결과(재현성·일관성↑), 표현은 단조롭습니다.
- **높일 때 (1 이상)**: 확률이 낮은 단어도 자주 고릅니다 → **창의성·표현 다양성↑**, 대신 문장끼리의 연결과 논리적 **결합도(일관성)는↓**, 형식 규칙(JSON, 제목 길이)을 어기거나 diff에 없는 내용을 덧붙일 위험이↑ 합니다.
- 커밋/PR은 창작이 아니라 **정확하고 일관된 요약**이 목표라 0.3으로 낮게 정했습니다. 실제 비교 결과는 4장 "temperature / max-tokens 실제 비교"에 있습니다.
- 모델에 따라 temperature를 지원하지 않거나 영향이 작을 수 있습니다. 지원하지 않는다는 오류가 오면 도구가 temperature 없이 1회 재요청합니다.

**max_tokens (기본 800)**
- AI가 **한 번에 생성할 수 있는 응답(출력)의 최대 토큰 수**입니다. 토큰은 모델이 글을 자르는 단위로, 한국어는 글자 하나가 토큰 여러 개가 되기도 합니다.
- **컨텍스트 창**: 모델이 한 번에 다룰 수 있는 토큰 총량에는 한도가 있고, 여기에는 입력(system·user 프롬프트와 diff)과 출력이 함께 들어갑니다. 입력이 길수록 비용이 늘고 한도에 가까워지며, 한도를 넘으면 요청이 거부됩니다. safe-mode의 200줄 제한이 입력 길이를 묶어 두는 역할도 합니다.
- **잘림(절단) 위험**: 응답이 max_tokens에 닿으면 문장과 JSON이 중간에 끊깁니다(API 응답의 `stop_reason=max_tokens` / `finish_reason=length`). 도구는 이를 감지해 `[WARN]`을 출력하고, 끊긴 JSON에서 읽을 수 있는 부분(제목, 완성된 불릿)만 건진 뒤 빈 본문·섹션은 기본 불릿으로 채우고 `[CHECK]`로 표시합니다. 일부 최신 모델은 답을 쓰기 전 생각하는 데도 토큰을 써서, 값이 너무 작으면 빈 응답이 올 수도 있습니다.
- **값을 정한 기준**: 커밋(제목 1줄 + 불릿 최대 3개)과 PR(세 섹션) 길이에 JSON 형식과 여유분을 더해 800으로 정했습니다. 너무 크면 답이 장황해지고 비용 상한이 올라갑니다.

### 9-3. Git 결과를 프로그램 입력으로 연결 (`gitgen/git_collector.py`)
- `subprocess.run(["git", ...])`으로 Git을 실행하고 표준 출력을 문자열로 받음
- `git status --porcelain=v1 -b`: 기계가 읽기 쉬운 형식으로 브랜치 이름, 파일별 staged/unstaged/untracked 상태를 얻음
- `git diff --cached`(또는 `git diff`, `git diff main...HEAD`): 변경 내용 원문
- `git diff --numstat`: 파일별 추가/삭제 줄 수 → AI가 "어느 파일이 핵심인지" 판단하는 근거

### 9-4. 프롬프트 설계 (`gitgen/prompts.py`)
- **system**: 역할(시니어 개발자) + 출력 형식(JSON) + 길이/형식 규칙 + 팀 컨벤션 + 예시 1개
- **user**: 브랜치, 변경 파일 목록, 파일별 줄 수, safe-mode 처리된 diff
- "diff에 없는 내용은 추측하지 말 것", "[MASKED] 값은 추측하지 말 것"을 명시해 환각과 정보 노출을 줄임
- JSON으로 받기 때문에 제목·본문·섹션을 프로그램이 정확히 분리할 수 있음

### 9-5. 출력 검증과 다듬기 (`gitgen/formatter.py`) — 후처리 방식
| 규칙 | 검증 | 어겼을 때 처리 |
|---|---|---|
| 커밋 제목 1줄 | 첫 줄만 사용 | 따옴표·마침표·`제목:` 같은 군더더기 제거 |
| 커밋 제목 길이 | 50자 권장 / 72자 최대 | 72자 초과 시 단어 경계에서 자름, 50~72자는 경고 |
| 커밋 type 형식 | `type(scope): 요약` 정규식 | 경고 표시 |
| 커밋 본문 | 불릿 1~3개, 변경 파일 언급 | 3개로 줄임 / 파일 목록 불릿 추가 |
| PR 제목 | 80자 이내 | 80자로 자름 |
| PR 본문 | Why/What/How to Test 헤더 + 각 1개 이상 불릿 | 프로그램이 템플릿으로 조립, 빈 섹션엔 기본 불릿 추가 |

재생성 대신 후처리를 고른 이유: 재생성은 API 호출(비용)이 늘고 다시 생성해도 규칙을 지킨다는 보장이 없지만, 후처리는 **추가 비용 없이 항상 규칙을 만족**시킵니다.

### 9-6. AI 초안을 사람이 검토해야 하는 이유

AI가 만든 커밋/PR 문구는 **정답이 아니라 초안**입니다. 아래 이유로 사람이 diff와 대조해 검토한 뒤 적용합니다.

1. **의도를 모름**: diff에는 "무엇이" 바뀌었는지만 있고 "왜" 바꿨는지는 없습니다. AI가 쓴 변경 이유는 추정입니다.
2. **사실 오류·지어내기(환각)**: 없는 기능, 하지 않은 테스트를 그럴듯하게 쓸 수 있습니다.
3. **편향**
   - **학습 데이터 편향**: 많이 본 관례(영어권 커밋 스타일, 흔한 표현)를 팀 규칙보다 앞세울 수 있습니다.
   - **긍정·과장 편향**: 작은 수정도 "대폭 개선", "최적화"처럼 부풀려 표현하는 경향이 있습니다.
   - **입력 위치·분량 편향**: 긴 diff에서는 앞쪽 파일이나 변경량이 많은 파일 위주로 요약하고, 작지만 중요한 변경(설정값, 보안 관련 줄)을 빠뜨릴 수 있습니다. safe-mode로 잘린 부분은 AI가 아예 보지 못합니다.
4. **팀 맥락 부족**: 이슈 번호, 팀 용어, 리뷰어가 알아야 할 배경을 모릅니다.
5. **책임**: 커밋 기록은 계속 남고 책임은 작성자에게 있습니다.

**검토 체크리스트**: ① diff와 내용 대조 ② 과장 표현 덜어내기 ③ 빠진 중요 변경 추가 ④ 팀 규칙(type, scope, 톤) 확인 ⑤ 민감정보 포함 여부 확인

도구는 이 검토를 돕도록 실행마다 `[NOTE] AI가 만든 초안입니다` 안내와 자동 보정 내역(`[CHECK]`)을 보여 주고, `--dry-run`으로 AI에게 보낼 내용을 미리 확인할 수 있게 했습니다. `git commit`·`git push`·PR 생성은 하지 않습니다.

## 10. 프로젝트 구조와 테스트

```
codyssey-B3-2/
├── main.py                       # CLI 진입점 (argparse, 전체 흐름)
├── gitgen/
│   ├── git_collector.py          # git status / git diff 수집
│   ├── safety.py                 # safe-mode: 마스킹, 파일/줄 제한, 파일 제외
│   ├── prompts.py                # system / user 프롬프트 구성
│   ├── ai_client.py              # AI API REST 호출, 오류 처리, 재시도 제한
│   ├── formatter.py              # 응답 해석, 길이/형식 검증, 후처리, 출력
│   ├── convention.py             # .ai-gitgen.yml 팀 컨벤션 로딩
│   └── errors.py                 # 예외 클래스
├── examples/ai-gitgen.example.yml
├── tests/                        # unittest (실제 API 대신 가짜 응답 사용)
├── .gitignore
└── README.md
```

```bash
python3 -m unittest discover -s tests -t . -v
```
테스트는 실제 AI API를 호출하지 않고 가짜 응답으로 Git 수집, safe-mode, 검증·후처리, API 오류 처리, CLI 전체 흐름을 확인합니다.

## 11. 문제 해결

| 증상 | 해결 |
|---|---|
| `프로젝트 루트가 아닙니다` | `.git` 폴더가 있는 최상위 폴더로 `cd` |
| `AI_API_KEY 환경변수가 설정되지 않았습니다` | 새 터미널 창에서는 `export`를 다시 해야 함 |
| `HTTP 404` | `--model`에 현재 제공되는 모델 이름 지정 |
| 기관 Key인데 `HTTP 401` (Incorrect API key) | Key와 함께 안내받은 주소를 `AI_BASE_URL`로 지정 |
| `CERTIFICATE_VERIFY_FAILED` (macOS) | `"/Applications/Python 3.13/Install Certificates.command"` 실행. 그래도 안 되면 맥 시스템 인증서를 꺼내 `SSL_CERT_FILE`로 지정 |
| `HTTP 429` | 잠시 후 재시도, 결제/한도 확인 |
| `스테이징된 변경이 없어...` 경고 | `git add` 후 다시 실행 |
| 새 파일 내용이 반영되지 않음 | 미추적(untracked) 파일은 diff가 없음 → `git add` 후 실행 |
| `응답이 --max-tokens 한도에 걸려...` | `--max-tokens 1200` 처럼 늘리기 |
