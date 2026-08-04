from __future__ import annotations

from copy import deepcopy
from typing import Any


class FakeNotionClient:
    def __init__(self, root_id: str = "root") -> None:
        self.pages: dict[str, dict[str, Any]] = {}
        self.blocks: dict[str, list[dict[str, Any]]] = {}
        self.databases: dict[str, dict[str, Any]] = {}
        self.data_source_rows: dict[str, list[dict[str, Any]]] = {}
        self._counter = 0
        self._add_page(root_id, "Root", "")

    def close(self) -> None:
        pass

    def retrieve_page(self, page_id: str) -> dict[str, Any]:
        return deepcopy(self.pages[page_id])

    def retrieve_database(self, database_id: str) -> dict[str, Any]:
        return deepcopy(self.databases[database_id])

    def query_data_source(self, data_source_id: str) -> list[dict[str, Any]]:
        return deepcopy(self.data_source_rows[data_source_id])

    def create_page(
        self, parent_id: str, title: str, children: list[dict[str, Any]]
    ) -> dict[str, Any]:
        page_id = self._id("page")
        self._add_page(page_id, title, parent_id)
        self.blocks[page_id] = self._with_ids(children)
        self.blocks[parent_id].append(
            {
                "id": page_id,
                "object": "block",
                "type": "child_page",
                "child_page": {"title": title},
            }
        )
        return self.retrieve_page(page_id)

    def update_page_title(self, page_id: str, title: str) -> dict[str, Any]:
        page = self.pages[page_id]
        page["properties"]["title"]["title"] = [
            {"type": "text", "plain_text": title, "text": {"content": title}}
        ]
        parent_id = page["parent"].get("page_id")
        if parent_id:
            for block in self.blocks[parent_id]:
                if block.get("id") == page_id and block.get("type") == "child_page":
                    block["child_page"]["title"] = title
        return self.retrieve_page(page_id)

    def list_children(self, block_id: str) -> list[dict[str, Any]]:
        return deepcopy(self.blocks.get(block_id, []))

    def append_children(self, block_id: str, children: list[dict[str, Any]]) -> None:
        self.blocks[block_id].extend(self._with_ids(children))

    def replace_children(self, block_id: str, children: list[dict[str, Any]]) -> None:
        self.blocks[block_id] = self._with_ids(children)

    def replace_content_preserving_children(
        self, block_id: str, children: list[dict[str, Any]]
    ) -> None:
        nested_pages = [
            block
            for block in self.blocks[block_id]
            if block.get("type") in {"child_page", "child_database"}
        ]
        self.blocks[block_id] = [*nested_pages, *self._with_ids(children)]

    def child_pages(self, parent_id: str) -> list[dict[str, str]]:
        return [
            {"id": block["id"], "title": block["child_page"]["title"]}
            for block in self.blocks[parent_id]
            if block.get("type") == "child_page"
        ]

    def add_existing_page(
        self,
        parent_id: str,
        title: str,
        *,
        blocks: list[dict[str, Any]] | None = None,
        properties: dict[str, Any] | None = None,
    ) -> str:
        page_id = self._id("legacy-page")
        self._add_page(page_id, title, parent_id)
        if properties:
            self.pages[page_id]["properties"].update(deepcopy(properties))
        self.blocks[page_id] = self._with_ids(blocks or [])
        self.blocks[parent_id].append(
            {
                "id": page_id,
                "object": "block",
                "type": "child_page",
                "child_page": {"title": title},
            }
        )
        return page_id

    def add_database(
        self,
        parent_id: str,
        title: str,
        rows: list[dict[str, Any]],
    ) -> tuple[str, list[str]]:
        database_id = self._id("legacy-db")
        data_source_id = self._id("data-source")
        self.databases[database_id] = {
            "id": database_id,
            "title": [{"type": "text", "plain_text": title, "text": {"content": title}}],
            "data_sources": [{"id": data_source_id, "name": title}],
        }
        self.blocks[parent_id].append(
            {
                "id": database_id,
                "object": "block",
                "type": "child_database",
                "child_database": {"title": title},
            }
        )
        row_ids: list[str] = []
        self.data_source_rows[data_source_id] = []
        for row in rows:
            row_id = self._id("legacy-row")
            row_title = str(row["title"])
            self._add_page(row_id, row_title, database_id)
            self.pages[row_id]["parent"] = {
                "type": "data_source_id",
                "data_source_id": data_source_id,
            }
            self.pages[row_id]["properties"].update(deepcopy(row.get("properties", {})))
            self.blocks[row_id] = self._with_ids(row.get("blocks", []))
            self.data_source_rows[data_source_id].append(self.retrieve_page(row_id))
            row_ids.append(row_id)
        return database_id, row_ids

    def _add_page(self, page_id: str, title: str, parent_id: str) -> None:
        self.pages[page_id] = {
            "id": page_id,
            "url": f"https://notion.test/{page_id}",
            "parent": {"type": "page_id", "page_id": parent_id} if parent_id else {"type": "workspace"},
            "properties": {
                "title": {
                    "type": "title",
                    "title": [
                        {"type": "text", "plain_text": title, "text": {"content": title}}
                    ],
                }
            },
        }
        self.blocks[page_id] = []

    def _with_ids(self, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        output = deepcopy(blocks)
        for block in output:
            block.setdefault("id", self._id("block"))
        return output

    def _id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter}"
