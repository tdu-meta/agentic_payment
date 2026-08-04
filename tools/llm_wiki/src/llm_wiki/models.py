from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "untitled"


@dataclass(slots=True)
class WikiMetadata:
    title: str
    kind: str = "concept"
    slug: str = ""
    summary: str = ""
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    confidence: float = 0.5
    tier: str = "working"
    status: str = "active"
    source_ids: list[str] = field(default_factory=list)
    relations: list[str] = field(default_factory=list)
    supersedes: list[str] = field(default_factory=list)
    superseded_by: str | None = None
    last_confirmed: str = field(default_factory=now_iso)
    last_accessed: str = field(default_factory=now_iso)
    access_count: int = 0
    immutable: bool = False
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = slugify(self.title)
        self.confidence = min(1.0, max(0.0, float(self.confidence)))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "WikiMetadata":
        allowed = {item.name for item in cls.__dataclass_fields__.values()}
        return cls(**{key: value for key, value in raw.items() if key in allowed})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class WikiPage:
    id: str
    url: str
    parent_id: str
    metadata: WikiMetadata
    markdown: str

    def citation(self) -> str:
        return f"[{self.metadata.title}]({self.url})"


@dataclass(slots=True)
class MigrationItem:
    old_id: str
    title: str
    parent_old_id: str
    depth: int
    object_type: str = "page"
    kind: str = "legacy"
    destination: str = "wiki"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
