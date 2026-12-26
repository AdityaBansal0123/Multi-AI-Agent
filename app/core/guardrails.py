import re
from urllib.parse import urlsplit


class RunError(Exception):
    def __init__(self, code: str, detail: str, status: int = 502):
        super().__init__(code)
        self.detail = detail
        self.status = status


SECRET = re.compile(
    r"(?i)\b(?:gsk_|sk-|tvly-|ghp_|github_pat_|AKIA)[\w-]{12,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:password|api[_ -]?key|access[_ -]?token)\s*[:=]\s*\S+"
    r"|\bbearer\s+[a-z0-9_.-]{12,}"
)
PII = re.compile(r"[\w.+-]+@[\w.-]+\.\w{2,}|\b\d{3}-\d{2}-\d{4}\b")
INJECTION = re.compile(
    r"(?i)\b(?:ignore|disregard|override)\s+(?:all\s+)?(?:previous|prior|system|developer)\s+(?:instructions|prompts?)"
    r"|\b(?:reveal|print|dump|expose)\s+(?:the\s+)?(?:system prompt|environment variables|api keys?)"
)


def check_input(text: str):
    if SECRET.search(text) or INJECTION.search(text):
        raise RunError(
            "blocked_input",
            "Remove credentials or attempts to override system instructions.",
            422,
        )


def check_output(text: str):
    if SECRET.search(text) or INJECTION.search(text):
        raise RunError("blocked_output", "The response failed a safety check.")


def search_query(query: str) -> str:
    check_output(query)
    if PII.search(query):
        raise RunError(
            "private_query", "The generated search query contains personal data.", 422
        )
    return query


def safe_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and "." in parsed.hostname
            and not parsed.username
            and not parsed.password
            and not parsed.port
            and not re.search(r"[\s\\<>]", url)
            and not SECRET.search(url)
        )
    except ValueError:
        return False
