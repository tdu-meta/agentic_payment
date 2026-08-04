from __future__ import annotations

import json

import httpx

from llm_wiki.notion import NotionClient


def test_create_page_uses_current_headers_and_batches_children() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST" and request.url.path == "/v1/pages":
            return httpx.Response(200, json={"id": "new-page", "url": "https://notion.test/new"})
        if request.method == "PATCH" and request.url.path == "/v1/blocks/new-page/children":
            return httpx.Response(200, json={"results": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = NotionClient("secret", transport=httpx.MockTransport(handler))
    children = [
        {"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}}
        for _ in range(101)
    ]

    page = client.create_page("root", "Title", children)

    assert page["id"] == "new-page"
    assert len(requests) == 2
    assert requests[0].headers["notion-version"] == "2025-09-03"
    assert requests[0].headers["authorization"] == "Bearer secret"
    create_body = json.loads(requests[0].content)
    append_body = json.loads(requests[1].content)
    assert create_body["parent"] == {"type": "page_id", "page_id": "root"}
    assert len(create_body["children"]) == 100
    assert len(append_body["children"]) == 1


def test_replace_children_archives_old_blocks_before_appending() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "results": [{"id": "old-1"}, {"id": "old-2"}],
                    "has_more": False,
                    "next_cursor": None,
                },
            )
        return httpx.Response(200, json={"results": []})

    client = NotionClient("secret", transport=httpx.MockTransport(handler))
    replacement = [
        {"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}}
    ]

    client.replace_children("page", replacement)

    assert calls == [
        ("GET", "/v1/blocks/page/children"),
        ("DELETE", "/v1/blocks/old-1"),
        ("DELETE", "/v1/blocks/old-2"),
        ("PATCH", "/v1/blocks/page/children"),
    ]


def test_replace_content_preserves_nested_pages() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": "nested", "type": "child_page", "child_page": {"title": "Child"}},
                        {"id": "old-body", "type": "paragraph", "paragraph": {"rich_text": []}},
                    ],
                    "has_more": False,
                },
            )
        return httpx.Response(200, json={"results": []})

    client = NotionClient("secret", transport=httpx.MockTransport(handler))
    client.replace_content_preserving_children(
        "page",
        [{"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}}],
    )

    assert calls == [
        ("GET", "/v1/blocks/page/children"),
        ("DELETE", "/v1/blocks/old-body"),
        ("PATCH", "/v1/blocks/page/children"),
    ]


def test_retries_rate_limits() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"message": "slow down"})
        return httpx.Response(200, json={"id": "page"})

    client = NotionClient("secret", transport=httpx.MockTransport(handler))

    assert client.retrieve_page("page")["id"] == "page"
    assert attempts == 2
