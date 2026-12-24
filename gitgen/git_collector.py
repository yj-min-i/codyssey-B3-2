"""Git 변경 사항 수집.

미션 제약에 따라 변경 사항 수집은 `git status`, `git diff` 두 명령만 사용한다.
(현재 브랜치 이름도 `git status -b` 출력의 첫 줄에서 읽는다.)
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

from .errors import GitError


@dataclass
class FileChange:
    path: str
    index_status: str  # X: 스테이징 영역 상태
    worktree_status: str  # Y: 작업 트리 상태

    @property
    def is_untracked(self) -> bool:
        return self.index_status == "?" and self.worktree_status == "?"

    @property
    def is_staged(self) -> bool:
        return self.index_status not in (" ", "?")

    @property
    def is_unstaged(self) -> bool:
        return self.worktree_status not in (" ", "?")

    @property
    def label(self) -> str:
        code = (self.index_status + self.worktree_status).strip() or "?"
        names = {"M": "수정", "A": "추가", "D": "삭제", "R": "이름변경", "C": "복사", "U": "충돌", "??": "새 파일(미추적)"}
        return names.get(code, names.get(code[0], code))


@dataclass
class StatusInfo:
    branch: str
    has_commits: bool
    files: list[FileChange] = field(default_factory=list)

    @property
    def staged(self) -> list[FileChange]:
        return [f for f in self.files if f.is_staged]

    @property
    def unstaged(self) -> list[FileChange]:
        return [f for f in self.files if f.is_unstaged]

    @property
    def untracked(self) -> list[FileChange]:
        return [f for f in self.files if f.is_untracked]


@dataclass
class DiffInfo:
    text: str
    source: str  # 어떤 기준으로 diff를 수집했는지 사람이 읽을 설명
    numstat: list[tuple[str, str, str]] = field(default_factory=list)  # (추가, 삭제, 경로)

    @property
    def line_count(self) -> int:
        return len(self.text.splitlines()) if self.text else 0


def run_git(args: list[str], cwd: str | None = None) -> str:
    """git 명령을 실행하고 표준 출력을 문자열로 돌려준다."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git 명령을 찾을 수 없습니다. Git이 설치되어 있는지 확인하세요.") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        raise GitError(f"`git {' '.join(args)}` 실행 실패: {message}")
    return result.stdout


def ensure_repo_root(cwd: str | None = None) -> None:
    """현재 디렉터리가 Git이 초기화된 프로젝트 루트인지 확인한다.

    루트에는 `.git` 폴더(또는 worktree/submodule의 경우 `.git` 파일)가 있다.
    """
    here = os.path.abspath(cwd or os.getcwd())
    if not os.path.exists(os.path.join(here, ".git")):
        raise GitError(
            "현재 위치는 Git 프로젝트 루트가 아닙니다.\n"
            f"        현재 위치: {here}\n"
            "        `.git` 폴더가 있는 프로젝트 최상위 폴더로 이동(cd)한 뒤 다시 실행하세요.\n"
            "        Git 저장소가 아니라면 먼저 `git init`을 실행하세요."
        )


def _parse_branch(line: str) -> str:
    """'## main...origin/main [ahead 1]' 같은 줄에서 브랜치 이름만 꺼낸다."""
    rest = line[3:]
    if rest.startswith("HEAD (no branch)"):
        return "HEAD(detached)"
    for prefix in ("No commits yet on ", "Initial commit on "):
        if rest.startswith(prefix):
            rest = rest[len(prefix):]
    return rest.split("...", 1)[0].split(" ", 1)[0] or "(unknown)"


def parse_status(output: str) -> StatusInfo:
    """`git status --porcelain=v1 -b` 출력을 해석한다."""
    branch = "(unknown)"
    has_commits = True
    files: list[FileChange] = []
    for line in output.splitlines():
        if line.startswith("## "):
            if "No commits yet" in line or "Initial commit" in line:
                has_commits = False
            branch = _parse_branch(line)
            continue
        if len(line) < 4:
            continue
        x, y, path = line[0], line[1], line[3:]
        if " -> " in path:  # 이름 변경: "old -> new"
            path = path.split(" -> ", 1)[1]
        files.append(FileChange(path=path.strip('"'), index_status=x, worktree_status=y))
    return StatusInfo(branch=branch, has_commits=has_commits, files=files)


def collect_status(cwd: str | None = None) -> StatusInfo:
    return parse_status(run_git(["status", "--porcelain=v1", "-b", "--untracked-files=all"], cwd))


def _parse_numstat(output: str) -> list[tuple[str, str, str]]:
    rows = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            rows.append((parts[0], parts[1], parts[-1]))
    return rows


def _diff(extra: list[str], cwd: str | None) -> tuple[str, list[tuple[str, str, str]]]:
    text = run_git(["diff", "--no-color", "--no-ext-diff", *extra], cwd)
    numstat = _parse_numstat(run_git(["diff", "--numstat", *extra], cwd))
    return text, numstat


def collect_commit_diff(status: StatusInfo, cwd: str | None = None) -> DiffInfo:
    """커밋용 diff: 스테이징된 변경이 있으면 그것(실제로 커밋될 내용), 없으면 작업 트리 변경."""
    if status.staged:
        text, numstat = _diff(["--cached"], cwd)
        return DiffInfo(text, "staged (git diff --cached)", numstat)
    text, numstat = _diff([], cwd)
    return DiffInfo(text, "unstaged (git diff)", numstat)


def collect_pr_diff(status: StatusInfo, base: str | None, cwd: str | None = None) -> DiffInfo:
    """PR용 diff.

    1) --base 지정 시: `git diff <base>...HEAD` (브랜치에서 커밋한 변경 전체)
    2) 미지정 + 현재 브랜치가 main/master가 아니면: main → master 순으로 시도
    3) 그래도 없으면: 아직 커밋하지 않은 변경 (`git diff HEAD`)
    """
    if base:
        text, numstat = _diff([f"{base}...HEAD"], cwd)
        return DiffInfo(text, f"{base}...HEAD (git diff {base}...HEAD)", numstat)

    if status.has_commits and status.branch not in ("main", "master"):
        for candidate in ("main", "master"):
            try:
                text, numstat = _diff([f"{candidate}...HEAD"], cwd)
            except GitError:
                continue
            if text.strip():
                return DiffInfo(text, f"{candidate}...HEAD (git diff {candidate}...HEAD)", numstat)

    if status.has_commits:
        text, numstat = _diff(["HEAD"], cwd)
        return DiffInfo(text, "커밋 전 변경 (git diff HEAD)", numstat)

    # 첫 커밋 전 저장소: HEAD가 없으므로 staged + unstaged를 합친다.
    staged_text, staged_num = _diff(["--cached"], cwd)
    unstaged_text, unstaged_num = _diff([], cwd)
    return DiffInfo(staged_text + unstaged_text, "첫 커밋 전 변경 (git diff --cached + git diff)", staged_num + unstaged_num)
