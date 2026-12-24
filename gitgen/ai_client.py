"""AI API를 REST(HTTP POST + JSON) 방식으로 호출한다.

외부 SDK 없이 표준 라이브러리 `urllib`만 사용해서
'요청 구성 → 전송 → 응답 파싱 → 오류 처리' 흐름이 코드에 그대로 보이도록 했다.
지원: Anthropic(Claude), OpenAI(GPT), Google Gemini
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .errors import AIAPIError, ConfigError

API_KEY_ENV = "AI_API_KEY"
PROVIDER_ENV = "AI_PROVIDER"
MODEL_ENV = "AI_MODEL"
BASE_URL_ENV = "AI_BASE_URL"

DEFAULT_MODELS = {
    "anthropic": "claude-haiku-4-5",
    "openai": "gpt-4.1-mini",
    "gemini": "gemini-3.5-flash-lite",
}
PROVIDERS = tuple(DEFAULT_MODELS)
TIMEOUT_SECONDS = 60


@dataclass
class AIRequest:
    provider: str
    model: str
    system: str
    user: str
    temperature: float | None
    max_tokens: int
    base_url: str | None = None  # 교육기관/사내 게이트웨이 주소 (없으면 각 제공자 공식 주소)


@dataclass
class AIResponse:
    text: str
    truncated: bool  # max_tokens에 걸려 응답이 중간에 끊겼는지
    calls: int  # 실제 API 호출 횟수
    dropped_temperature: bool = False


def detect_provider(api_key: str, explicit: str | None) -> str:
    """--provider / AI_PROVIDER가 없으면 API Key 앞부분으로 제공자를 추정한다."""
    if explicit:
        provider = explicit.strip().lower()
        aliases = {"claude": "anthropic", "gpt": "openai", "google": "gemini"}
        provider = aliases.get(provider, provider)
        if provider not in PROVIDERS:
            raise ConfigError(f"지원하지 않는 provider입니다: {explicit} (사용 가능: {', '.join(PROVIDERS)})")
        return provider
    if api_key.startswith("sk-ant-"):
        return "anthropic"
    if api_key.startswith("AIza"):
        return "gemini"
    if api_key.startswith("sk-"):
        return "openai"
    raise ConfigError(
        "API Key 형식으로 AI 제공자를 알 수 없습니다.\n"
        "        --provider anthropic|openai|gemini 옵션이나 AI_PROVIDER 환경변수를 지정하세요."
    )


def validate_params(provider: str, temperature: float, max_tokens: int) -> None:
    upper = 1.0 if provider == "anthropic" else 2.0
    if not 0.0 <= temperature <= upper:
        raise ConfigError(f"--temperature는 0.0~{upper} 사이여야 합니다 ({provider}). 입력값: {temperature}")
    if not 64 <= max_tokens <= 8192:
        raise ConfigError(f"--max-tokens는 64~8192 사이여야 합니다. 입력값: {max_tokens}")


def is_gateway_key(api_key: str) -> bool:
    """제공자 공식 Key가 아니라 게이트웨이(중계 서버)용으로 발급된 Key인지 추정한다.

    예: 코디세이에서 받은 `sk-cody-...` Key는 OpenAI 공식 서버가 아니라
    코디세이 게이트웨이 주소로 보내야 한다.
    """
    return api_key.startswith("sk-cody")


def endpoint_url(provider: str, model: str, base_url: str | None) -> str:
    """요청을 보낼 주소. base_url이 있으면 그 주소를 기준으로 경로를 붙인다.

    base_url은 보통 '/v1'로 끝나는 주소(예: https://gateway.example.com/v1)를 넣는다.
    전체 주소(…/chat/completions 등)를 넣어도 그대로 사용한다.
    """
    official = {
        "anthropic": "https://api.anthropic.com/v1",
        "openai": "https://api.openai.com/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta",
    }
    paths = {
        "anthropic": "/messages",
        "openai": "/chat/completions",
        "gemini": f"/models/{model}:generateContent",
    }
    base = (base_url or official[provider]).strip().rstrip("/")
    if not base.startswith(("https://", "http://")):
        raise ConfigError(f"AI_BASE_URL은 https:// 로 시작하는 주소여야 합니다: {base_url}")
    if base.endswith(paths[provider]) or base.endswith(":generateContent"):
        return base
    return base + paths[provider]


def mask_key(text: str, api_key: str) -> str:
    """오류 메시지에 API Key가 섞여 출력되지 않도록 가린다."""
    if api_key and api_key in text:
        text = text.replace(api_key, api_key[:6] + "****")
    return text


# ---------------------------------------------------------------- 요청 만들기

def build_http_request(req: AIRequest, api_key: str) -> tuple[str, dict, dict]:
    """(URL, 헤더, JSON 바디)를 만든다."""
    if req.provider == "anthropic":
        body = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "system": req.system,
            "messages": [{"role": "user", "content": req.user}],
        }
        if req.temperature is not None:
            body["temperature"] = req.temperature
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        return endpoint_url("anthropic", req.model, req.base_url), headers, body

    if req.provider == "openai":
        body = {
            "model": req.model,
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.user},
            ],
            "max_completion_tokens": req.max_tokens,
        }
        if req.temperature is not None:
            body["temperature"] = req.temperature
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        return endpoint_url("openai", req.model, req.base_url), headers, body

    if req.provider == "gemini":
        config: dict = {"maxOutputTokens": req.max_tokens, "responseMimeType": "application/json"}
        if req.temperature is not None:
            config["temperature"] = req.temperature
        body = {
            "systemInstruction": {"parts": [{"text": req.system}]},
            "contents": [{"role": "user", "parts": [{"text": req.user}]}],
            "generationConfig": config,
        }
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        url = endpoint_url("gemini", req.model, req.base_url)
        return url, headers, body

    raise ConfigError(f"지원하지 않는 provider입니다: {req.provider}")


# ---------------------------------------------------------------- 응답 해석

def parse_response(provider: str, data: dict) -> tuple[str, bool]:
    """(생성된 텍스트, 잘림 여부)를 꺼낸다."""
    try:
        if provider == "anthropic":
            text = "".join(block.get("text", "") for block in data["content"] if block.get("type") == "text")
            return text, data.get("stop_reason") == "max_tokens"
        if provider == "openai":
            choice = data["choices"][0]
            return choice["message"].get("content") or "", choice.get("finish_reason") == "length"
        if provider == "gemini":
            candidate = data["candidates"][0]
            parts = candidate.get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            return text, candidate.get("finishReason") == "MAX_TOKENS"
    except (KeyError, IndexError, TypeError) as exc:
        raise AIAPIError(f"AI API 응답 형식을 해석할 수 없습니다: {str(data)[:300]}") from exc
    raise ConfigError(f"지원하지 않는 provider입니다: {provider}")


def _error_detail(raw: str) -> str:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return raw.strip()[:300]
    if isinstance(data, list) and data:
        data = data[0]
    err = data.get("error", data) if isinstance(data, dict) else data
    if isinstance(err, dict):
        return str(err.get("message") or err.get("type") or err)[:300]
    return str(err)[:300]


def _http_error(status: int, detail: str) -> AIAPIError:
    low = detail.lower()
    param_error = status == 400 and "temperature" in low
    if status in (401, 403):
        msg = f"인증 실패(HTTP {status}): API Key가 올바른지, 사용 권한/결제 상태가 정상인지 확인하세요."
    elif status == 404:
        msg = "모델 또는 주소를 찾을 수 없습니다(HTTP 404): --model 값이 올바른지 확인하세요."
    elif status == 429:
        msg = "요청 한도 초과(HTTP 429): 잠시 후 다시 시도하거나 사용량/결제 한도를 확인하세요."
    elif status >= 500:
        msg = f"AI 서버 오류(HTTP {status}): 제공자 쪽 일시적 문제일 수 있습니다."
    else:
        msg = f"잘못된 요청(HTTP {status}): 모델 이름, --temperature, --max-tokens 값을 확인하세요."
    return AIAPIError(f"{msg}\n        서버 응답: {detail}", status=status,
                      retryable=status >= 500, param_error=param_error)


def send_once(req: AIRequest, api_key: str, opener=None) -> tuple[str, bool]:
    opener = opener or urllib.request.urlopen
    url, headers, body = build_http_request(req, api_key)
    http_req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with opener(http_req, timeout=TIMEOUT_SECONDS) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = _error_detail(exc.read().decode("utf-8", errors="replace"))
        raise _http_error(exc.code, mask_key(detail, api_key)) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise AIAPIError(f"요청 시간 초과({TIMEOUT_SECONDS}초): 네트워크 상태를 확인하세요.", retryable=True) from None
        raise AIAPIError(f"네트워크 오류: AI 서버에 연결할 수 없습니다. 인터넷 연결/프록시를 확인하세요. ({exc.reason})") from None
    except (socket.timeout, TimeoutError):
        raise AIAPIError(f"요청 시간 초과({TIMEOUT_SECONDS}초): 네트워크 상태를 확인하세요.", retryable=True) from None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise AIAPIError(f"AI API 응답이 JSON이 아닙니다: {raw[:200]}") from exc
    return parse_response(req.provider, data)


def generate(req: AIRequest, api_key: str, max_calls: int = 2, opener=None, log=print) -> AIResponse:
    """AI API를 호출한다. 비용 보호를 위해 1회 실행당 최대 max_calls(1~2)회만 호출한다.

    재시도는 아래 두 경우에만 1번 한다.
    - 모델이 temperature를 지원하지 않는다는 400 오류 → temperature를 빼고 다시 요청
    - 서버 오류(5xx) 또는 시간 초과 → 2초 후 다시 요청
    인증 실패(401/403), 모델 없음(404), 한도 초과(429)는 다시 보내도 같으므로 바로 종료한다.
    """
    max_calls = max(1, min(2, max_calls))
    calls = 0
    dropped = False
    while True:
        calls += 1
        try:
            text, truncated = send_once(req, api_key, opener)
            return AIResponse(text=text, truncated=truncated, calls=calls, dropped_temperature=dropped)
        except AIAPIError as exc:
            exc.calls = calls  # type: ignore[attr-defined]
            if calls >= max_calls:
                raise
            if exc.param_error and req.temperature is not None:
                log("[WARN] 이 모델은 temperature 설정을 받지 않습니다. temperature 없이 1회 재요청합니다.")
                req.temperature = None
                dropped = True
                continue
            if exc.retryable:
                log("[WARN] 일시적 오류로 2초 후 1회 재요청합니다.")
                time.sleep(2)
                continue
            raise
