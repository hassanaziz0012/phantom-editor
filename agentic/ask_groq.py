"""
Generic Groq Structured Output Client.

Provides structured completion capabilities using Groq's JSON Schema / Structured Outputs API
with support for Pydantic models and raw schemas, strict mode validation, and automated
schema normalization.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Type, TypeVar, Union


from agentic.schema_utils import build_messages, json_schema_response_format, parse_structured_response
from shared.groq_keys import KeyPool, add_vault_keys, groq_clients, is_dead_key, retry_after
from shared.lazy import lazy

if TYPE_CHECKING:
    from groq import Groq
    from pydantic import BaseModel

groq = lazy("groq")

logger = logging.getLogger("phantom.agentic.groq")

T = TypeVar("T", bound="BaseModel")

MAX_ATTEMPTS = 3
REQUEST_TIMEOUT_SECONDS = 120.0


def ask_groq(
    system_prompt: str,
    user_prompt: Union[str, List[Dict[str, str]]],
    schema: Union[Type[T], Dict[str, Any]],
    model: str = "openai/gpt-oss-120b",
    schema_name: str = "structured_response",
    temperature: float = 0.2,
    strict: bool = True,
    max_tokens: Optional[int] = None,
    client: Optional[Groq] = None,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> Union[T, Dict[str, Any]]:
    """
    Queries Groq with structured output schema and returns either a validated Pydantic model
    instance or a parsed JSON dictionary.

    Args:
        system_prompt: The system message defining model behavior and instructions.
        user_prompt: The user prompt string or a list of message dicts.
        schema: Either a Pydantic BaseModel subclass or a JSON schema dictionary.
        model: Groq model identifier (default: "openai/gpt-oss-120b").
        schema_name: Name of the schema in response_format (default: "structured_response").
        temperature: Sampling temperature (default: 0.2 for deterministic extraction).
        strict: Whether to enforce strict mode constrained decoding (default: True).
        max_tokens: Maximum tokens in response.
        client: Optional pre-configured Groq client instance.
        timeout: Per-request timeout in seconds. A rate-limited key is swapped for a free one. If none is
            free, the request waits. Such waits, connection errors and 5xx answers are
            retried up to 3 times with backoff; other errors fail at once.

    Returns:
        Instance of Pydantic model (if BaseModel subclass was passed as schema) or parsed Dict.
    """
    if client is None:
        clients = groq_clients(timeout)
        if not clients:
            raise ValueError("GROQ_API_KEY environment variable is not set.")
    else:
        clients = [client]
    pool = KeyPool(clients)

    create_kwargs: Dict[str, Any] = {
        "model": model,
        "messages": build_messages(system_prompt, user_prompt),
        "response_format": json_schema_response_format(schema, schema_name, strict),
        "temperature": temperature,
    }
    if max_tokens is not None:
        create_kwargs["max_tokens"] = max_tokens

    create_kwargs["timeout"] = timeout

    attempt = 1
    while True:
        key, wait = pool.pick()
        if wait:
            time.sleep(wait)
        try:
            response = pool.clients[key].chat.completions.create(**create_kwargs)
            break
        except Exception as exc:
            limited = isinstance(exc, groq.RateLimitError)
            if not (limited or is_dead_key(exc)
                    or isinstance(exc, (groq.APIConnectionError, groq.InternalServerError))):
                raise
            delay = max(float(2 ** attempt), retry_after(exc) or 0.0)
            if limited or is_dead_key(exc):
                pool.block(key, delay if limited else float("inf"))
                _, wait = pool.pick()
                if wait == 0:
                    logger.warning("Groq %s on key %d, switching to another key...", type(exc).__name__, key + 1)
                    continue
                if wait == float("inf"):
                    raise
                delay = 0.0  # the next round waits for the first key to come free
            if attempt == MAX_ATTEMPTS:
                raise
            logger.warning("Groq %s, retrying in %.0fs (%d/%d)...", type(exc).__name__, delay or wait, attempt,
                           MAX_ATTEMPTS - 1)
            time.sleep(delay)
            attempt += 1

    content = response.choices[0].message.content if response.choices else None
    if not content or not content.strip():
        raise RuntimeError(f"Groq ({model}) returned an empty reply.")
    return parse_structured_response(content, schema)


if __name__ == "__main__":
    add_vault_keys()
    # Self-test when run directly
    print("Testing ask_groq with a sample Pydantic model...")

    from pydantic import BaseModel

    class SentimentTest(BaseModel):
        sentiment: str
        confidence: float
        summary: str

    res = ask_groq(
        system_prompt="You are a sentiment analyzer. Return structured JSON.",
        user_prompt="I really enjoyed the latest release! The performance improvements are impressive.",
        schema=SentimentTest,
        model="openai/gpt-oss-120b",
    )
    print("Success! Result:")
    print(res)
