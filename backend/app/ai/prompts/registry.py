"""Version-controlled prompt templates (spec §7.2). Templates are files in ./templates named
<name>.v<version>.<part>.md and are independent of routes and UI. Every AI output stores the
prompt name and version it was produced with, so results are reproducible."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"

# Bump the version (and add new files) instead of editing a released template.
CURRENT = {
    "document_qa": 1,
    "summary_map": 1,
    "summary_reduce": 1,
    "comparison_classify": 1,
    "translation_check": 1,
    "extraction": 1,
}


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    system: str
    user: str

    @property
    def id(self) -> str:
        return f"{self.name}.v{self.version}"

    def render(self, **values: str) -> tuple[str, str]:
        return self.system.format(**values).strip(), self.user.format(**values).strip()


@lru_cache
def get_prompt(name: str, version: int | None = None) -> Prompt:
    v = version or CURRENT[name]
    system = (TEMPLATES / f"{name}.v{v}.system.md").read_text("utf-8")
    user = (TEMPLATES / f"{name}.v{v}.user.md").read_text("utf-8")
    return Prompt(name, v, system, user)
