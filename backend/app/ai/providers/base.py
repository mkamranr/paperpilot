"""Provider interfaces (spec §6.3). All AI access goes through these; nothing in the application
imports a vendor SDK directly. Concrete providers are implemented in Milestones 3-4.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class ModelCapabilities:
    context_length: int
    max_output_tokens: int
    supports_streaming: bool = True
    supports_structured_output: bool = False
    supports_tool_calling: bool = False
    supports_vision: bool = False


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass
class GenerationResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    metadata: dict = field(default_factory=dict)


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    async def capabilities(self) -> ModelCapabilities: ...

    async def health(self) -> bool: ...

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        json_schema: dict | None = None,
    ) -> GenerationResult: ...

    def stream(
        self, messages: Sequence[ChatMessage], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str]: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    name: str
    dimension: int

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


@runtime_checkable
class RerankerProvider(Protocol):
    name: str

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]: ...


@dataclass
class OCRBlock:
    text: str
    confidence: float | None
    bbox: tuple[float, float, float, float] | None


@runtime_checkable
class OCRProvider(Protocol):
    name: str

    async def recognize(self, image: bytes, languages: Sequence[str]) -> list[OCRBlock]: ...
