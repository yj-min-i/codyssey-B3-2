"""프롬프트 설계.

AI에게 '형식(JSON) + 규칙 + 근거 자료(git status / diff)'를 분리해서 준다.
- system 프롬프트: 역할, 출력 형식, 길이/형식 규칙, 팀 컨벤션
- user 프롬프트: 브랜치, 변경 파일 목록, 파일별 추가/삭제 줄 수, (safe-mode로 정리된) diff
응답을 JSON으로 받기 때문에 프로그램이 제목/본문/섹션을 정확히 꺼내 검증할 수 있다.
"""

from __future__ import annotations

from .convention import Convention
from .git_collector import DiffInfo, StatusInfo

COMMIT_TITLE_HARD_MAX = 72
PR_TITLE_MAX = 80


def _lang_line(conv: Convention) -> str:
    return "모든 문장은 한국어로 작성한다." if conv.language == "ko" else "Write every sentence in English."


def _convention_lines(conv: Convention) -> list[str]:
    types = ", ".join(conv.commit_types)
    if conv.scope == "required":
        fmt = "type(scope): 요약  ← scope(변경된 모듈/폴더 이름)는 반드시 포함"
    elif conv.scope == "none":
        fmt = "type: 요약  ← scope는 쓰지 않음"
    else:
        fmt = "type: 요약 또는 type(scope): 요약  ← scope는 선택"
    lines = [
        f"- 커밋 제목 형식: {fmt}",
        f"- type은 다음 중 하나만 사용: {types}",
    ]
    if conv.tone:
        lines.append(f"- 문체/톤: {conv.tone}")
    if conv.pr_title_format:
        lines.append(f"- PR 제목 형식: {conv.pr_title_format}")
    for rule in conv.rules:
        lines.append(f"- {rule}")
    return lines


def build_commit_system_prompt(conv: Convention, include_body: bool) -> str:
    body_rule = (
        '- body: 불릿 문장 1~3개의 배열. 그중 최소 1개는 변경된 파일 또는 모듈 이름(1~3개)을 직접 언급하고, '
        "나머지는 핵심 변경 사항 1~2개를 요약한다. 문장 앞에 '-' 기호는 붙이지 않는다."
        if include_body
        else "- body: 빈 배열 [] 로 둔다."
    )
    return "\n".join([
        "너는 Git 커밋 메시지를 작성하는 시니어 개발자다.",
        "주어진 git status와 git diff만 근거로, 실제로 바뀐 내용만 요약한다. diff에 없는 내용은 추측해서 쓰지 않는다.",
        _lang_line(conv),
        "",
        "[출력 형식] 아래 JSON 객체 하나만 출력한다. 코드블록(```)이나 설명 문장을 앞뒤에 붙이지 않는다.",
        '{"title": "커밋 제목 한 줄", "body": ["불릿 문장", "..."]}',
        "",
        "[규칙]",
        f"- title: 한 줄, {conv.commit_title_max}자 이내(공백 포함, 절대 {COMMIT_TITLE_HARD_MAX}자 초과 금지), 끝에 마침표 없음",
        *_convention_lines(conv),
        body_rule,
        "- diff 안의 [MASKED:...] 표시는 보안상 가려진 값이다. 원래 값을 추측하거나 출력하지 않는다.",
        "- API Key, 비밀번호, 개인정보 같은 민감한 값은 절대 출력하지 않는다.",
        "",
        "[예시]",
        '{"title": "feat(cli): 커밋 메시지 자동 생성 명령 추가", '
        '"body": ["main.py, gitgen/prompts.py에 commit 명령과 프롬프트 구성 로직 추가", '
        '"API Key 미설정 시 안내 메시지를 출력하도록 예외 처리"]}',
    ])


def build_pr_system_prompt(conv: Convention) -> str:
    extra = ""
    if conv.pr_extra_sections:
        names = ", ".join(f'"{s}"' for s in conv.pr_extra_sections)
        extra = f', "extra": {{{names}에 해당하는 섹션명: ["불릿 문장", ...]}}'
    return "\n".join([
        "너는 코드 리뷰어가 읽기 쉬운 Pull Request 설명을 작성하는 시니어 개발자다.",
        "주어진 git status와 git diff만 근거로 작성한다. diff에 없는 기능이나 배경을 지어내지 않는다.",
        "변경 이유가 diff만으로 불분명하면 '변경 내용으로 미루어 볼 때'처럼 추정임을 드러낸다.",
        _lang_line(conv),
        "",
        "[출력 형식] 아래 JSON 객체 하나만 출력한다. 코드블록(```)이나 설명 문장을 앞뒤에 붙이지 않는다.",
        '{"title": "PR 제목 한 줄", "why": ["..."], "what": ["..."], "how_to_test": ["..."]' + extra + "}",
        "",
        "[규칙]",
        f"- title: 한 줄, {PR_TITLE_MAX}자 이내, 끝에 마침표 없음. 커밋 제목과 같은 'type: 요약' 형식을 권장",
        *_convention_lines(conv),
        "- why(변경 배경): 왜 이 변경이 필요했는지 불릿 1~3개",
        "- what(핵심 변경 사항): 파일/모듈 이름을 포함해 무엇이 바뀌었는지 불릿 2~5개",
        "- how_to_test(테스트 방법): 리뷰어가 그대로 따라 할 수 있는 실행 명령이나 확인 절차 불릿 1~4개",
        "- 각 배열에는 최소 1개 이상의 문장이 있어야 한다. 문장 앞에 '-' 기호는 붙이지 않는다.",
        "- diff 안의 [MASKED:...] 표시는 보안상 가려진 값이다. 원래 값을 추측하거나 출력하지 않는다.",
        "- API Key, 비밀번호, 개인정보 같은 민감한 값은 절대 출력하지 않는다.",
    ])


def build_user_prompt(
    kind: str,
    status: StatusInfo,
    diff: DiffInfo,
    sanitized_diff: str,
    file_labels: list[str],
    numstat_lines: list[str],
) -> str:
    target = "커밋 메시지를" if kind == "commit" else "PR 제목과 본문을"
    untracked = status.untracked
    parts = [
        f"아래 Git 변경 사항으로 {target} 작성해 줘.",
        "",
        f"## 현재 브랜치\n{status.branch}",
        "",
        f"## 변경 파일 목록 (git status, {len(file_labels)}개)",
        *(f"- {line}" for line in file_labels),
        "",
        f"## 파일별 변경 줄 수 (git diff --numstat, 기준: {diff.source})",
        *(numstat_lines or ["- (diff 없음)"]),
    ]
    if untracked and kind == "commit":
        parts += [
            "",
            "## 참고",
            "- '새 파일(미추적)' 파일은 아직 git add 되지 않아 diff 내용이 없다. 파일 이름만 참고한다.",
        ]
    parts += [
        "",
        "## diff",
        "```diff",
        sanitized_diff.rstrip() or "(diff 내용 없음 — 파일 목록만 참고)",
        "```",
    ]
    return "\n".join(parts)
