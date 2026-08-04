from llm_wiki.markdown import markdown_from_blocks, metadata_from_blocks, page_blocks
from llm_wiki.models import WikiMetadata


def test_page_blocks_preserve_metadata_and_supported_markdown() -> None:
    metadata = WikiMetadata(
        title="Redis",
        kind="concept",
        summary="Caching technology",
        confidence=0.8,
        tier="semantic",
    )
    markdown = """# Redis

Redis is used for caching.

## Notes

- Fast
- [x] Verified

```python
print("hello")
```
"""

    blocks = page_blocks(metadata, markdown)

    restored_metadata = metadata_from_blocks(blocks)
    restored_markdown = markdown_from_blocks(blocks)
    assert restored_metadata is not None
    assert restored_metadata.title == "Redis"
    assert restored_metadata.confidence == 0.8
    assert "# Redis" in restored_markdown
    assert "- Fast" in restored_markdown
    assert "- [x] Verified" in restored_markdown
    assert 'print("hello")' in restored_markdown


def test_long_paragraph_is_split_into_valid_blocks() -> None:
    blocks = page_blocks(WikiMetadata(title="Long"), "x" * 4500)

    assert len(blocks) == 4
    for block in blocks[1:]:
        content = block["paragraph"]["rich_text"][0]["text"]["content"]
        assert len(content) <= 1900
