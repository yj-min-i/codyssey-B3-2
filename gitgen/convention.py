"""팀 컨벤션 설정 파일(.ai-gitgen.yml) 읽기.

외부 라이브러리 없이 동작하도록, 이 도구에 필요한 만큼의 YAML 문법만 직접 해석한다.
지원: `key: value`, 들여쓰기로 만든 중첩 매핑, `- item` 목록, `[a, b]` 인라인 목록,
'작은따옴표'/"큰따옴표" 문자열, true/false, 숫자, `#` 주석.
PyYAML이 설치되어 있으면 PyYAML을 우선 사용한다.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .errors import ConfigError

DEFAULT_FILENAME = ".ai-gitgen.yml"


@dataclass
class Convention:
    source: str | None = None  # 불러온 파일 경로 (없으면 기본값)
    language: str = "ko"
    commit_types: list[str] = field(default_factory=lambda: ["feat", "fix", "docs", "refactor", "test", "chore", "style"])
    scope: str = "optional"  # required | optional | none
    commit_title_max: int = 50
    commit_body: bool = True
    pr_title_format: str = ""
    pr_extra_sections: list[str] = field(default_factory=list)
    pr_checklist: list[str] = field(default_factory=list)
    tone: str = ""
    rules: list[str] = field(default_factory=list)
    safe_mode: dict = field(default_factory=dict)

    @property
    def is_custom(self) -> bool:
        return self.source is not None


# ---------------------------------------------------------------- mini YAML

def _strip_comment(line: str) -> str:
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(text: str):
    text = text.strip()
    if text == "":
        return ""
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in _split_inline(inner)]
    low = text.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def _split_inline(inner: str) -> list[str]:
    parts, buf, quote = [], [], None
    for ch in inner:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p for p in (s.strip() for s in parts) if p]


def _split_key(content: str) -> tuple[str, str] | None:
    """'key: value'를 (key, value)로 나눈다. 따옴표 안의 ':'는 무시."""
    quote = None
    for i, ch in enumerate(content):
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ":" and (i + 1 == len(content) or content[i + 1] in " \t"):
            return _scalar(content[:i]), content[i + 1:].strip()
    return None


def parse_simple_yaml(text: str) -> dict:
    lines = []
    for raw in text.splitlines():
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ConfigError("컨벤션 파일 들여쓰기에 탭 문자를 쓸 수 없습니다. 스페이스를 사용하세요.")
        stripped = _strip_comment(raw)
        if stripped.strip():
            lines.append((len(stripped) - len(stripped.lstrip(" ")), stripped.strip()))

    def parse_block(index: int, indent: int):
        if index >= len(lines):
            return None, index
        is_list = lines[index][1].startswith("- ") or lines[index][1] == "-"
        container: list | dict = [] if is_list else {}
        while index < len(lines):
            cur_indent, content = lines[index]
            if cur_indent < indent:
                break
            if cur_indent > indent:
                raise ConfigError(f"컨벤션 파일 들여쓰기가 올바르지 않습니다: '{content}'")
            if is_list:
                if not content.startswith("-"):
                    break
                container.append(_scalar(content[1:].strip()))
                index += 1
                continue
            pair = _split_key(content)
            if pair is None:
                raise ConfigError(f"컨벤션 파일을 해석할 수 없습니다: '{content}' (key: value 형식이어야 합니다)")
            key, value = pair
            index += 1
            if value == "":
                if index < len(lines) and lines[index][0] > cur_indent:
                    child, index = parse_block(index, lines[index][0])
                    container[key] = child
                else:
                    container[key] = None
            else:
                container[key] = _scalar(value)
        return container, index

    if not lines:
        return {}
    result, _ = parse_block(0, lines[0][0])
    if not isinstance(result, dict):
        raise ConfigError("컨벤션 파일의 최상위는 key: value 형식이어야 합니다.")
    return result


def _load_yaml(text: str) -> dict:
    try:
        import yaml  # type: ignore
    except ImportError:
        return parse_simple_yaml(text)
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ConfigError("컨벤션 파일의 최상위는 key: value 형식이어야 합니다.")
    return data


# ---------------------------------------------------------------- 로딩

def _as_list(value, key: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value]
    raise ConfigError(f"컨벤션 항목 '{key}'은(는) 목록이어야 합니다.")


def load_convention(path: str | None, disabled: bool = False, cwd: str | None = None) -> Convention:
    """컨벤션을 불러온다.

    - `--no-convention`이면 기본값만 사용
    - `--convention PATH`가 있으면 그 파일 사용 (없으면 오류)
    - 둘 다 없으면 현재 프로젝트 루트의 `.ai-gitgen.yml`이 있을 때만 자동 적용
    """
    if disabled:
        return Convention()
    explicit = path is not None
    if path is None:
        path = os.path.join(cwd or os.getcwd(), DEFAULT_FILENAME)
    if not os.path.isfile(path):
        if explicit:
            raise ConfigError(f"컨벤션 파일을 찾을 수 없습니다: {path}")
        return Convention()

    with open(path, encoding="utf-8") as fh:
        data = _load_yaml(fh.read())

    conv = Convention(source=path)
    if "language" in data:
        lang = str(data["language"]).lower()
        if lang not in ("ko", "en"):
            raise ConfigError("language는 ko 또는 en 이어야 합니다.")
        conv.language = lang
    if "commit_types" in data:
        conv.commit_types = _as_list(data["commit_types"], "commit_types")
    if "scope" in data:
        scope = str(data["scope"]).lower()
        if scope not in ("required", "optional", "none"):
            raise ConfigError("scope는 required / optional / none 중 하나여야 합니다.")
        conv.scope = scope
    if "commit_title_max" in data:
        try:
            conv.commit_title_max = max(10, min(72, int(data["commit_title_max"])))
        except (TypeError, ValueError) as exc:
            raise ConfigError("commit_title_max는 숫자여야 합니다.") from exc
    if "commit_body" in data:
        conv.commit_body = bool(data["commit_body"])
    conv.pr_title_format = str(data.get("pr_title_format") or "")
    conv.pr_extra_sections = _as_list(data.get("pr_extra_sections"), "pr_extra_sections")
    conv.pr_checklist = _as_list(data.get("pr_checklist"), "pr_checklist")
    conv.tone = str(data.get("tone") or "")
    conv.rules = _as_list(data.get("rules"), "rules")
    safe = data.get("safe_mode") or {}
    if not isinstance(safe, dict):
        raise ConfigError("safe_mode 항목은 key: value 형식이어야 합니다.")
    conv.safe_mode = safe
    return conv
