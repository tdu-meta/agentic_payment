from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_CONFIG_NAME = ".llm-wiki.toml"
CONTAINER_KEYS = ("sources", "wiki", "claims", "schema", "index", "audit")


class ConfigError(RuntimeError):
    pass


@dataclass(slots=True)
class WikiConfig:
    root_page_id: str
    containers: dict[str, str] = field(default_factory=dict)
    notion_version: str = "2025-09-03"

    @classmethod
    def load(cls, path: Path | None = None) -> "WikiConfig":
        config_path = path or find_config()
        if not config_path.exists():
            raise ConfigError(
                f"No {DEFAULT_CONFIG_NAME} found. Run `wiki init --root-page-id <id>`."
            )
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)
        notion = raw.get("notion", {})
        root_page_id = notion.get("root_page_id")
        if not root_page_id:
            raise ConfigError(f"Missing notion.root_page_id in {config_path}")
        containers = raw.get("containers", {})
        return cls(
            root_page_id=str(root_page_id),
            containers={str(key): str(value) for key, value in containers.items()},
            notion_version=str(notion.get("version", "2025-09-03")),
        )

    def validate_initialized(self) -> None:
        missing = [key for key in CONTAINER_KEYS if not self.containers.get(key)]
        if missing:
            raise ConfigError(
                "Wiki is not initialized; missing containers: " + ", ".join(missing)
            )

    def save(self, path: Path | None = None) -> Path:
        config_path = path or Path.cwd() / DEFAULT_CONFIG_NAME
        lines = [
            "[notion]",
            f'root_page_id = "{_toml_escape(self.root_page_id)}"',
            f'version = "{_toml_escape(self.notion_version)}"',
            "",
            "[containers]",
        ]
        for key in CONTAINER_KEYS:
            value = self.containers.get(key)
            if value:
                lines.append(f'{key} = "{_toml_escape(value)}"')
        config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return config_path


def find_config(start: Path | None = None) -> Path:
    override = os.environ.get("LLM_WIKI_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / DEFAULT_CONFIG_NAME
        if candidate.exists():
            return candidate
    return current / DEFAULT_CONFIG_NAME


def notion_token() -> str:
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        raise ConfigError(
            "NOTION_TOKEN is not set. Create a Notion integration, share the root "
            "page with it, and export NOTION_TOKEN."
        )
    return token


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
