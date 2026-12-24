"""safe-mode: AI API로 보내기 전에 diff에서 민감정보를 가리고 전송량을 제한한다.

(A) 마스킹: API Key, 토큰, 비밀번호 대입문, 이메일, 전화번호 등을 정규표현식으로 찾아 [MASKED:종류]로 바꾼다.
(B) 전송 제한: 최대 파일 수 / 최대 줄 수를 넘는 diff는 잘라서 보낸다.
(C) 파일 제외: .env, 개인키 같은 민감 파일과 lock 파일은 diff 내용을 아예 보내지 않는다.
"""

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from dataclasses import dataclass, field

from .errors import ConfigError

DEFAULT_MAX_FILES = 10
DEFAULT_MAX_LINES = 200

# 순서가 중요하다: 더 구체적인 패턴을 먼저 검사한다.
BUILTIN_PATTERNS: list[tuple[str, str]] = [
    ("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    ("anthropic_key", r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    ("openai_key", r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),
    ("github_token", r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    ("google_api_key", r"AIza[0-9A-Za-z_\-]{35}"),
    ("aws_access_key", r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
    ("slack_token", r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    ("jwt", r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    ("email", r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    ("kr_rrn", r"\b\d{6}-[1-4]\d{6}\b"),
    ("card_number", r"\b\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{4}\b"),
    ("phone", r"\b01[016789]-?\d{3,4}-?\d{4}\b"),
]

# 'password = "abc123"' 처럼 이름만 보고도 비밀값인 대입문: 값 부분만 가린다.
SECRET_ASSIGNMENT = re.compile(
    r"(?i)(?P<key>[A-Za-z0-9_\-]*(?:api[_\-]?key|secret|token|passwd|password|pwd|access[_\-]?key)[A-Za-z0-9_\-]*)"
    r"(?P<sep>\s*[:=]\s*)(?P<quote>[\"']?)(?P<value>[^\s\"',;]{4,})"
)

DEFAULT_EXCLUDE_FILES = [
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
    "*credentials*.json", "secrets.*", "*.keystore", "*.jks",
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
]


@dataclass
class SafetyPolicy:
    enabled: bool = True
    max_files: int = DEFAULT_MAX_FILES
    max_lines: int = DEFAULT_MAX_LINES
    patterns: list[tuple[str, re.Pattern]] = field(default_factory=list)
    exclude_files: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_FILES))
    mask_assignments: bool = True


@dataclass
class SafetyReport:
    enabled: bool
    masked: Counter = field(default_factory=Counter)
    excluded_files: list[str] = field(default_factory=list)
    omitted_files: list[str] = field(default_factory=list)
    original_files: int = 0
    sent_files: int = 0
    original_lines: int = 0
    sent_lines: int = 0
    truncated: bool = False

    def summary(self) -> str:
        if not self.enabled:
            return (
                f"safe-mode OFF: 마스킹/제한 없이 diff 전체 전송 "
                f"({self.sent_files}개 파일, {self.sent_lines}줄)"
            )
        mask_total = sum(self.masked.values())
        mask_detail = ", ".join(f"{k} {v}" for k, v in sorted(self.masked.items())) or "없음"
        parts = [
            f"safe-mode ON: 마스킹 {mask_total}건({mask_detail})",
            f"제외 파일 {len(self.excluded_files)}개" + (f"({', '.join(self.excluded_files)})" if self.excluded_files else ""),
            f"전송 {self.sent_files}/{self.original_files}개 파일, {self.sent_lines}/{self.original_lines}줄",
        ]
        if self.truncated:
            parts.append("일부 잘림")
        return ", ".join(parts)


def build_policy(
    enabled: bool,
    max_files: int | None = None,
    max_lines: int | None = None,
    extra_patterns: list[str] | None = None,
    config: dict | None = None,
) -> SafetyPolicy:
    """기본 정책 + 컨벤션 파일(safe_mode 항목) + CLI 옵션 순으로 덮어써 정책을 만든다."""
    config = config or {}
    policy = SafetyPolicy(enabled=enabled)

    def as_int(value, name):
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{name}은(는) 숫자여야 합니다: {value}") from exc
        if number < 1:
            raise ConfigError(f"{name}은(는) 1 이상이어야 합니다: {value}")
        return number

    if "max_files" in config:
        policy.max_files = as_int(config["max_files"], "safe_mode.max_files")
    if "max_lines" in config:
        policy.max_lines = as_int(config["max_lines"], "safe_mode.max_lines")
    if max_files is not None:
        policy.max_files = as_int(max_files, "--max-files")
    if max_lines is not None:
        policy.max_lines = as_int(max_lines, "--max-lines")

    exclude = config.get("exclude_files")
    if isinstance(exclude, list):
        policy.exclude_files.extend(str(x) for x in exclude)
    if config.get("mask_assignments") is False:
        policy.mask_assignments = False

    raw_patterns = list(BUILTIN_PATTERNS)
    custom = config.get("mask_patterns") or {}
    if not isinstance(custom, dict):
        raise ConfigError("safe_mode.mask_patterns는 '이름: 정규식' 형식이어야 합니다.")
    raw_patterns.extend((str(k), str(v)) for k, v in custom.items())
    for item in extra_patterns or []:
        if "=" not in item:
            raise ConfigError(f"--mask-pattern 형식은 이름=정규식 입니다: {item}")
        name, regex = item.split("=", 1)
        raw_patterns.append((name.strip(), regex))

    for name, regex in raw_patterns:
        try:
            policy.patterns.append((name, re.compile(regex)))
        except re.error as exc:
            raise ConfigError(f"마스킹 정규식 '{name}'이(가) 올바르지 않습니다: {exc}") from exc
    return policy


def split_diff_by_file(diff_text: str) -> list[tuple[str, str]]:
    """'diff --git a/x b/x' 단위로 나눠 (경로, 해당 diff 텍스트) 목록을 만든다."""
    chunks: list[tuple[str, str]] = []
    current_path, current_lines = None, []
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current_path is not None:
                chunks.append((current_path, "".join(current_lines)))
            match = re.match(r"diff --git a/(.+?) b/(.+)$", line.rstrip("\n"))
            current_path = match.group(2) if match else line.strip()
            current_lines = [line]
        else:
            if current_path is None:
                current_path = "(unknown)"
            current_lines.append(line)
    if current_path is not None:
        chunks.append((current_path, "".join(current_lines)))
    return chunks


def _is_excluded(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(path, p) for p in patterns)


def mask_text(text: str, policy: SafetyPolicy, counter: Counter) -> str:
    for name, pattern in policy.patterns:
        def repl(match, _name=name):
            counter[_name] += 1
            return f"[MASKED:{_name}]"

        text = pattern.sub(repl, text)

    if policy.mask_assignments:
        def repl_assign(match):
            value = match.group("value")
            if value.startswith("[MASKED:"):
                return match.group(0)
            counter["secret_assignment"] += 1
            return f"{match.group('key')}{match.group('sep')}{match.group('quote')}[MASKED:secret]"

        text = SECRET_ASSIGNMENT.sub(repl_assign, text)
    return text


def sanitize_diff(diff_text: str, policy: SafetyPolicy) -> tuple[str, SafetyReport]:
    chunks = split_diff_by_file(diff_text)
    report = SafetyReport(enabled=policy.enabled)
    report.original_files = len(chunks)
    report.original_lines = len(diff_text.splitlines())

    if not policy.enabled:
        report.sent_files = report.original_files
        report.sent_lines = report.original_lines
        return diff_text, report

    # 1) 제외 파일 거르기, 최대 파일 수까지만 선택
    selected: list[tuple[str, list[str]]] = []
    for path, chunk in chunks:
        if _is_excluded(path, policy.exclude_files):
            report.excluded_files.append(path)
        elif len(selected) >= policy.max_files:
            report.omitted_files.append(path)
            report.truncated = True
        else:
            selected.append((path, mask_text(chunk, policy, report.masked).splitlines(keepends=True)))

    # 2) 줄 수 예산을 파일들에 고르게 나눈다 (한 파일이 예산을 다 써 버리지 않도록).
    #    작은 파일부터 필요한 만큼 주고, 남은 예산을 큰 파일들이 나눠 갖는다.
    allocation: dict[int, int] = {}
    remaining = policy.max_lines
    order = sorted(range(len(selected)), key=lambda i: len(selected[i][1]))
    for rank, idx in enumerate(order):
        share = remaining // (len(order) - rank)
        allocation[idx] = min(len(selected[idx][1]), share)
        remaining -= allocation[idx]

    output: list[str] = []
    used_lines = 0
    for idx, (path, lines) in enumerate(selected):
        limit = allocation[idx]
        if limit <= 0:
            report.omitted_files.append(path)
            report.truncated = True
            continue
        if len(lines) > limit:
            lines = lines[:limit] + [f"[SAFE-MODE] {path}: 줄 수 제한으로 {len(lines) - limit}줄 생략\n"]
            report.truncated = True
        used_lines += limit
        output.append("".join(lines))
        report.sent_files += 1
    for path in report.excluded_files:
        output.append(f"[SAFE-MODE] 민감/잡음 파일로 분류되어 diff 내용을 제외함: {path}\n")

    if report.omitted_files:
        output.append(
            f"[SAFE-MODE] 파일/줄 수 제한으로 diff를 보내지 않은 파일 {len(report.omitted_files)}개: "
            + ", ".join(report.omitted_files)
            + "\n"
        )
    report.sent_lines = used_lines
    return "".join(output), report


def mask_paths(paths: list[str], policy: SafetyPolicy) -> list[str]:
    """파일 이름 자체에 들어 있을 수 있는 민감정보(예: 이메일)도 가린다."""
    if not policy.enabled:
        return paths
    counter: Counter = Counter()
    return [mask_text(p, policy, counter) for p in paths]
