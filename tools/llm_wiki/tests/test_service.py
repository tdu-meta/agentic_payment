from __future__ import annotations

from pathlib import Path

import pytest

from llm_wiki.config import CONTAINER_KEYS, WikiConfig
from llm_wiki.service import WikiError, WikiService

from fake_notion import FakeNotionClient


@pytest.fixture
def wiki(tmp_path: Path) -> WikiService:
    config = WikiConfig(root_page_id="root")
    service = WikiService(config, FakeNotionClient())
    service.initialize(tmp_path / ".llm-wiki.toml")
    return service


def test_initialize_creates_all_containers_and_config(tmp_path: Path) -> None:
    config = WikiConfig(root_page_id="root")
    client = FakeNotionClient()
    service = WikiService(config, client)

    containers = service.initialize(tmp_path / ".llm-wiki.toml")

    assert set(containers) == set(CONTAINER_KEYS)
    loaded = WikiConfig.load(tmp_path / ".llm-wiki.toml")
    assert loaded.root_page_id == "root"
    assert loaded.containers == containers
    assert service.doctor()["ok"] is True


def test_sources_are_immutable(wiki: WikiService) -> None:
    created = wiki.add_source(
        title="Design notes",
        markdown="# Design\n\nUse Redis for caching.\n",
        origin="notes.md",
    )

    assert created.metadata.immutable is True
    assert wiki.find(created.id).markdown.startswith("# Design")
    with pytest.raises(WikiError, match="immutable"):
        wiki.add_source(title="Design notes", markdown="changed")


def test_page_search_context_and_access_reinforcement(wiki: WikiService) -> None:
    source = wiki.add_source(title="Caching notes", markdown="Redis backs the cache.")
    page = wiki.put_page(
        title="Caching architecture",
        markdown="# Caching\n\nThe service uses Redis for request caching.\n",
        summary="How request caching works",
        kind="decision",
        tier="semantic",
        confidence=0.8,
        source_ids=[source.id],
        relations=["uses:redis"],
    )

    results = wiki.search("Redis request cache")
    assert results[0].id == page.id
    context = wiki.context("Redis request cache")
    assert "Citation: [Caching architecture](https://notion.test/" in context
    assert "Confidence:" in context
    assert wiki.find(page.id).metadata.access_count == 1


def test_claim_supersession_preserves_history(wiki: WikiService) -> None:
    source = wiki.add_source(title="Old architecture", markdown="The service uses Memcached.")
    old = wiki.put_claim(
        subject="Checkout",
        predicate="uses",
        object_="Memcached",
        confidence=0.7,
        source_ids=[source.id],
    )
    new_source = wiki.add_source(title="New architecture", markdown="The service now uses Redis.")

    new = wiki.put_claim(
        subject="Checkout",
        predicate="uses",
        object_="Redis",
        confidence=0.8,
        source_ids=[new_source.id],
        supersedes=[old.id],
    )

    restored_old = wiki.find(old.id, containers=("claims",))
    assert restored_old.metadata.status == "superseded"
    assert restored_old.metadata.superseded_by == new.id
    assert new.metadata.supersedes == [old.id]


def test_confirm_claim_strengthens_and_promotes_it(wiki: WikiService) -> None:
    first = wiki.add_source(title="First", markdown="A uses B")
    second = wiki.add_source(title="Second", markdown="A also uses B")
    claim = wiki.put_claim(
        subject="A", predicate="uses", object_="B", confidence=0.5, source_ids=[first.id]
    )

    confirmed = wiki.confirm_claim(claim.id, second.id)

    assert confirmed.metadata.confidence == 0.75
    assert confirmed.metadata.tier == "semantic"
    assert confirmed.metadata.source_ids == [first.id, second.id]


def test_lint_decay_and_export(wiki: WikiService, tmp_path: Path) -> None:
    wiki.put_page(
        title="Thin orphan",
        markdown="short",
        kind="concept",
        summary="",
        confidence=0.2,
    )

    report = wiki.lint()
    codes = {issue["code"] for issue in report["issues"]}
    assert {"missing-summary", "thin-page", "stale", "orphan"} <= codes
    decay = wiki.decay_report()
    assert decay[0]["title"] == "Thin orphan"

    count = wiki.export(tmp_path / "export")
    assert count == 1
    assert (tmp_path / "export" / "wiki" / "thin-orphan.md").exists()
