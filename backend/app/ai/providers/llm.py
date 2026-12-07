"""LLM providers (spec §6.3). Every chat/summary call goes through `get_llm()`.

- OpenAICompatibleProvider: Ollama (/v1), vLLM and any OpenAI-compatible server. Streaming over
  SSE, timeouts, retries before the first token, and removal of <think> blocks emitted by
  reasoning models such as Qwen3.
- ExtractiveDevProvider: model-free stand-in that answers by quoting the best passage with its
  citation. For development and automated tests only; refused in production.

External hosted APIs use the same OpenAI-compatible client but are refused unless
ENABLE_EXTERNAL_AI=true (privacy default).
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


class LLMUnavailableError(Exception):
    """The model server is unreachable, timed out or returned an error."""


@dataclass(frozen=True)
class ChatMessage:
    role: str  # system | user | assistant
    content: str


@dataclass
class StreamStats:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    first_token_seconds: float | None = None
    total_seconds: float | None = None
    extra: dict = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str  # model identifier stored with every answer

    def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]: ...

    async def complete(
        self, messages: Sequence[ChatMessage], *, temperature: float, max_tokens: int
    ) -> str: ...

    async def health(self) -> bool: ...


class ThinkFilter:
    """Removes <think>…</think> spans from a token stream, even when tags are split across
    chunks. Text inside an unterminated block is dropped."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False

    def feed(self, text: str) -> str:
        self.buf += text
        out = []
        while self.buf:
            tag = self.CLOSE if self.inside else self.OPEN
            idx = self.buf.find(tag)
            if idx >= 0:
                if not self.inside:
                    out.append(self.buf[:idx])
                self.buf = self.buf[idx + len(tag) :]
                self.inside = not self.inside
                continue
            # Keep a tail that could be the start of a tag.
            keep = max((k for k in range(1, len(tag)) if self.buf.endswith(tag[:k])), default=0)
            if not self.inside:
                out.append(self.buf[: len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep :] if keep else ""
            break
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None,
        *,
        timeout: int,
        retries: int,
        disable_thinking: bool,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.name = model
        self.retries = retries
        self.disable_thinking = disable_thinking
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(timeout, connect=10))

    def _payload(
        self, messages: Sequence[ChatMessage], temperature: float, max_tokens: int, stream: bool
    ) -> dict:
        msgs = [{"role": m.role, "content": m.content} for m in messages]
        payload: dict = {
            "model": self.name,
            "messages": msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if self.disable_thinking:
            # vLLM reads chat_template_kwargs; Qwen3 also honours the /no_think soft switch.
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            if msgs and msgs[-1]["role"] == "user":
                msgs[-1]["content"] += "\n/no_think"
        return payload

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        stats: StreamStats | None = None,
    ) -> AsyncIterator[str]:
        from app.core.metrics import LLM_ERRORS, LLM_LATENCY, LLM_TOKENS, LLM_TTFT

        if stats is None:
            stats = StreamStats()
        loop = asyncio.get_running_loop()
        start = loop.time()
        payload = self._payload(messages, temperature, max_tokens, stream=True)
        think = ThinkFilter()
        attempt = 0
        while True:
            started = False
            try:
                async with self.client.stream(
                    "POST", f"{self.base_url}/chat/completions", json=payload
                ) as r:
                    if r.status_code >= 400:
                        body = (await r.aread())[:300]
                        raise LLMUnavailableError(f"LLM HTTP {r.status_code}: {body!r}")
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            event = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if stats is not None and event.get("usage"):
                            stats.prompt_tokens = event["usage"].get("prompt_tokens")
                            stats.completion_tokens = event["usage"].get("completion_tokens")
                        for choice in event.get("choices") or []:
                            delta = (choice.get("delta") or {}).get("content") or ""
                            text = think.feed(delta)
                            if text:
                                if not started and stats is not None:
                                    stats.first_token_seconds = round(loop.time() - start, 3)
                                started = True
                                yield text
                tail = think.flush()
                if tail:
                    yield tail
                stats.total_seconds = round(loop.time() - start, 3)
                LLM_LATENCY.observe(stats.total_seconds)
                if stats.first_token_seconds is not None:
                    LLM_TTFT.observe(stats.first_token_seconds)
                if stats.completion_tokens:
                    LLM_TOKENS.labels("completion").inc(stats.completion_tokens)
                if stats.prompt_tokens:
                    LLM_TOKENS.labels("prompt").inc(stats.prompt_tokens)
                return
            except (httpx.HTTPError, LLMUnavailableError) as exc:
                # Retry only if nothing was streamed yet, so the user never sees duplicates.
                if started or attempt >= self.retries:
                    LLM_ERRORS.inc()
                    raise LLMUnavailableError(str(exc)[:300]) from exc
                attempt += 1
                await asyncio.sleep(min(2**attempt, 8))

    async def complete(
        self, messages: Sequence[ChatMessage], *, temperature: float, max_tokens: int
    ) -> str:
        parts = [
            p async for p in self.stream(messages, temperature=temperature, max_tokens=max_tokens)
        ]
        return "".join(parts).strip()

    async def health(self) -> bool:
        try:
            r = await self.client.get(f"{self.base_url}/models", timeout=5)
            r.raise_for_status()
            ids = {m.get("id") for m in r.json().get("data", [])}
            return self.name in ids or any(i and i.startswith(self.name) for i in ids)
        except (httpx.HTTPError, ValueError):
            return False


