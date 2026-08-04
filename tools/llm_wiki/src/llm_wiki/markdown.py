from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .models import WikiMetadata


MAX_RICH_TEXT = 1900


def page_blocks(metadata: WikiMetadata, markdown: str) -> list[dict[str, Any]]:
    marker = json.dumps({"llm_wiki": metadata.to_dict()}, ensure_ascii=True, sort_keys=True)
    return [_code_block(marker, "json"), *markdown_to_blocks(markdown)]


def metadata_from_blocks(blocks: list[dict[str, Any]]) -> WikiMetadata | None:
    for block in blocks:
        raw = _metadata_from_block(block)
        if raw is not None:
            return WikiMetadata.from_dict(raw)
    return None


def markdown_from_blocks(blocks: list[dict[str, Any]]) -> str:
    output: list[str] = []
    for block in blocks:
        if _metadata_from_block(block) is not None:
            continue
        block_type = block.get("type")
        value = block.get(block_type, {})
        text = rich_text_markdown(value.get("rich_text", []))
        if block_type == "heading_1":
            output.append(f"# {text}")
        elif block_type == "heading_2":
            output.append(f"## {text}")
        elif block_type == "heading_3":
            output.append(f"### {text}")
        elif block_type == "bulleted_list_item":
            output.append(f"- {text}")
        elif block_type == "numbered_list_item":
            output.append(f"1. {text}")
        elif block_type == "to_do":
            checked = "x" if value.get("checked") else " "
            output.append(f"- [{checked}] {text}")
        elif block_type == "quote":
            output.append(f"> {text}")
        elif block_type == "callout":
            output.append(f"> {text}")
        elif block_type == "toggle":
            output.append(f"- **{text}**")
        elif block_type == "divider":
            output.append("---")
        elif block_type == "code":
            language = value.get("language", "plain text")
            output.append(f"```{language}\n{text}\n```")
        elif block_type == "paragraph":
            output.append(text)
        elif block_type in {"bookmark", "embed", "link_preview"}:
            url = str(value.get("url", ""))
            if url:
                output.append(f"[{url}]({url})")
        elif block_type in {"image", "video", "file", "pdf", "audio"}:
            url = _file_url(value)
            caption = rich_text_markdown(value.get("caption", [])) or block_type
            if url:
                prefix = "!" if block_type == "image" else ""
                output.append(f"{prefix}[{caption}]({url})")
        elif block_type == "equation":
            output.append(f"$${value.get('expression', '')}$$")
        elif block_type == "child_page":
            title = str(value.get("title", "Untitled"))
            output.append(f"[{title}](notion://page/{block.get('id', '')})")
        elif block_type == "child_database":
            title = str(value.get("title", "Untitled database"))
            output.append(f"[{title}](notion://database/{block.get('id', '')})")
        children = block.get("_children", [])
        if children:
            nested = markdown_from_blocks(children).strip()
            if nested:
                output.append(nested)
    return "\n\n".join(item for item in output if item).strip() + "\n"


