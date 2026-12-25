"""
Generic OpenRouter Structured Output Client.

Provides structured completion capabilities using OpenRouter's JSON Schema / Structured Outputs API
with support for Pydantic models and raw schemas, strict mode validation, and automated
schema normalization.
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Type, TypeVar, Union

from agentic.schema_utils import build_messages, json_schema_response_format, parse_structured_response
from shared.lazy import lazy

if TYPE_CHECKING:
    from pydantic import BaseModel

requests = lazy("requests")

logger = logging.getLogger("phantom.agentic.openrouter")

T = TypeVar("T", bound="BaseModel")

OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it:free"

# Attempts per key for timeouts, connection errors and 5xx answers
MAX_ATTEMPTS = 3
# How long a key rests after a 429 that gave no Retry-After
DEFAULT_COOLDOWN_SECONDS = 60.0

# key name -> time.monotonic() until which that key is skipped after a 429
_KEY_COOLDOWN_UNTIL: Dict[str, float] = {}


def _retry_after(response: requests.Response) -> Optional[float]:
    """Seconds from a Retry-After header, or None."""
    try:
        return max(0.0, float(response.headers.get("Retry-After", "")))
    except (TypeError, ValueError):
        return None


def _error_code(data: Any) -> Optional[int]:
    """The numeric code of an OpenRouter error body such as {"error": {"code": 429}}, or None."""
    error = data.get("error") if isinstance(data, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def get_openrouter_api_keys() -> List[Tuple[str, str]]:
    """
    Discovers all OpenRouter API keys defined in the environment following the
    pattern `OPENROUTER_API_KEY_<N>`, sorted in ascending numerical order.

    Returns:
        List of tuples: (env_var_name, api_key_value) e.g. [("OPENROUTER_API_KEY_1", "sk-...")]
    """
    pattern = re.compile(r"^OPENROUTER_API_KEY_(\d+)$")
    indexed_keys: List[Tuple[int, str, str]] = []

    for env_name, env_val in os.environ.items():
        match = pattern.match(env_name)
        if match:
            idx = int(match.group(1))
            val = env_val.strip()
            if val:
                indexed_keys.append((idx, env_name, val))

    indexed_keys.sort(key=lambda item: item[0])
    return [(name, val) for _, name, val in indexed_keys]


def ask_openrouter(
    system_prompt: str,
    user_prompt: Union[str, List[Dict[str, str]]],
    schema: Optional[Union[Type[T], Dict[str, Any]]] = None,
    model: str = DEFAULT_OPENROUTER_MODEL,
    schema_name: str = "structured_response",
    temperature: float = 0.2,
    strict: bool = True,
    max_tokens: Optional[int] = None,
    api_key: Optional[str] = None,
    timeout: float = 120.0,
) -> Union[T, Dict[str, Any], str]:
    """
    Queries OpenRouter API with structured output schema (or standard completion)
    and returns either a validated Pydantic model instance, a parsed JSON dictionary,
    or raw response text.

    Sequentially attempts keys from OPENROUTER_API_KEY_1, OPENROUTER_API_KEY_2, etc.
    If a key returns a 429 (as an HTTP status or in a 200 body), it rests for the Retry-After
    time (default 60 s) and the next key is used. Timeouts, connection errors and 5xx answers
    are retried with backoff; other 4xx errors fail at once. If every key is resting, a
    RuntimeError says how long until the soonest one is usable.

    Args:
        system_prompt: The system message defining model behavior and instructions.
        user_prompt: The user prompt string or a list of message dicts.
        schema: Optional Pydantic BaseModel subclass or JSON schema dictionary.
        model: OpenRouter model identifier (default: "google/gemma-4-26b-a4b-it:free").
        schema_name: Name of the schema in response_format (default: "structured_response").
        temperature: Sampling temperature (default: 0.2).
        strict: Whether to enforce strict mode constrained decoding (default: True).
        max_tokens: Maximum tokens in response.
        api_key: Optional explicit OpenRouter API key (overrides environment pool).
        timeout: Request timeout in seconds (default: 120.0).

    Returns:
        Instance of Pydantic model (if BaseModel subclass was passed), parsed Dict, or str.
    """
    # Prepare candidate keys
    if api_key:
        key_pool: List[Tuple[str, str]] = [("EXPLICIT_KEY", api_key)]
    else:
        key_pool = get_openrouter_api_keys()
        if not key_pool:
            raise ValueError(
                "No OpenRouter API keys found. Please define OPENROUTER_API_KEY_1, "
                "OPENROUTER_API_KEY_2, etc. in your .env file."
            )

    payload: Dict[str, Any] = {
        "model": model,
        "messages": build_messages(system_prompt, user_prompt),
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if schema is not None:
        payload["response_format"] = json_schema_response_format(schema, schema_name, strict)

    # Try each key that isn't resting after a 429; a 429 sends us on to the next key
    soonest_wait: Optional[float] = None
    for key_name, current_key in key_pool:
        wait = _KEY_COOLDOWN_UNTIL.get(key_name, 0.0) - time.monotonic()
        if wait > 0:
            soonest_wait = wait if soonest_wait is None else min(soonest_wait, wait)
            continue
        headers = {
            "Authorization": f"Bearer {current_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/phantom-editor",
            "X-Title": "Phantom Editor",
        }

        data: Any = None
        rate_limited_for: Optional[float] = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            delay = float(2 ** (attempt - 1))
            try:
                response = requests.post(OPENROUTER_API_URL, headers=headers, json=payload, timeout=timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt == MAX_ATTEMPTS:
                    raise RuntimeError(f"OpenRouter did not answer after {MAX_ATTEMPTS} attempts using '{key_name}': {exc}") from exc
                logger.warning("OpenRouter %s, retrying in %.0fs (%d/%d)...", type(exc).__name__, delay, attempt, MAX_ATTEMPTS - 1)
                time.sleep(delay)
                continue
            except requests.RequestException as exc:
                raise RuntimeError(f"Network error while communicating with OpenRouter using '{key_name}': {exc}") from exc

            try:
                data = response.json()
            except ValueError:
                data = None
            # A 200 can still carry an error body with its own status code
            status = response.status_code if not response.ok else (_error_code(data) or response.status_code)

            if status == 429:
                rate_limited_for = _retry_after(response) or DEFAULT_COOLDOWN_SECONDS
                break
            if status >= 500 and attempt < MAX_ATTEMPTS:
                delay = _retry_after(response) or delay
                logger.warning("OpenRouter returned HTTP %d, retrying in %.0fs (%d/%d)...", status, delay, attempt, MAX_ATTEMPTS - 1)
                time.sleep(delay)
                continue
            break

        if rate_limited_for is not None:
            _KEY_COOLDOWN_UNTIL[key_name] = time.monotonic() + rate_limited_for
            soonest_wait = rate_limited_for if soonest_wait is None else min(soonest_wait, rate_limited_for)
            logger.warning("OpenRouter key '%s' is rate limited (429); resting it for %.0fs and trying the next key...", key_name, rate_limited_for)
            continue

        if not response.ok:
            raise RuntimeError(f"OpenRouter API error (HTTP {response.status_code}) using '{key_name}': {response.text[:500]}")
        if not isinstance(data, dict):
            raise RuntimeError(f"OpenRouter returned a non-JSON answer using '{key_name}': {response.text[:500]}")
        if "error" in data:
            raise RuntimeError(f"OpenRouter error response using '{key_name}': {data['error']}")

        choices = data.get("choices")
        if not choices:
            raise RuntimeError(f"OpenRouter returned empty choices using '{key_name}': {data}")

        raw_content = (choices[0].get("message") or {}).get("content")
        if not raw_content:
            # Free models sometimes return `content: null`
            raise RuntimeError(f"OpenRouter returned empty content using '{key_name}': {data}")

        if schema is None:
            return raw_content

        return parse_structured_response(raw_content, schema)

    raise RuntimeError(
        f"All {len(key_pool)} OpenRouter API key(s) are rate limited (HTTP 429). "
        f"The soonest one is usable again in about {int(soonest_wait or DEFAULT_COOLDOWN_SECONDS)}s."
    )


if __name__ == "__main__":
    print("Testing ask_openrouter with a sample Pydantic model...")

    from pydantic import BaseModel

    class SentimentTest(BaseModel):
        sentiment: str
        confidence: float
        summary: str

    try:
        res = ask_openrouter(
            system_prompt="You are a sentiment analyzer. Return structured JSON.",
            user_prompt="I really enjoyed the latest release! The performance improvements are impressive.",
            schema=SentimentTest,
            model=DEFAULT_OPENROUTER_MODEL,
        )
        print("Success! Result:")
        print(res)
    except Exception as e:
        print(f"Test finished with result/error: {e}")
