"""프로그램 전체에서 쓰는 예외 클래스."""


class GitGenError(Exception):
    """사용자에게 보여 줄 메시지를 가진 기본 예외."""

    exit_code = 1


class GitError(GitGenError):
    """git 명령 실행 실패 또는 Git 저장소가 아닌 경우."""


class ConfigError(GitGenError):
    """환경변수, CLI 옵션, 컨벤션 파일 설정 오류."""

    exit_code = 2


class AIAPIError(GitGenError):
    """AI API 호출 실패 (네트워크, 인증, 요청 한도 등)."""

    def __init__(self, message, *, status=None, retryable=False, param_error=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.param_error = param_error
