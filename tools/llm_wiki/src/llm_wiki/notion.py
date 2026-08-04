from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

import httpx


class NotionError(RuntimeError):
    pass


class NotionClient:
    def __init__(
        self,
        token: str,
        *,
        notion_version: str = "2025-09-03",
        base_url: str = "https://api.notion.com/v1",
        transport: httpx.BaseTransport | None = None,
        min_request_interval: float | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Notion-Version": notion_version,
                "Content-Type": "application/json",
            },
            timeout=30,
            transport=transport,
        )
        self._min_request_interval = (
            min_request_interval
            if min_request_interval is not None
            else (0.0 if transport is not None else 0.34)
        )
        self._last_request_at = 0.0

    def close(self) -> None:
        self._client.close()

    def retrieve_page(self, page_id: str) -> dict[str, Any]:
        return self._request("GET", f"/pages/{page_id}")

    def retrieve_database(self, database_id: str) -> dict[str, Any]:
        return self._request("GET", f"/databases/{database_id}")

    def query_data_source(self, data_source_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            body: dict[str, Any] = {"page_size": 100}
            if cursor:
                body["start_cursor"] = cursor
            page = self._request(
                "POST", f"/data_sources/{data_source_id}/query", json=body
            )
            results.extend(page.get("results", []))
            if not page.get("has_more"):
                return results
            cursor = page.get("next_cursor")

    def create_page(
        self, parent_id: str, title: str, children: list[dict[str, Any]]
    ) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/pages",
            json={
                "parent": {"type": "page_id", "page_id": parent_id},
                "properties": {
                    "title": {
                        "type": "title",
                        "title": [{"type": "text", "text": {"content": title}}],
                    }
                },
                "children": children[:100],
            },
        )
        if len(children) > 100:
            self.append_children(response["id"], children[100:])
        return response

    def update_page_title(self, page_id: str, title: str) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/pages/{page_id}",
            json={
                "properties": {
                    "title": {
                        "type": "title",
                        "title": [{"type": "text", "text": {"content": title}}],
                    }
                }
            },
        )

    def list_children(self, block_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            page = self._request("GET", f"/blocks/{block_id}/children", params=params)
            results.extend(page.get("results", []))
            if not page.get("has_more"):
                return results
            cursor = page.get("next_cursor")

    def append_children(
        self, block_id: str, children: Iterable[dict[str, Any]]
    ) -> None:
        batch = list(children)
        for start in range(0, len(batch), 100):
            self._request(
                "PATCH",
                f"/blocks/{block_id}/children",
                json={"children": batch[start : start + 100]},
            )

    def replace_children(
        self, block_id: str, children: list[dict[str, Any]]
    ) -> None:
        for child in self.list_children(block_id):
            self._request("DELETE", f"/blocks/{child['id']}")
        self.append_children(block_id, children)

    def replace_content_preserving_children(
        self, block_id: str, children: list[dict[str, Any]]
    ) -> None:
        for child in self.list_children(block_id):
            if child.get("type") not in {"child_page", "child_database"}:
                self._request("DELETE", f"/blocks/{child['id']}")
        self.append_children(block_id, children)

    def child_pages(self, parent_id: str) -> list[dict[str, str]]:
        return [
            {"id": block["id"], "title": block["child_page"]["title"]}
            for block in self.list_children(parent_id)
            if block.get("type") == "child_page"
        ]

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response: httpx.Response | None = None
        for attempt in range(6):
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self._min_request_interval:
                time.sleep(self._min_request_interval - elapsed)
            try:
                response = self._client.request(method, path, **kwargs)
            except httpx.TransportError:
                if attempt == 5:
                    raise
                time.sleep(min(8.0, 0.5 * (2**attempt)))
                continue
            finally:
                self._last_request_at = time.monotonic()
            if response.status_code not in {409, 429, 502, 503, 504}:
                break
            if attempt == 5:
                break
            retry_after = response.headers.get("retry-after")
            try:
                delay = float(retry_after) if retry_after is not None else 0.5 * (2**attempt)
            except ValueError:
                delay = 0.5 * (2**attempt)
            time.sleep(max(0.0, min(delay, 30.0)))
        assert response is not None
        if response.is_error:
            try:
                detail = response.json().get("message", response.text)
            except ValueError:
                detail = response.text
            raise NotionError(f"Notion API {response.status_code}: {detail}")
        if not response.content:
            return {}
        return response.json()
