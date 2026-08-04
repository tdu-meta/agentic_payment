from __future__ import annotations

from pathlib import Path

from llm_wiki.config import WikiConfig
from llm_wiki.service import WikiService

from fake_notion import FakeNotionClient


def _paragraph(text: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [
                {"type": "text", "plain_text": text, "text": {"content": text}}
            ]
        },
    }


def test_migration_copies_tree_database_properties_and_links(tmp_path: Path) -> None:
    client = FakeNotionClient()
    entities_id = client.add_existing_page("root", "Entities")
    redis_id = client.add_existing_page(
        entities_id,
        "Redis",
        blocks=[_paragraph("Redis provides the shared cache.")],
    )
    overview_id = client.add_existing_page(
        "root",
        "Overview",
        blocks=[
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        {
                            "type": "text",
                            "plain_text": "Read ",
                            "text": {"content": "Read "},
                        },
                        {
                            "type": "mention",
                            "plain_text": "Redis",
                            "mention": {"type": "page", "page": {"id": redis_id}},
                        },
                    ]
                },
            }
        ],
    )
    _, row_ids = client.add_database(
        "root",
        "People",
        [
            {
                "title": "Alice",
                "properties": {
                    "Role": {
                        "type": "select",
                        "select": {"name": "Owner"},
                    },
                    "Owns": {
                        "type": "relation",
                        "relation": [{"id": redis_id}],
                    },
                },
                "blocks": [_paragraph("Alice owns caching operations.")],
            }
        ],
    )
    _, source_row_ids = client.add_database(
        "root",
        "Sources",
        [
            {
                "title": "Architecture transcript",
                "blocks": [_paragraph("Raw immutable meeting transcript.")],
            }
        ],
    )
    original_root_children = len(client.child_pages("root"))

    config = WikiConfig(root_page_id="root")
    wiki = WikiService(config, client)
    wiki.initialize(tmp_path / ".llm-wiki.toml")

    preview = wiki.migrate_existing(manifest_dir=tmp_path / "manifests")

    assert preview["mode"] == "dry-run"
    assert preview["count"] == 7
    assert preview["classification_counts"] == {
        "entity": 2,
        "index": 4,
        "source": 1,
    }
    assert len(client.child_pages("root")) == original_root_children + 6

    applied = wiki.migrate_existing(
        apply=True, manifest_dir=tmp_path / "manifests"
    )

    assert applied["created"] == 7
    assert applied["reused"] == 0
    assert Path(applied["manifest"]).exists()
    copied_entities = wiki.find("Entities", containers=("wiki",))
    copied_redis = wiki.find("Redis", containers=("wiki",))
    copied_overview = wiki.find("Overview", containers=("wiki",))
    copied_alice = wiki.find("Alice", containers=("wiki",))
    copied_source = wiki.find(
        "Architecture transcript", containers=("sources",)
    )
    assert copied_redis.parent_id == copied_entities.id
    assert copied_redis.metadata.kind == "entity"
    assert copied_alice.metadata.kind == "entity"
    assert copied_source.metadata.kind == "source"
    assert copied_source.metadata.immutable is True
    assert copied_source.parent_id == config.containers["sources"]
    assert "**Role:** Owner" in copied_alice.markdown
    assert f"https://www.notion.so/{copied_redis.id.replace('-', '')}" in copied_alice.markdown
    assert f"https://www.notion.so/{copied_redis.id.replace('-', '')}" in copied_overview.markdown
    assert overview_id in applied["mapping"]
    assert row_ids[0] in applied["mapping"]
    assert source_row_ids[0] in applied["mapping"]
    assert redis_id in client.pages

    repeated = wiki.migrate_existing(
        apply=True, manifest_dir=tmp_path / "manifests"
    )

    assert repeated["created"] == 0
    assert repeated["reused"] == 7