# --------------------------------------------------------------------------- dev / tests
_PASSAGE = re.compile(r'<passage id="(P\d+)"[^>]*>\n?(.*?)\n?</passage>', re.S)
_SENT = re.compile(r"(?<=[.!?؟])\s+")


class ExtractiveDevProvider:
    """Quotes the passage sentences that share the most words with the question (with their
    citations), or reports not-found. Lets the whole chat pipeline (retrieval, citations,
    streaming, UI) run without a model; it never writes anything that isn't in a passage."""

    name = "extractive-dev"

    def _answer(self, messages: Sequence[ChatMessage]) -> str:
        prompt = "\n".join(m.content for m in messages)
        passages = _PASSAGE.findall(prompt)
        if not passages:
            notes = re.search(r"<notes>\n?(.*?)\n?</notes>", prompt, re.S)
            return notes.group(1).strip() if notes and notes.group(1).strip() else "NOT_FOUND"
        if "Write the bullets now." in prompt:  # summary map step
            return "\n".join(f"- {' '.join(t.split())[:200]} [{pid}]" for pid, t in passages[:6])
        from app.document_processing.normalization.text import normalize_for_matching

        def words(t: str) -> set[str]:
            return {w for w in re.findall(r"\w+", normalize_for_matching(t)) if len(w) > 2}

        q = re.findall(r"Question: (.*)", prompt)
        wanted = words(q[-1]) if q else set()
        cands = [
            (pid, s.strip())
            for pid, text in passages
            # PDF lines break mid-sentence: join them, then split at sentence ends and at
            # numbered clauses ("7.1 …").
            for s in re.split(r"(?<=[.!?؟])\s+|\s(?=\d+\.\d+\s)", " ".join(text.split()))
            if len(s.strip()) > 3
        ]
        scored = [(len(words(s) & wanted), i) for i, (_, s) in enumerate(cands)]
        best = sorted(i for n, i in sorted(scored, reverse=True)[:2] if n > 0)
        if not best:  # nothing matches: quote the top passage's opening, as before
            best = [i for i, (pid, _) in enumerate(cands) if pid == passages[0][0]][:2]
        return " ".join(f"{cands[i][1]} [{cands[i][0]}]" for i in best)

    async def stream(self, messages, *, temperature, max_tokens, stats=None):  # type: ignore[no-untyped-def]
        for word in re.findall(r"\S+\s*", self._answer(messages)):
            await asyncio.sleep(0)
            yield word

    async def complete(self, messages, *, temperature, max_tokens):  # type: ignore[no-untyped-def]
        return self._answer(messages)

    async def health(self) -> bool:
        return True


# --------------------------------------------------------------------------- factory
_override: LLMProvider | None = None


@lru_cache(maxsize=1)
def _build() -> LLMProvider:
    s = get_settings()
    if s.ai_provider == "extractive_dev":
        return ExtractiveDevProvider()
    if s.ai_provider == "external" and not s.enable_external_ai:
        raise LLMUnavailableError("External AI is disabled (ENABLE_EXTERNAL_AI=false)")
    return OpenAICompatibleProvider(
        s.llm_base_url,
        s.llm_model,
        s.llm_api_key.get_secret_value() or None,
        timeout=s.llm_timeout_seconds,
        retries=s.llm_max_retries,
        disable_thinking=s.llm_disable_thinking,
    )


def get_llm() -> LLMProvider:
    return _override or _build()


def set_llm(p: LLMProvider | None) -> None:
    global _override
    _override = p


async def reset_llm_client() -> None:
    if _build.cache_info().currsize:
        provider = _build()
        if isinstance(provider, OpenAICompatibleProvider):
            await provider.client.aclose()
        _build.cache_clear()
