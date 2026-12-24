"""테스트 공용 도구: 임시 Git 저장소와 가짜 AI 서버 응답."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import urllib.error


def make_repo() -> tempfile.TemporaryDirectory:
    tmp = tempfile.TemporaryDirectory()
    git(tmp.name, "init", "-q", "-b", "main")
    git(tmp.name, "config", "user.email", "test@example.com")
    git(tmp.name, "config", "user.name", "tester")
    return tmp


def git(cwd: str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def write(cwd: str, path: str, content: str) -> None:
    full = os.path.join(cwd, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(content)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeOpener:
    """urllib.request.urlopen 대신 쓰는 가짜. 받은 요청을 기록하고 정해 둔 응답을 돌려준다."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        self.requests.append({"url": request.full_url, "headers": dict(request.header_items()), "body": body})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResponse(json.dumps(item).encode("utf-8"))


def anthropic_reply(text: str, stop: str = "end_turn") -> dict:
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop}


def http_error(code: int, message: str) -> urllib.error.HTTPError:
    payload = json.dumps({"error": {"message": message}}).encode("utf-8")
    return urllib.error.HTTPError("https://example", code, "error", {}, io.BytesIO(payload))
