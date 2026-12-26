"""AI 응답 해석 → 길이/형식 검증 → 후처리 → 터미널 출력용 텍스트 만들기.

검증 방식은 '후처리'를 택했다. 규칙을 어기면 다시 API를 호출하지 않고
프로그램이 직접 고친 뒤 무엇을 고쳤는지 [CHECK] 로그로 알려 준다.
(재생성 방식보다 API 호출 횟수와 비용이 늘지 않는다.)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .convention import Convention
from .prompts import COMMIT_TITLE_HARD_MAX, PR_TITLE_MAX

BULLET_PREFIX = re.compile(r"^\s*(?:[-*•·]|\d+[.)])\s+")
SECTION_TITLES = {"why": "Why", "what": "What", "how_to_test": "How to Test"}


@dataclass
class Check:
    ok: bool
    message: str
    fixed: bool = False

    def render(self) -> str:
        mark = "✔" if self.ok else ("✎ 자동 수정" if self.fixed else "✘")
        tag = "[CHECK]" if self.ok or self.fixed else "[WARN]"
        return f"{tag} {self.message} {mark}"


@dataclass
class CommitResult:
    title: str
    body: list[str]
    checks: list[Check] = field(default_factory=list)

    def text(self) -> str:
        if not self.body:
            return self.title
        return self.title + "\n\n" + "\n".join(f"- {b}" for b in self.body)


@dataclass
class PRResult:
    title: str
    sections: dict[str, list[str]]  # 헤더 이름 → 불릿 목록 (순서 유지)
    checklist: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    def body_text(self) -> str:
        blocks = []
        for header, bullets in self.sections.items():
            blocks.append(f"## {header}\n" + "\n".join(f"- {b}" for b in bullets))
        if self.checklist:
            blocks.append("## Checklist\n" + "\n".join(f"- [ ] {c}" for c in self.checklist))
        return "\n\n".join(blocks)


# ---------------------------------------------------------------- 파싱

def extract_json(text: str) -> dict | None:
    """응답에서 JSON 객체를 꺼낸다. ```json 코드블록이나 앞뒤 설명이 붙어 있어도 처리한다."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    for candidate in (cleaned, cleaned[cleaned.find("{"): cleaned.rfind("}") + 1] if "{" in cleaned else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def salvage_json(text: str, list_keys: list[str]) -> dict | None:
    """max_tokens에 걸려 JSON이 중간에 끊긴 응답에서 읽을 수 있는 부분만 건진다.

    예: '{"title": "feat: 로그인 추가", "body": ["auth.py에'  → title과 완성된 불릿만 사용
    """
    if "{" not in text:
        return None
    data: dict = {}
    title = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)', text)
    if title:
        data["title"] = title.group(1)
    for key in list_keys:
        m = re.search(r'"%s"\s*:\s*\[(.*?)(?:\]|$)' % key, text, re.S)
        if m:
            data[key] = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))
    return data or None


def _to_bullets(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = value.splitlines()
    elif isinstance(value, list):
        items = [str(v) for v in value]
    else:
        items = [str(value)]
    bullets = []
    for item in items:
        item = BULLET_PREFIX.sub("", item.strip()).strip()
        if item:
            bullets.append(re.sub(r"\s+", " ", item))
    return bullets


def clean_title(title: str) -> str:
    title = (title or "").strip().splitlines()[0] if (title or "").strip() else ""
    title = title.strip().strip("`\"'“”‘’").strip()
    title = re.sub(r"^#+\s*", "", title)
    title = re.sub(r"^(?:title|제목)\s*[:：]\s*", "", title, flags=re.I)
    title = re.sub(r"\s+", " ", title)
    return title.rstrip(".。 ")


