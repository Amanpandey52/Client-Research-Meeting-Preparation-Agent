import json
import os
import random
import time
import logging
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

logger = logging.getLogger(__name__)


class IncompleteAnalysis(Exception):
    pass


class GroqCapacityLimiter:
    """Conservative rolling TPM gate shared by all calls in one app process."""
    def __init__(self, limit=8000, wait_callback=None):
        self.limit = max(1000, int(limit))
        self.wait_callback = wait_callback
        self._events = []
        self._lock = threading.Lock()

    def acquire(self, estimate):
        estimate = int(estimate)
        if estimate > self.limit:
            raise ValueError("AI call estimate exceeds configured TPM limit")
        while True:
            with self._lock:
                now = time.monotonic()
                self._events = [(ts, amount) for ts, amount in self._events if now - ts < 60]
                used = sum(amount for _, amount in self._events)
                if used + estimate <= self.limit:
                    reservation = (now, estimate)
                    self._events.append(reservation)
                    return reservation
                delay = max(0.2, 60 - (now - self._events[0][0]))
            if self.wait_callback:
                self.wait_callback()
            time.sleep(min(delay, 10))

    def settle(self, reservation, actual):
        """Replace a reservation's worst-case estimate with the tokens the call really used."""
        if actual is None:
            return reservation
        with self._lock:
            for index, event in enumerate(self._events):
                if event is reservation:
                    settled = (event[0], min(event[1], int(actual)))
                    self._events[index] = settled
                    return settled
        return reservation

    def release(self, reservation):
        with self._lock:
            try:
                self._events.remove(reservation)
            except ValueError:
                pass


_SHARED_LIMITER = None
_SHARED_LIMITER_LOCK = threading.Lock()


def shared_limiter(wait_callback=None):
    global _SHARED_LIMITER
    with _SHARED_LIMITER_LOCK:
        limit = int(os.getenv("GROQ_TPM_LIMIT", "8000"))
        if _SHARED_LIMITER is None or _SHARED_LIMITER.limit != limit:
            _SHARED_LIMITER = GroqCapacityLimiter(limit, wait_callback)
        elif wait_callback:
            _SHARED_LIMITER.wait_callback = wait_callback
        return _SHARED_LIMITER


class GroqClient:
    MAX_CALL_TOKENS = 5500

    def __init__(self, api_key=None, model=None, client=None, wait_callback=None, limiter=None):
        self.model = model or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        if client is not None:
            self.client = client
        else:
            from groq import Groq
            self.client = Groq(api_key=api_key or os.getenv("GROQ_API_KEY"))
        self.limiter = limiter or shared_limiter(wait_callback)
        self.call_history = []

    @staticmethod
    def _estimate_tokens(text):
        # Conservative heuristic for English JSON; reserves room for schema/overhead.
        return max(1, (len(text) + 1) // 2)

    def json_completion(self, system: str, prompt: str, max_tokens: int = 2200, call_name: str = "AI analysis"):
        max_tokens = min(int(max_tokens), self.MAX_CALL_TOKENS - 500)
        shrink = 1.0
        format_retry = False
        for attempt in range(7):
            system_now = system if shrink == 1 else system + " Return only the highest-priority concise fields."
            prompt_now = prompt if shrink == 1 else prompt[:max(500, int(len(prompt) * shrink))]
            call_limit = min(self.MAX_CALL_TOKENS, self.limiter.limit)
            prompt_estimate = self._estimate_tokens(system_now + prompt_now)
            completion_now = min(max_tokens, call_limit - 300 - prompt_estimate)
            if completion_now < 128:
                shrink *= 0.6
                continue
            estimate = prompt_estimate + completion_now + 300
            if estimate > call_limit:
                shrink *= 0.6
                continue
            reservation = self.limiter.acquire(estimate)
            try:
                result = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system_now}, {"role": "user", "content": prompt_now}],
                    temperature=0.1,
                    max_completion_tokens=completion_now,
                    # Groq supports reasoning_effort for GPT-OSS, but groq 0.15
                    # (the pinned SDK) does not expose it as a typed argument.
                    # extra_body forwards it without raising a client TypeError.
                    extra_body={"reasoning_effort": "low", "include_reasoning": False},
                    response_format={"type": "json_object"},
                )
                usage = getattr(result, "usage", None)
                prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
                completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
                choice = result.choices[0]
                message = choice.message
                finish_reason = getattr(choice, "finish_reason", None)
                content = getattr(message, "content", None)
                if prompt_tokens is not None and completion_tokens is not None:
                    # Free the unused part of the reservation for the next call.
                    reservation = self.limiter.settle(reservation, prompt_tokens + completion_tokens)
                self.call_history.append({"call": call_name, "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                                          "total_tokens": (prompt_tokens + completion_tokens) if prompt_tokens is not None and completion_tokens is not None else estimate,
                                          "finish_reason": finish_reason})
                try:
                    if finish_reason == "length" or not content:
                        raise ValueError("incomplete JSON response")
                    payload = json.loads(content)
                    if not isinstance(payload, dict):
                        raise ValueError("JSON response must be an object")
                    return payload
                except (ValueError, TypeError):
                    if format_retry:
                        raise IncompleteAnalysis("AI response was incomplete or invalid")
                    # Some GPT-OSS responses hit a small completion cap before
                    # finishing the JSON object. Retry once with more output
                    # capacity while retaining the same per-call 5,500-token cap.
                    format_retry = True
                    max_tokens = min(self.MAX_CALL_TOKENS - 500, max(1800, max_tokens * 2))
                    prompt = prompt + "\nReturn one complete JSON object only. Keep every list concise; never truncate the JSON. Use [] rather than null for empty citation lists."
                    continue
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                code = getattr(exc, "code", None)
                if status == 413:
                    self.limiter.release(reservation)
                    shrink *= 0.55
                    logger.warning("Groq rejected request size; reducing prompt and retrying")
                    continue
                if status != 429 or attempt == 6:
                    raise
                header = getattr(exc, "response", None)
                retry_after = getattr(header, "headers", {}).get("retry-after") if header else None
                if retry_after:
                    try:
                        delay = max(0.0, float(retry_after))
                    except ValueError:
                        try:
                            delay = max(0.0, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                        except Exception:
                            delay = min(2 ** attempt + random.random(), 20)
                else:
                    delay = min(2 ** attempt + random.random(), 20)
                time.sleep(delay)
        raise IncompleteAnalysis("AI request could not fit within the token budget")
