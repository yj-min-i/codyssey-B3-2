"""모듈 단위 테스트 (실제 AI API는 호출하지 않는다).

실행: python -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gitgen import ai_client, formatter, git_collector, safety  # noqa: E402
from gitgen.convention import Convention, parse_simple_yaml  # noqa: E402
from gitgen.errors import AIAPIError, ConfigError  # noqa: E402
from tests.helpers import FakeOpener, anthropic_reply, git, http_error, make_repo, write  # noqa: E402


class GitStatusParseTest(unittest.TestCase):
    def test_branch_and_states(self):
        out = "## feature/x...origin/feature/x [ahead 1]\nM  a.py\n M b.py\n?? new.txt\nR  old.py -> new.py\n"
        info = git_collector.parse_status(out)
        self.assertEqual(info.branch, "feature/x")
        self.assertEqual([f.path for f in info.staged], ["a.py", "new.py"])
        self.assertEqual([f.path for f in info.unstaged], ["b.py"])
        self.assertEqual([f.path for f in info.untracked], ["new.txt"])

    def test_no_commits(self):
        info = git_collector.parse_status("## No commits yet on main\nA  a.py\n")
        self.assertEqual(info.branch, "main")
        self.assertFalse(info.has_commits)

    def test_branch_with_dot(self):
        self.assertEqual(git_collector.parse_status("## release/1.2\n").branch, "release/1.2")


class GitCollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = make_repo()
        self.dir = self.tmp.name
        write(self.dir, "app.py", "print('a')\n")
        git(self.dir, "add", ".")
        git(self.dir, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def test_staged_preferred(self):
        write(self.dir, "app.py", "print('b')\n")
        write(self.dir, "other.py", "x = 1\n")
        git(self.dir, "add", "app.py")
        status = git_collector.collect_status(self.dir)
        diff = git_collector.collect_commit_diff(status, self.dir)
        self.assertIn("staged", diff.source)
        self.assertIn("print('b')", diff.text)
        self.assertEqual([r[2] for r in diff.numstat], ["app.py"])

    def test_pr_diff_against_main(self):
        git(self.dir, "checkout", "-qb", "feature/y")
        write(self.dir, "feature.py", "def f():\n    return 1\n")
        git(self.dir, "add", ".")
        git(self.dir, "commit", "-qm", "feat")
        status = git_collector.collect_status(self.dir)
        diff = git_collector.collect_pr_diff(status, None, self.dir)
        self.assertTrue(diff.source.startswith("main...HEAD"))
        self.assertIn("feature.py", diff.text)

    def test_not_repo_root(self):
        sub = os.path.join(self.dir, "sub")
        os.makedirs(sub)
        with self.assertRaises(git_collector.GitError):
            git_collector.ensure_repo_root(sub)


class SafetyTest(unittest.TestCase):
    DIFF = (
        "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n"
        '+OPENAI = "sk-proj-abcdefghijklmnopqrstuvwxyz0123"\n'
        "+mail = 'kim@example.com'\n+phone = '010-1234-5678'\n+password = hunter22\n"
        "diff --git a/.env b/.env\n+TOKEN=abc\n"
    )

    def test_mask_and_exclude(self):
        policy = safety.build_policy(True)
        text, report = safety.sanitize_diff(self.DIFF, policy)
        for secret in ("sk-proj-", "kim@example.com", "010-1234-5678", "hunter22", "TOKEN=abc"):
            self.assertNotIn(secret, text)
        self.assertEqual(report.excluded_files, [".env"])
        self.assertEqual(report.masked["openai_key"], 1)
        self.assertEqual(report.masked["secret_assignment"], 1)

    def test_off_sends_everything(self):
        text, report = safety.sanitize_diff(self.DIFF, safety.build_policy(False))
        self.assertEqual(text, self.DIFF)
        self.assertIn("OFF", report.summary())

    def test_limits(self):
        diff = "".join(f"diff --git a/f{i}.py b/f{i}.py\n" + "+x\n" * 30 for i in range(5))
        policy = safety.build_policy(True, max_files=2, max_lines=40)
        text, report = safety.sanitize_diff(diff, policy)
        self.assertEqual(report.sent_files, 2)
        self.assertLessEqual(report.sent_lines, 40)
        self.assertEqual(report.omitted_files, ["f2.py", "f3.py", "f4.py"])
        self.assertTrue(report.truncated)

    def test_line_budget_shared_fairly(self):
        big = "diff --git a/big.py b/big.py\n" + "+x\n" * 500
        small = "diff --git a/small.py b/small.py\n" + "+y\n" * 9
        text, report = safety.sanitize_diff(big + small, safety.build_policy(True, max_lines=100))
        self.assertEqual(report.sent_files, 2)
        self.assertIn("small.py", text)
        self.assertEqual(report.sent_lines, 100)

    def test_custom_pattern_from_cli_and_config(self):
        policy = safety.build_policy(True, extra_patterns=[r"student_id=\b20\d{8}\b"],
                                     config={"mask_patterns": {"name": "홍길동"}})
        counter = Counter()
        out = safety.mask_text("id 2026014975 by 홍길동", policy, counter)
        self.assertEqual(out, "id [MASKED:student_id] by [MASKED:name]")

    def test_invalid_regex(self):
        with self.assertRaises(ConfigError):
            safety.build_policy(True, extra_patterns=["bad=("])


class FormatterTest(unittest.TestCase):
    def test_commit_json_in_code_fence(self):
        raw = '```json\n{"title": "feat: 로그인 추가.", "body": ["- auth.py에 로그인 함수 추가"]}\n```'
        res = formatter.finalize_commit(raw, Convention(), True, ["auth.py"])
        self.assertEqual(res.title, "feat: 로그인 추가")
        self.assertEqual(res.body, ["auth.py에 로그인 함수 추가"])
        self.assertTrue(all(c.ok for c in res.checks))

    def test_commit_title_truncated_to_72(self):
        raw = '{"title": "feat: ' + "아주 긴 제목 " * 20 + '", "body": []}'
        res = formatter.finalize_commit(raw, Convention(), True, ["a.py"])
        self.assertLessEqual(len(res.title), 72)
        self.assertEqual(res.body, ["변경 파일: a.py"])

    def test_commit_body_adds_file_mention(self):
        raw = '{"title": "fix: 버그 수정", "body": ["예외 처리 보강"]}'
        res = formatter.finalize_commit(raw, Convention(), True, ["src/db.py"])
        self.assertIn("변경 파일: src/db.py", res.body)

    def test_truncated_json_salvaged(self):
        raw = '{"title": "feat: 로그인 추가", "body": ["auth.py에 login 함수 추가", "비밀번'
        res = formatter.finalize_commit(raw, Convention(), True, ["auth.py"])
        self.assertEqual(res.title, "feat: 로그인 추가")
        self.assertEqual(res.body, ["auth.py에 login 함수 추가"])
        self.assertTrue(any("끊겨" in c.message for c in res.checks))

    def test_truncated_pr_salvaged(self):
        raw = '{"title": "docs: README 보완", "why": ["예시 부족"], "what": ["README.md 수정"], "how_to'
        res = formatter.finalize_pr(raw, Convention(), ["README.md"])
        self.assertEqual(res.title, "docs: README 보완")
        self.assertEqual(res.sections["Why"], ["예시 부족"])
        self.assertIn("How to Test", res.sections)

    def test_non_json_fallback(self):
        res = formatter.finalize_commit("docs: README 보완\n\n- 설치 방법 추가", Convention(), True, ["README.md"])
        self.assertEqual(res.title, "docs: README 보완")

    def test_pr_sections_always_present(self):
        raw = '{"title": "feat: 기능", "why": [], "what": ["a.py 변경"], "how_to_test": "python main.py pr"}'
        res = formatter.finalize_pr(raw, Convention(), ["a.py"])
        body = res.body_text()
        for header in ("## Why", "## What", "## How to Test"):
            self.assertIn(header, body)
        self.assertIn("- python main.py pr", body)

    def test_pr_title_80(self):
        raw = '{"title": "' + "x" * 120 + '", "why": ["a"], "what": ["b"], "how_to_test": ["c"]}'
        self.assertLessEqual(len(formatter.finalize_pr(raw, Convention(), []).title), 80)

    def test_pr_checklist_from_convention(self):
        conv = Convention(source="x", pr_checklist=["테스트 통과"], pr_extra_sections=["Screenshots"])
        raw = '{"title": "t", "why": ["a"], "what": ["b"], "how_to_test": ["c"], "extra": {"Screenshots": ["없음"]}}'
        body = formatter.finalize_pr(raw, conv, []).body_text()
        self.assertIn("## Screenshots\n- 없음", body)
        self.assertIn("- [ ] 테스트 통과", body)


class AIClientTest(unittest.TestCase):
    def req(self, provider="anthropic", temperature=0.3):
        return ai_client.AIRequest(provider, "m", "sys", "user", temperature, 300)

    def test_detect_provider(self):
        self.assertEqual(ai_client.detect_provider("sk-ant-xxx", None), "anthropic")
        self.assertEqual(ai_client.detect_provider("sk-proj-xxx", None), "openai")
        self.assertEqual(ai_client.detect_provider("AIzaXXX", None), "gemini")
        self.assertEqual(ai_client.detect_provider("whatever", "claude"), "anthropic")
        with self.assertRaises(ConfigError):
            ai_client.detect_provider("unknown", None)

    def test_request_shapes(self):
        for provider, key_header in (("anthropic", "X-api-key"), ("openai", "Authorization"), ("gemini", "X-goog-api-key")):
            url, headers, body = ai_client.build_http_request(self.req(provider), "KEY")
            self.assertTrue(url.startswith("https://"))
            self.assertIn(key_header.lower(), {k.lower() for k in headers})
        _, _, body = ai_client.build_http_request(self.req("openai"), "KEY")
        self.assertEqual(body["max_completion_tokens"], 300)
        self.assertEqual(body["temperature"], 0.3)

    def test_base_url_gateway(self):
        url = ai_client.endpoint_url("openai", "m", "https://gw.example.com/v1/")
        self.assertEqual(url, "https://gw.example.com/v1/chat/completions")
        full = "https://gw.example.com/v1/chat/completions"
        self.assertEqual(ai_client.endpoint_url("openai", "m", full), full)
        self.assertEqual(ai_client.endpoint_url("anthropic", "m", None), "https://api.anthropic.com/v1/messages")
        with self.assertRaises(ConfigError):
            ai_client.endpoint_url("openai", "m", "gw.example.com")
        req = ai_client.AIRequest("openai", "m", "s", "u", 0.3, 300, "https://gw.example.com/v1")
        opener = FakeOpener({"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})
        ai_client.generate(req, "sk-cody-x", opener=opener)
        self.assertEqual(opener.requests[0]["url"], "https://gw.example.com/v1/chat/completions")

    def test_success_one_call(self):
        opener = FakeOpener(anthropic_reply('{"title": "t"}'))
        res = ai_client.generate(self.req(), "KEY", opener=opener)
        self.assertEqual(res.calls, 1)
        self.assertEqual(opener.requests[0]["body"]["model"], "m")

    def test_auth_error_no_retry(self):
        opener = FakeOpener(http_error(401, "invalid x-api-key"))
        with self.assertRaises(AIAPIError) as ctx:
            ai_client.generate(self.req(), "KEY", opener=opener)
        self.assertIn("인증 실패", str(ctx.exception))
        self.assertEqual(len(opener.requests), 1)

    def test_temperature_unsupported_retry_once(self):
        opener = FakeOpener(http_error(400, "Unsupported value: 'temperature'"), anthropic_reply("{}"))
        res = ai_client.generate(self.req(), "KEY", opener=opener, log=lambda m: None)
        self.assertEqual(res.calls, 2)
        self.assertTrue(res.dropped_temperature)
        self.assertNotIn("temperature", opener.requests[1]["body"])

    def test_max_calls_one(self):
        opener = FakeOpener(http_error(500, "overloaded"), anthropic_reply("{}"))
        with self.assertRaises(AIAPIError):
            ai_client.generate(self.req(), "KEY", max_calls=1, opener=opener)
        self.assertEqual(len(opener.requests), 1)

    def test_network_error(self):
        import urllib.error
        opener = FakeOpener(urllib.error.URLError("no route"))
        with self.assertRaises(AIAPIError) as ctx:
            ai_client.generate(self.req(), "KEY", max_calls=1, opener=opener)
        self.assertIn("네트워크 오류", str(ctx.exception))

    def test_key_masked_in_error(self):
        opener = FakeOpener(http_error(400, "bad key sk-ant-SECRETSECRET"))
        with self.assertRaises(AIAPIError) as ctx:
            ai_client.generate(self.req(), "sk-ant-SECRETSECRET", opener=opener)
        self.assertNotIn("SECRETSECRET", str(ctx.exception))

    def test_param_validation(self):
        with self.assertRaises(ConfigError):
            ai_client.validate_params("anthropic", 1.5, 500)
        with self.assertRaises(ConfigError):
            ai_client.validate_params("openai", 0.5, 10)


class ConventionParserTest(unittest.TestCase):
    def test_parse(self):
        text = """
# 주석
language: ko
commit_types: [feat, fix, docs]
scope: required
commit_title_max: 50
rules:
  - "제목은 '~ 추가/수정' 형태"
  - 'PR 본문은 존댓말'   # 끝 주석
safe_mode:
  max_files: 5
  exclude_files:
    - '*.csv'
  mask_patterns:
    student_id: '\\b20\\d{8}\\b'
"""
        data = parse_simple_yaml(text)
        self.assertEqual(data["commit_types"], ["feat", "fix", "docs"])
        self.assertEqual(data["rules"][1], "PR 본문은 존댓말")
        self.assertEqual(data["safe_mode"]["max_files"], 5)
        self.assertEqual(data["safe_mode"]["exclude_files"], ["*.csv"])
        self.assertEqual(data["safe_mode"]["mask_patterns"]["student_id"], r"\b20\d{8}\b")


if __name__ == "__main__":
    unittest.main()