def markdown_to_blocks(markdown: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    paragraph: list[str] = []
    lines = markdown.splitlines()
    index = 0

    def flush_paragraph() -> None:
        if paragraph:
            text = " ".join(item.strip() for item in paragraph).strip()
            blocks.extend(_text_blocks("paragraph", text))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            language = stripped[3:].strip() or "plain text"
            code: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code.append(lines[index])
                index += 1
            blocks.extend(_code_blocks("\n".join(code), language))
        elif not stripped:
            flush_paragraph()
        elif stripped == "---":
            flush_paragraph()
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif stripped.startswith("### "):
            flush_paragraph()
            blocks.extend(_text_blocks("heading_3", stripped[4:]))
        elif stripped.startswith("## "):
            flush_paragraph()
            blocks.extend(_text_blocks("heading_2", stripped[3:]))
        elif stripped.startswith("# "):
            flush_paragraph()
            blocks.extend(_text_blocks("heading_1", stripped[2:]))
        elif stripped.startswith("- [") and len(stripped) > 5 and stripped[4] == "]":
            flush_paragraph()
            block = _text_block("to_do", stripped[6:])
            block["to_do"]["checked"] = stripped[3].lower() == "x"
            blocks.append(block)
        elif stripped.startswith("- ") or stripped.startswith("* "):
            flush_paragraph()
            blocks.extend(_text_blocks("bulleted_list_item", stripped[2:]))
        elif _is_numbered(stripped):
            flush_paragraph()
            blocks.extend(_text_blocks("numbered_list_item", stripped.split(". ", 1)[1]))
        elif stripped.startswith("> "):
            flush_paragraph()
            blocks.extend(_text_blocks("quote", stripped[2:]))
        else:
            paragraph.append(line)
        index += 1
    flush_paragraph()
    return blocks


def rich_text_plain(rich_text: Iterable[dict[str, Any]]) -> str:
    return "".join(
        str(item.get("plain_text", item.get("text", {}).get("content", "")))
        for item in rich_text
    )


def rich_text_markdown(rich_text: Iterable[dict[str, Any]]) -> str:
    output: list[str] = []
    for item in rich_text:
        plain = str(item.get("plain_text", item.get("text", {}).get("content", "")))
        item_type = item.get("type")
        if item_type == "mention":
            mention = item.get("mention", {})
            if mention.get("type") == "page":
                page_id = str(mention.get("page", {}).get("id", ""))
                output.append(f"[{plain or 'Notion page'}](notion://page/{page_id})")
                continue
            if mention.get("type") == "database":
                database_id = str(mention.get("database", {}).get("id", ""))
                output.append(f"[{plain or 'Notion database'}](notion://database/{database_id})")
                continue
        href = item.get("href") or item.get("text", {}).get("link", {}).get("url")
        rendered = f"[{plain}]({href})" if href else plain
        annotations = item.get("annotations", {})
        if annotations.get("code"):
            rendered = f"`{rendered}`"
        if annotations.get("bold"):
            rendered = f"**{rendered}**"
        if annotations.get("italic"):
            rendered = f"*{rendered}*"
        if annotations.get("strikethrough"):
            rendered = f"~~{rendered}~~"
        output.append(rendered)
    return "".join(output)


def _is_numbered(text: str) -> bool:
    prefix, separator, _ = text.partition(". ")
    return bool(separator and prefix.isdigit())


def _chunks(text: str) -> list[str]:
    if not text:
        return [""]
    return [text[start : start + MAX_RICH_TEXT] for start in range(0, len(text), MAX_RICH_TEXT)]


def _rich_text(text: str) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    cursor = 0
    for match in re.finditer(r"\[([^\]]+)\]\(([^)]+)\)", text):
        if match.start() > cursor:
            output.extend(_plain_rich_text(text[cursor : match.start()]))
        label, url = match.groups()
        output.extend(
            {
                "type": "text",
                "text": {"content": chunk, "link": {"url": url}},
            }
            for chunk in _chunks(label)
        )
        cursor = match.end()
    if cursor < len(text) or not output:
        output.extend(_plain_rich_text(text[cursor:]))
    return output


def _plain_rich_text(text: str) -> list[dict[str, Any]]:
    return [
        {"type": "text", "text": {"content": chunk}}
        for chunk in _chunks(text)
    ]


def _text_block(block_type: str, text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": block_type,
        block_type: {"rich_text": _rich_text(text)},
    }


def _text_blocks(block_type: str, text: str) -> list[dict[str, Any]]:
    chunks = _chunks(text)
    return [_text_block(block_type, chunk) for chunk in chunks]


def _code_block(text: str, language: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "code",
        "code": {"rich_text": _rich_text(text), "language": language},
    }


def _code_blocks(text: str, language: str) -> list[dict[str, Any]]:
    return [_code_block(chunk, language) for chunk in _chunks(text)]


def _file_url(value: dict[str, Any]) -> str:
    file_type = value.get("type")
    if file_type in {"external", "file"}:
        return str(value.get(file_type, {}).get("url", ""))
    return ""


def _metadata_from_block(block: dict[str, Any]) -> dict[str, Any] | None:
    if block.get("type") != "code":
        return None
    text = rich_text_plain(block.get("code", {}).get("rich_text", []))
    try:
        raw = json.loads(text).get("llm_wiki")
    except (AttributeError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None