def truncate(text: str, limit: int) -> str:
    """limit 글자 이내로 자르되, 가능하면 단어 경계에서 자른다."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space >= limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-")


# ---------------------------------------------------------------- 커밋

def _check_prefix(title: str, conv: Convention) -> Check:
    types = "|".join(re.escape(t) for t in conv.commit_types)
    if conv.scope == "required":
        pattern = rf"^(?:{types})\([^)]+\)!?: \S"
        rule = "type(scope): 요약"
    elif conv.scope == "none":
        pattern = rf"^(?:{types})!?: \S"
        rule = "type: 요약"
    else:
        pattern = rf"^(?:{types})(?:\([^)]+\))?!?: \S"
        rule = "type(scope): 요약"
    ok = re.match(pattern, title) is not None
    return Check(ok, f"제목 형식 '{rule}' (type: {', '.join(conv.commit_types)})")


def finalize_commit(raw_text: str, conv: Convention, include_body: bool, changed_files: list[str]) -> CommitResult:
    checks: list[Check] = []
    data = extract_json(raw_text)
    if data is None:
        data = salvage_json(raw_text, ["body"])
        if data is not None:
            checks.append(Check(False, "AI 응답이 중간에 끊겨 읽을 수 있는 부분만 사용함", fixed=True))
    if data is None:
        lines = [l for l in raw_text.strip().splitlines() if l.strip()]
        data = {"title": lines[0] if lines else "", "body": lines[1:]}
        checks.append(Check(False, "AI 응답이 JSON 형식이 아니어서 첫 줄을 제목으로 해석함", fixed=True))

    title = clean_title(str(data.get("title", "")))
    if not title:
        title = "chore: 변경 사항 반영"
        checks.append(Check(False, "AI가 제목을 만들지 못해 기본 제목으로 대체함", fixed=True))

    hard_max = COMMIT_TITLE_HARD_MAX
    if len(title) > hard_max:
        before = len(title)
        title = truncate(title, hard_max)
        checks.append(Check(False, f"커밋 제목 {before}자 → {len(title)}자로 줄임 (최대 {hard_max}자)", fixed=True))
    recommended = conv.commit_title_max  # 기본 50자, 컨벤션 파일로 조정 가능
    if len(title) <= recommended:
        checks.append(Check(True, f"커밋 제목 1줄, {len(title)}자 (권장 {recommended}자 이내 / 최대 {hard_max}자)"))
    else:
        checks.append(Check(False, f"커밋 제목 {len(title)}자: 권장 {recommended}자를 넘었지만 최대 {hard_max}자 이내라 그대로 둠"))
    checks.append(_check_prefix(title, conv))

    body: list[str] = []
    if include_body:
        body = _to_bullets(data.get("body"))
        if len(body) > 3:
            checks.append(Check(False, f"본문 불릿 {len(body)}개 → 3개로 줄임", fixed=True))
            body = body[:3]
        mentions_file = any(_file_key(path) in b for b in body for path in changed_files)
        if not body:
            body = [_file_bullet(changed_files)]
            checks.append(Check(False, "본문이 비어 있어 변경 파일 목록 불릿을 추가함", fixed=True))
        elif not mentions_file and changed_files:
            if len(body) >= 3:
                body = body[:2]
            body.append(_file_bullet(changed_files))
            checks.append(Check(False, "본문에 변경 파일 언급이 없어 파일 목록 불릿을 추가함", fixed=True))
        else:
            checks.append(Check(True, f"본문 불릿 {len(body)}개 (변경 파일/핵심 변경 포함)"))
    return CommitResult(title=title, body=body, checks=checks)


def _file_key(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name.split(".")[0] or name


def _file_bullet(changed_files: list[str]) -> str:
    shown = changed_files[:3]
    more = f" 외 {len(changed_files) - 3}개" if len(changed_files) > 3 else ""
    return "변경 파일: " + ", ".join(shown) + more if shown else "변경 파일 정보 없음"


# ---------------------------------------------------------------- PR

def finalize_pr(raw_text: str, conv: Convention, changed_files: list[str]) -> PRResult:
    checks: list[Check] = []
    data = extract_json(raw_text)
    if data is None:
        data = salvage_json(raw_text, ["why", "what", "how_to_test"])
        if data is not None:
            checks.append(Check(False, "AI 응답이 중간에 끊겨 읽을 수 있는 부분만 사용함", fixed=True))
    if data is None:
        data = _parse_markdown_pr(raw_text)
        checks.append(Check(False, "AI 응답이 JSON 형식이 아니어서 마크다운 헤더 기준으로 해석함", fixed=True))

    title = clean_title(str(data.get("title", "")))
    if not title:
        title = "chore: 변경 사항 반영"
        checks.append(Check(False, "AI가 PR 제목을 만들지 못해 기본 제목으로 대체함", fixed=True))
    if len(title) > PR_TITLE_MAX:
        before = len(title)
        title = truncate(title, PR_TITLE_MAX)
        checks.append(Check(False, f"PR 제목 {before}자 → {len(title)}자로 줄임 (최대 {PR_TITLE_MAX}자)", fixed=True))
    else:
        checks.append(Check(True, f"PR 제목 1줄, {len(title)}자 (최대 {PR_TITLE_MAX}자)"))

    fallbacks = {
        "why": "변경 배경을 diff만으로 판단하기 어려움 — 작성자가 직접 보완 필요",
        "what": _file_bullet(changed_files),
        "how_to_test": "변경된 기능을 로컬에서 실행해 기존 동작과 새 동작을 확인",
    }
    sections: dict[str, list[str]] = {}
    for key, header in SECTION_TITLES.items():
        bullets = _to_bullets(data.get(key))
        if bullets:
            checks.append(Check(True, f"## {header} 섹션 불릿 {len(bullets)}개"))
        else:
            bullets = [fallbacks[key]]
            checks.append(Check(False, f"## {header} 섹션이 비어 있어 기본 불릿을 넣음", fixed=True))
        sections[header] = bullets

    extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
    for name in conv.pr_extra_sections:
        bullets = _to_bullets(extra.get(name)) or _to_bullets(data.get(name))
        if not bullets:
            bullets = ["(작성 필요)"]
            checks.append(Check(False, f"## {name} 섹션(컨벤션)이 비어 있어 자리표시를 넣음", fixed=True))
        sections[name] = bullets

    return PRResult(title=title, sections=sections, checklist=list(conv.pr_checklist), checks=checks)


def _parse_markdown_pr(text: str) -> dict:
    data: dict = {"title": "", "why": [], "what": [], "how_to_test": []}
    current = None
    keymap = {"why": "why", "what": "what", "how to test": "how_to_test"}
    for line in text.splitlines():
        stripped = line.strip()
        header = re.match(r"^#+\s*(.+?)\s*(?:\(.*\))?$", stripped)
        if header:
            name = header.group(1).strip().lower()
            current = keymap.get(name)
            continue
        if not stripped:
            continue
        if not data["title"] and current is None:
            data["title"] = stripped
        elif current:
            data[current].append(stripped)
    return data


# ---------------------------------------------------------------- 출력

def frame(label: str, content: str, width: int = 56) -> str:
    head = f" {label} "
    pad = max(4, width - len(head))
    top = "=" * (pad // 2) + head + "=" * (pad - pad // 2)
    return f"{top}\n{content}\n{'=' * len(top)}"
