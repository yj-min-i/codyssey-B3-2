#!/usr/bin/env python3
"""AI 기반 Git 커밋 메시지 / PR 초안 자동 생성기 (ai-gitgen).

사용법 (Git 프로젝트 루트에서 실행):
    python main.py commit            # 커밋 메시지 생성
    python main.py pr                # PR 제목/본문 생성
    python main.py commit --help     # 모든 옵션 보기
"""

from __future__ import annotations

import argparse
import os
import sys

if sys.version_info < (3, 10):
    sys.exit("[ERROR] Python 3.10 이상이 필요합니다. 현재 버전: " + sys.version.split()[0])

# main.py가 있는 폴더를 import 경로에 넣어, 다른 저장소에서
# `python /경로/main.py commit` 으로 실행해도 gitgen 패키지를 찾게 한다.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gitgen import __version__  # noqa: E402
from gitgen import ai_client, formatter, git_collector, prompts, safety  # noqa: E402
from gitgen.convention import load_convention  # noqa: E402
from gitgen.errors import AIAPIError, GitGenError  # noqa: E402

DEFAULT_TEMPERATURE = 0.3
DEFAULT_MAX_TOKENS = 800


def log(tag: str, message: str) -> None:
    print(f"[{tag}] {message}", flush=True)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    api = common.add_argument_group("AI API 옵션")
    api.add_argument("--provider", choices=["anthropic", "openai", "gemini"],
                     help="AI 제공자 (기본: AI_PROVIDER 환경변수 또는 API Key 형식으로 자동 판단)")
    api.add_argument("--base-url", metavar="URL",
                     help="게이트웨이(중계 서버) 주소. 코디세이 등에서 받은 Key를 쓸 때 지정 (기본: AI_BASE_URL 환경변수)")
    api.add_argument("--model", help="모델 이름 (기본: AI_MODEL 환경변수 또는 제공자별 기본 모델)")
    api.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE,
                     help=f"창의성/무작위성 (기본 {DEFAULT_TEMPERATURE}, 낮을수록 일관됨)")
    api.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                     help=f"AI 응답 최대 길이(토큰) (기본 {DEFAULT_MAX_TOKENS})")
    api.add_argument("--max-calls", type=int, choices=[1, 2], default=2,
                     help="1회 실행당 최대 API 호출 수 (기본 2: 정상 시 1회, 일시 오류 때만 1회 재시도)")
    api.add_argument("--dry-run", action="store_true",
                     help="AI API를 호출하지 않고, 보낼 프롬프트만 출력 (API Key 불필요, 비용 0)")

    safe = common.add_argument_group("safe-mode 옵션")
    safe.add_argument("--safe-mode", action=argparse.BooleanOptionalAction, default=True,
                      help="민감정보 마스킹 + diff 전송 제한 (기본 ON, 끄려면 --no-safe-mode)")
    safe.add_argument("--max-files", type=int, help=f"전송할 최대 파일 수 (기본 {safety.DEFAULT_MAX_FILES})")
    safe.add_argument("--max-lines", type=int, help=f"전송할 최대 diff 줄 수 (기본 {safety.DEFAULT_MAX_LINES})")
    safe.add_argument("--mask-pattern", action="append", metavar="이름=정규식",
                      help="추가 마스킹 규칙 (여러 번 사용 가능). 예: --mask-pattern 'student_id=\\b20\\d{8}\\b'")

    conv = common.add_argument_group("컨벤션 옵션")
    conv.add_argument("--convention", metavar="PATH",
                      help="팀 컨벤션 파일 경로 (기본: 프로젝트 루트의 .ai-gitgen.yml 이 있으면 자동 적용)")
    conv.add_argument("--no-convention", action="store_true", help="컨벤션 파일을 무시하고 기본 규칙만 사용")

    common.add_argument("--save", metavar="PATH", help="생성 결과를 파일로도 저장 (예: git commit -F PATH 로 활용)")

    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="Git 변경 사항(git status / git diff)을 AI API에 보내 커밋 메시지와 PR 초안을 만듭니다.",
        epilog="API Key 설정: export AI_API_KEY=\"YOUR_KEY\"  (Windows PowerShell: $env:AI_API_KEY=\"YOUR_KEY\")",
    )
    parser.add_argument("--version", action="version", version=f"ai-gitgen {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="{commit,pr}")
    sub.required = True

    p_commit = sub.add_parser("commit", parents=[common], help="커밋 메시지 생성")
    p_commit.add_argument("--no-body", action="store_true", help="본문 없이 제목 1줄만 생성")

    p_pr = sub.add_parser("pr", parents=[common], help="PR 제목/본문 초안 생성")
    p_pr.add_argument("--base", metavar="BRANCH",
                      help="비교 기준 브랜치 (예: main). 지정 시 git diff BRANCH...HEAD 사용")
    return parser


def resolve_api_settings(args) -> tuple[str, str, str, str | None] | None:
    """(api_key, provider, model, base_url)을 정한다. API Key가 없으면 안내를 출력하고 None."""
    api_key = os.environ.get(ai_client.API_KEY_ENV, "").strip()
    if not api_key:
        log("ERROR", f"{ai_client.API_KEY_ENV} 환경변수가 설정되지 않았습니다.")
        print(f'## 예) export {ai_client.API_KEY_ENV}="YOUR_KEY"')
        print(f'##     (Windows PowerShell) $env:{ai_client.API_KEY_ENV}="YOUR_KEY"')
        print("##     API Key 없이 프롬프트만 확인하려면 --dry-run 옵션을 사용하세요.")
        return None
    base_url = (args.base_url or os.environ.get(ai_client.BASE_URL_ENV, "")).strip() or None
    if base_url is None and ai_client.is_gateway_key(api_key):
        log("ERROR", "코디세이 등에서 발급한 게이트웨이용 Key(sk-cody-...)는 AI 회사 공식 서버에서 쓸 수 없습니다.")
        print(f'## Key와 함께 안내받은 API 주소(base URL)를 {ai_client.BASE_URL_ENV} 환경변수로 지정하세요.')
        print(f'## 예) export {ai_client.BASE_URL_ENV}="https://안내받은-주소/v1"')
        print("##     또는 실행할 때 --base-url 옵션으로 지정할 수 있습니다.")
        return None
    provider = ai_client.detect_provider(api_key, args.provider or os.environ.get(ai_client.PROVIDER_ENV))
    model = args.model or os.environ.get(ai_client.MODEL_ENV) or ai_client.DEFAULT_MODELS[provider]
    ai_client.validate_params(provider, args.temperature, args.max_tokens)
    ai_client.endpoint_url(provider, model, base_url)  # 주소 형식 미리 검사
    return api_key, provider, model, base_url


def run(args) -> int:
    kind = args.command
    api = None
    if not args.dry_run:
        api = resolve_api_settings(args)
        if api is None:
            return 1

    # 1) Git 변경 사항 수집 --------------------------------------------------
    git_collector.ensure_repo_root()
    status = git_collector.collect_status()

    if kind == "commit" and not status.files:
        log("INFO", "변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.")
        return 0

    log("INFO", f"현재 브랜치: {status.branch}")
    log("INFO",
        f"Git status 수집 완료: {len(status.files)}개 파일 변경 감지 "
        f"(staged {len(status.staged)}, unstaged {len(status.unstaged)}, untracked {len(status.untracked)})")

    if kind == "commit":
        diff = git_collector.collect_commit_diff(status)
        if not status.staged:
            log("WARN", "스테이징된 변경이 없어 작업 트리 변경 기준으로 생성합니다. 커밋 전에 git add 가 필요합니다.")
    else:
        diff = git_collector.collect_pr_diff(status, args.base)

    if kind == "pr" and not diff.text.strip() and not status.files:
        log("INFO", "변경 사항이 없습니다. PR 초안을 생성하지 않고 종료합니다.")
        return 0
    log("INFO", f"Git diff 수집 완료: {diff.line_count}줄 (기준: {diff.source})")

    # 2) 컨벤션 + safe-mode ---------------------------------------------------
    conv = load_convention(args.convention, args.no_convention)
    if conv.is_custom:
        log("INFO", f"팀 컨벤션 적용: {conv.source}")

    policy = safety.build_policy(
        enabled=args.safe_mode,
        max_files=args.max_files,
        max_lines=args.max_lines,
        extra_patterns=args.mask_pattern,
        config=conv.safe_mode,
    )
    sanitized, report = safety.sanitize_diff(diff.text, policy)
    log("SAFE", report.summary())
    if not args.safe_mode:
        log("WARN", "safe-mode가 꺼져 있습니다. diff에 API Key/개인정보가 있으면 그대로 외부로 전송됩니다.")

    if kind == "commit" and status.staged:
        files_for_prompt = status.staged
    else:
        files_for_prompt = status.files
    paths = safety.mask_paths([f.path for f in files_for_prompt], policy)
    labels = [f"{f.label}: {p}" for f, p in zip(files_for_prompt, paths)]
    numstat = [
        f"- {p}: +{a} / -{d}"
        for (a, d, p) in diff.numstat
    ]
    numstat = safety.mask_paths(numstat, policy)
    changed_files = paths or safety.mask_paths([row[2] for row in diff.numstat], policy)

    include_body = kind == "commit" and not getattr(args, "no_body", False) and conv.commit_body
    if kind == "commit":
        system = prompts.build_commit_system_prompt(conv, include_body)
    else:
        system = prompts.build_pr_system_prompt(conv)
    user = prompts.build_user_prompt(kind, status, diff, sanitized, labels, numstat)

    # 3) dry-run: 프롬프트만 보여 주고 종료 -----------------------------------------
    if args.dry_run:
        print()
        print(formatter.frame("SYSTEM PROMPT", system))
        print()
        print(formatter.frame("USER PROMPT (AI에게 전송될 내용)", user))
        log("INFO", "--dry-run: AI API를 호출하지 않았습니다. (API 호출 0회)")
        return 0

    # 4) AI API 호출 ------------------------------------------------------------
    api_key, provider, model, base_url = api
    request = ai_client.AIRequest(provider, model, system, user, args.temperature, args.max_tokens, base_url)
    via = f", base_url={base_url}" if base_url else ""
    log("INFO", f"AI API 요청 중... (provider={provider}, model={model}, "
                f"temperature={args.temperature}, max_tokens={args.max_tokens}{via})")
    try:
        response = ai_client.generate(request, api_key, max_calls=args.max_calls,
                                      log=lambda m: print(m, flush=True))
    except AIAPIError as exc:
        calls = getattr(exc, "calls", 1)
        log("ERROR", f"AI API 호출 실패 — {exc}")
        log("INFO", f"AI API 호출 횟수: {calls}회")
        return 1
    log("INFO", f"AI API 호출 횟수: {response.calls}회 (최대 {args.max_calls}회)")
    if response.truncated:
        log("WARN", "응답이 --max-tokens 한도에 걸려 잘렸을 수 있습니다. 필요하면 --max-tokens 값을 늘리세요.")

    # 5) 검증/후처리 + 출력 -------------------------------------------------------
    if kind == "commit":
        result = formatter.finalize_commit(response.text, conv, include_body, changed_files)
        log("DONE", "커밋 메시지 생성 완료")
        output = result.text()
        print()
        print(formatter.frame("Commit Message", output))
    else:
        result = formatter.finalize_pr(response.text, conv, changed_files)
        log("DONE", "PR 초안 생성 완료")
        output = f"{result.title}\n\n{result.body_text()}"
        print()
        print(formatter.frame("PR Title", result.title))
        print()
        print(formatter.frame("PR Body", result.body_text()))

    print()
    print("---- 형식 검증 결과 ----")
    for check in result.checks:
        print(check.render())

    if args.save:
        with open(args.save, "w", encoding="utf-8") as fh:
            fh.write(output + "\n")
        log("INFO", f"결과를 파일로 저장했습니다: {args.save}")

    print()
    log("NOTE", "AI가 만든 초안입니다. 내용이 실제 변경과 맞는지 검토한 뒤 적용하세요.")
    if kind == "commit":
        tip = f"git commit -F {args.save}" if args.save else "git commit  (편집기에 위 메시지를 붙여넣기)"
        log("TIP", f"적용 방법: git add <파일> → {tip}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Windows 터미널 한글 깨짐 방지
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except GitGenError as exc:
        log("ERROR", str(exc))
        return exc.exit_code
    except KeyboardInterrupt:
        print()
        log("INFO", "사용자가 중단했습니다.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
