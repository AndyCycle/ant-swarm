import json
from dataclasses import dataclass
from http.client import HTTPException
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Reply:
    text: str
    usage: dict[str, int] | None = None
    model: str | None = None
    finish_reason: str | None = None
    tool_calls: list[dict] | None = None


class Model(Protocol):
    def generate(self, messages: list[dict[str, str]]) -> Reply: ...


class ModelError(Exception):
    """A request failure with a short code suitable for run logs."""


class CompatibleModel:
    def __init__(self, base_url: str, model: str, *, api_key: str | None = None,
                 max_tokens: int = 192, timeout: float = 45, no_thinking: bool = False,
                 token_field: str = "max_tokens"):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.token_field = token_field
        self.timeout = timeout
        self.no_thinking = no_thinking

    def generate(self, messages: list[dict], *, tools: list[dict] | None = None,
                 tool_choice: str = "auto") -> Reply:
        payload = {"model": self.model, "messages": messages, self.token_field: self.max_tokens}
        if self.no_thinking:
            payload["thinking"] = {"type": "disabled"}
        if tools:
            payload.update(tools=tools, tool_choice=tool_choice)
        request = Request(self.url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        if self.api_key:
            request.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = json.load(response)
        except HTTPError as exc:
            exc.close()
            raise ModelError(f"http_{exc.code}") from None
        except (URLError, HTTPException, OSError):
            raise ModelError("network_error") from None
        except (ValueError, UnicodeError):
            raise ModelError("invalid_response") from None

        try:
            choice = body["choices"][0]
            message = choice["message"]
            content = message["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("invalid_response") from None
        usage = body.get("usage") or {}
        counts = {
            key: usage[key]
            for key in ("prompt_tokens", "completion_tokens", "total_tokens",
                        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
            if type(usage.get(key)) is int
        }
        return Reply(content if isinstance(content, str) else "", counts or None,
                     body.get("model"), choice.get("finish_reason"), message.get("tool_calls"))
