"""
llm.py — the single place that talks to Groq.

Every other module calls chat() / stream() / chat_json() so that the API key,
model name, retries, reasoning settings and error translation live in one spot.
"""

import json
import logging
import os
from typing import Iterator

from dotenv import load_dotenv

from errors import AppError

load_dotenv()
logger = logging.getLogger(__name__)

GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "low")


class LLMError(AppError):
    """The language-model service failed. The message is safe to show to users."""

    status_code = 502


_client = None


def _api_key() -> str:
    # Strip whitespace/quotes that often sneak in when pasting keys into hosting dashboards.
    return (os.getenv("GROQ_API_KEY") or "").strip().strip('"').strip("'")


def is_configured() -> bool:
    return bool(_api_key())


def get_client():
    global _client
    if _client is None:
        key = _api_key()
        if not key:
            raise LLMError(
                "GROQ_API_KEY is not configured on the server, so AI features are unavailable.",
                status_code=503,
            )
        from groq import Groq

        _client = Groq(api_key=key, timeout=60.0, max_retries=3)
    return _client


def _extras() -> dict:
    """gpt-oss models 'think' before answering; keep that short and hide it."""
    if GROQ_MODEL.startswith("openai/gpt-oss"):
        return {"reasoning_effort": REASONING_EFFORT, "include_reasoning": False}
    return {}


def _translate(exc: BaseException, operation: str) -> LLMError:
    """Convert SDK exceptions into clean errors without leaking keys or prompts."""
    import groq

    logger.error("[Groq] %s failed: %s: %s", operation, type(exc).__name__, exc)
    if isinstance(exc, groq.AuthenticationError):
        return LLMError("The AI service rejected the API key. Check GROQ_API_KEY.", 503)
    if isinstance(exc, groq.RateLimitError):
        return LLMError("The AI service is busy (rate limit reached). Please wait a moment and try again.", 429)
    if isinstance(exc, groq.APITimeoutError):
        return LLMError("The AI service took too long to respond. Please try again.", 504)
    if isinstance(exc, groq.APIConnectionError):
        return LLMError("Could not reach the AI service. Please try again shortly.", 502)
    return LLMError("The AI service returned an error. Please try again.", 502)


def chat(
    messages: list[dict],
    *,
    max_tokens: int = 512,
    temperature: float = 0.0,
    operation: str = "chat",
) -> str:
    """Return the model's text reply. Raises LLMError on failure."""
    import groq

    client = get_client()
    extras = _extras()
    for _ in range(3):
        kwargs = dict(model=GROQ_MODEL, messages=messages, temperature=temperature, max_tokens=max_tokens)
        if extras:
            kwargs["extra_body"] = extras
        try:
            response = client.chat.completions.create(**kwargs)
        except groq.BadRequestError as exc:
            if extras:  # model does not support the reasoning options -> retry without them
                logger.warning("[Groq] Retrying %s without reasoning options: %s", operation, exc)
                extras = {}
                continue
            raise _translate(exc, operation) from exc
        except Exception as exc:
            raise _translate(exc, operation) from exc

        choice = response.choices[0]
        text = (choice.message.content or "").strip()
        if text or choice.finish_reason != "length":
            return text
        # Reasoning used up the whole token budget: retry once with more room.
        max_tokens = min(max_tokens * 2, 4096)
    return ""


def stream(
    messages: list[dict],
    *,
    max_tokens: int = 1024,
    temperature: float = 0.0,
    operation: str = "stream",
) -> Iterator[str]:
    """Yield answer tokens as they arrive. Raises LLMError on failure."""
    import groq

    client = get_client()
    extras = _extras()
    response = None
    while response is None:
        kwargs = dict(
            model=GROQ_MODEL, messages=messages, temperature=temperature,
            max_tokens=max_tokens, stream=True,
        )
        if extras:
            kwargs["extra_body"] = extras
        try:
            response = client.chat.completions.create(**kwargs)
        except groq.BadRequestError as exc:
            if extras:
                extras = {}
                continue
            raise _translate(exc, operation) from exc
        except Exception as exc:
            raise _translate(exc, operation) from exc

    try:
        for chunk in response:
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            token = choices[0].delta.content or ""
            if token:
                yield token
    except Exception as exc:
        raise _translate(exc, operation) from exc
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover - best effort cleanup
                pass


def extract_json(text: str):
    """Find and parse the first JSON object/array in a model reply, or return None."""
    decoder = json.JSONDecoder()
    fallback = None
    for index, char in enumerate(text or ""):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(text[index:])
            except ValueError:
                continue
            # Skip stray fragments such as "[1]" that models sometimes write before the real answer.
            if isinstance(value, dict) or (isinstance(value, list) and value and all(isinstance(v, dict) for v in value)):
                return value
            if fallback is None:
                fallback = value
    return fallback


def chat_json(messages: list[dict], *, max_tokens: int = 400, operation: str = "chat_json"):
    """Like chat(), but parse a JSON reply. Returns None if it is not valid JSON."""
    return extract_json(chat(messages, max_tokens=max_tokens, operation=operation))
