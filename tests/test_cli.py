"""main.py 전체 흐름 테스트. AI API 응답은 가짜(FakeOpener)로 대신한다."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main  # noqa: E402
from tests.helpers import FakeOpener, anthropic_reply, git, http_error, make_repo, write  # noqa: E402

COMMIT_JSON = '{"title": "feat(auth): 로그인 기능 추가", "body": ["auth.py에 login 함수 추가", "비밀번호 검증 로직 구현"]}'
PR_JSON = ('{"title": "feat: 로그인 기능 추가", "why": ["로그인 기능이 필요함"], '
           '"what": ["auth.py에 login 함수 추가"], "how_to_test": ["python -m unittest"]}')


class CLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = make_repo()
        self.dir = self.tmp.name
        write(self.dir, "README.md", "# demo\n")
        git(self.dir, "add", ".")
        git(self.dir, "commit", "-qm", "init")
        self.old_cwd = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.tmp.cleanup()

    def run_cli(self, argv, opener=None, env=None):
        env = {"AI_API_KEY": "sk-ant-test-key-123456"} if env is None else env
        out = io.StringIO()
        patches = [mock.patch.dict(os.environ, env, clear=False)]
        if "AI_API_KEY" not in env:
            os.environ.pop("AI_API_KEY", None)
        for name in ("AI_PROVIDER", "AI_MODEL", "AI_BASE_URL"):
            os.environ.pop(name, None)
        if opener is not None:
            patches.append(mock.patch("urllib.request.urlopen", opener))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            code = main.main(argv)
        return code, out.getvalue()

    def test_no_changes(self):
        code, out = self.run_cli(["commit"])
        self.assertEqual(code, 0)
        self.assertIn("변경 사항이 없습니다", out)

    def test_missing_api_key(self):
        write(self.dir, "auth.py", "def login(): pass\n")
        code, out = self.run_cli(["commit"], env={})
        self.assertEqual(code, 1)
        self.assertIn("[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.", out)
        self.assertIn('export AI_API_KEY="YOUR_KEY"', out)

    def test_commit_flow(self):
        write(self.dir, "auth.py", "def login():\n    return True\n")
        git(self.dir, "add", ".")
        opener = FakeOpener(anthropic_reply(COMMIT_JSON))
        code, out = self.run_cli(["commit", "--temperature", "0.2", "--max-tokens", "500", "--model", "my-model"], opener)
        self.assertEqual(code, 0, out)
        self.assertIn("[INFO] Git status 수집 완료: 1개 파일 변경 감지", out)
        self.assertIn("[INFO] AI API 호출 횟수: 1회", out)
        self.assertIn("Commit Message", out)
        self.assertIn("feat(auth): 로그인 기능 추가\n\n- auth.py에 login 함수 추가", out)
        body = opener.requests[0]["body"]
        self.assertEqual((body["model"], body["temperature"], body["max_tokens"]), ("my-model", 0.2, 500))

    def test_pr_flow_on_branch(self):
        git(self.dir, "checkout", "-qb", "feature/login")
        write(self.dir, "auth.py", "def login():\n    return True\n")
        git(self.dir, "add", ".")
        git(self.dir, "commit", "-qm", "wip")
        opener = FakeOpener(anthropic_reply(PR_JSON))
        code, out = self.run_cli(["pr"], opener)
        self.assertEqual(code, 0, out)
        self.assertIn("[INFO] 현재 브랜치: feature/login", out)
        self.assertIn("main...HEAD", out)
        for header in ("## Why", "## What", "## How to Test"):
            self.assertIn(header, out)
        self.assertIn("auth.py", opener.requests[0]["body"]["messages"][0]["content"])

    def test_api_failure_message(self):
        write(self.dir, "auth.py", "x = 1\n")
        opener = FakeOpener(http_error(401, "invalid x-api-key"))
        code, out = self.run_cli(["commit"], opener)
        self.assertEqual(code, 1)
        self.assertIn("[ERROR] AI API 호출 실패 — 인증 실패(HTTP 401)", out)

    def test_safe_mode_masks_prompt(self):
        write(self.dir, "config.py", 'KEY = "sk-ant-abcdefghijklmnop1234"\nEMAIL = "a@b.com"\n')
        git(self.dir, "add", ".")
        opener = FakeOpener(anthropic_reply(COMMIT_JSON), anthropic_reply(COMMIT_JSON))
        self.run_cli(["commit"], opener)
        sent_on = opener.requests[0]["body"]["messages"][0]["content"]
        self.assertNotIn("sk-ant-abcdefghijklmnop1234", sent_on)
        self.assertIn("[MASKED:anthropic_key]", sent_on)
        self.run_cli(["commit", "--no-safe-mode"], opener)
        self.assertIn("sk-ant-abcdefghijklmnop1234", opener.requests[1]["body"]["messages"][0]["content"])

    def test_convention_file_applied(self):
        write(self.dir, ".ai-gitgen.yml", "scope: required\ncommit_types: [feat, fix]\nrules:\n  - '제목 끝은 명사형'\n")
        write(self.dir, "auth.py", "x = 1\n")
        git(self.dir, "add", ".")
        code, out = self.run_cli(["commit", "--dry-run"], env={})
        self.assertEqual(code, 0)
        self.assertIn("팀 컨벤션 적용", out)
        self.assertIn("scope(변경된 모듈/폴더 이름)는 반드시 포함", out)
        self.assertIn("제목 끝은 명사형", out)
        self.assertIn("API 호출 0회", out)

    def test_gateway_key_requires_base_url(self):
        write(self.dir, "auth.py", "x = 1\n")
        code, out = self.run_cli(["commit"], env={"AI_API_KEY": "sk-cody-abc123"})
        self.assertEqual(code, 1)
        self.assertIn("AI_BASE_URL", out)

    def test_gateway_key_with_base_url(self):
        write(self.dir, "auth.py", "x = 1\n")
        git(self.dir, "add", ".")
        opener = FakeOpener({"choices": [{"message": {"content": COMMIT_JSON}, "finish_reason": "stop"}]})
        env = {"AI_API_KEY": "sk-cody-abc123", "AI_BASE_URL": "https://gw.example.com/v1"}
        code, out = self.run_cli(["commit"], opener, env=env)
        self.assertEqual(code, 0, out)
        self.assertEqual(opener.requests[0]["url"], "https://gw.example.com/v1/chat/completions")
        self.assertIn("base_url=https://gw.example.com/v1", out)

    def test_not_root(self):
        os.makedirs("sub", exist_ok=True)
        os.chdir("sub")
        code, out = self.run_cli(["commit"])
        self.assertEqual(code, 1)
        self.assertIn("프로젝트 루트가 아닙니다", out)


if __name__ == "__main__":
    unittest.main()
