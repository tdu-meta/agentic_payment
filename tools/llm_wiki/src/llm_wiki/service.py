from __future__ import annotations

import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import CONTAINER_KEYS, WikiConfig
from .markdown import (
    markdown_from_blocks,
    markdown_to_blocks,
    metadata_from_blocks,
    page_blocks,
    rich_text_markdown,
)
from .models import MigrationItem, WikiMetadata, WikiPage, now_iso, slugify
from .notion import NotionClient


CONTAINER_TITLES = {
    "sources": "_Sources",
    "wiki": "_Wiki",
    "claims": "_Claims",
    "schema": "_Schema",
    "index": "_Index",
    "audit": "_Audit Log",
}
TIERS = {"working", "episodic", "semantic", "procedural"}
HALF_LIFE_DAYS = {
    "working": 14,
    "episodic": 45,
    "semantic": 180,
    "procedural": 365,
}


class WikiError(RuntimeError):
    pass


class WikiService:
    def __init__(self, config: WikiConfig, client: NotionClient) -> None:
        self.config = config
        self.client = client

    def initialize(self, config_path: Path) -> dict[str, str]:
        self.client.retrieve_page(self.config.root_page_id)
        existing = {
            item["title"]: item["id"]
            for item in self.client.child_pages(self.config.root_page_id)
        }
        for key in CONTAINER_KEYS:
            title = CONTAINER_TITLES[key]
            page_id = existing.get(title)
            if not page_id:
                metadata = WikiMetadata(
                    title=title,
                    kind="system",
                    tier="procedural",
                    confidence=1,
                    immutable=key in {"sources", "audit"},
                    summary=f"LLM Wiki {key} container",
                )
                body = _container_body(key)
                response = self.client.create_page(
                    self.config.root_page_id, title, page_blocks(metadata, body)
                )
                page_id = response["id"]
            self.config.containers[key] = page_id
        self.config.save(config_path)
        self.rebuild_index()
        self.audit("init", "wiki", "Initialized or repaired Notion containers")
        return dict(self.config.containers)

    def doctor(self) -> dict[str, Any]:
        root = self.client.retrieve_page(self.config.root_page_id)
        checks: dict[str, Any] = {
            "root_page_id": self.config.root_page_id,
            "root_accessible": bool(root.get("id")),
            "notion_version": self.config.notion_version,
            "containers": {},
        }
        for key in CONTAINER_KEYS:
            page_id = self.config.containers.get(key)
            if not page_id:
                checks["containers"][key] = {"ok": False, "error": "missing config"}
                continue
            try:
                page = self.client.retrieve_page(page_id)
                checks["containers"][key] = {"ok": bool(page.get("id")), "id": page_id}
            except Exception as error:  # surfaced as structured diagnostics
                checks["containers"][key] = {"ok": False, "error": str(error)}
        checks["ok"] = checks["root_accessible"] and all(
            item.get("ok") for item in checks["containers"].values()
        )
        return checks

    def migration_plan(self, source_root_id: str | None = None) -> list[MigrationItem]:
        source_root = source_root_id or self.config.root_page_id
        excluded = set(self.config.containers.values())
        seen: set[str] = set()
        items: list[MigrationItem] = []

        def crawl_page(
            page_id: str,
            title: str,
            parent_old_id: str,
            depth: int,
            ancestors: list[str],
        ) -> None:
            if page_id in seen or page_id in excluded:
                return
            seen.add(page_id)
            blocks = self.client.list_children(page_id)
            has_children = any(
                block.get("type") in {"child_page", "child_database"}
                for block in blocks
            )
            kind = _classify_migration_item(title, ancestors, has_children)
            items.append(
                MigrationItem(
                    old_id=page_id,
                    title=title,
                    parent_old_id=parent_old_id,
                    depth=depth,
                    object_type="page",
                    kind=kind,
                    destination="sources" if kind == "source" else "wiki",
                )
            )
            crawl_blocks(blocks, page_id, depth + 1, [*ancestors, title])

        def crawl_database(
            database_id: str,
            title: str,
            parent_old_id: str,
            depth: int,
            ancestors: list[str],
        ) -> None:
            if database_id in seen or database_id in excluded:
                return
            seen.add(database_id)
            items.append(
                MigrationItem(
                    old_id=database_id,
                    title=title,
                    parent_old_id=parent_old_id,
                    depth=depth,
                    object_type="database",
                    kind="index",
                )
            )
            database = self.client.retrieve_database(database_id)
            data_sources = database.get("data_sources", [])
            if not data_sources:
                data_sources = [{"id": database_id}]
            for data_source in data_sources:
                for row in self.client.query_data_source(str(data_source["id"])):
                    row_id = str(row["id"])
                    row_title = _page_title(row) or "Untitled"
                    crawl_page(
                        row_id,
                        row_title,
                        database_id,
                        depth + 1,
                        [*ancestors, title],
                    )

        def crawl_blocks(
            blocks: list[dict[str, Any]],
            parent_old_id: str,
            depth: int,
            ancestors: list[str],
        ) -> None:
            for block in blocks:
                block_type = block.get("type")
                block_id = str(block.get("id", ""))
                if block_type == "child_page":
                    crawl_page(
                        block_id,
                        str(block.get("child_page", {}).get("title", "Untitled")),
                        parent_old_id,
                        depth,
                        ancestors,
                    )
                elif block_type == "child_database":
                    crawl_database(
                        block_id,
                        str(block.get("child_database", {}).get("title", "Untitled database")),
                        parent_old_id,
                        depth,
                        ancestors,
                    )

        root_blocks = self.client.list_children(source_root)
        crawl_blocks(root_blocks, source_root, 0, [])
        return sorted(items, key=lambda item: (item.depth, item.title.lower()))

    def migrate_existing(
        self,
        *,
        source_root_id: str | None = None,
        apply: bool = False,
        manifest_dir: Path = Path(".llm-wiki-migrations"),
    ) -> dict[str, Any]:
        source_root = source_root_id or self.config.root_page_id
        plan = self.migration_plan(source_root)
        counts: dict[str, int] = {}
        for item in plan:
            counts[item.kind] = counts.get(item.kind, 0) + 1
        preview = {
            "source_root_id": source_root,
            "mode": "apply" if apply else "dry-run",
            "count": len(plan),
            "classification_counts": counts,
            "items": [item.to_dict() for item in plan],
        }
        if not apply:
            return preview
        if not plan:
            return {**preview, "mapping": {}, "manifest": None}

        existing_by_source: dict[str, WikiPage] = {}
        for container in ("wiki", "sources"):
            for page in self.list_pages(container):
                for relation in page.metadata.relations:
                    relation_type, separator, target = relation.partition(":")
                    if separator and relation_type == "migrated-from":
                        existing_by_source[target] = page

        mapping = {old_id: page.id for old_id, page in existing_by_source.items()}
        metadata_by_old: dict[str, WikiMetadata] = {}
        created = 0
        reused = 0
        for item in plan:
            if item.old_id in mapping:
                metadata_by_old[item.old_id] = existing_by_source[item.old_id].metadata
                reused += 1
                continue
            if item.destination == "sources":
                parent_id = self._container_id("sources")
            else:
                parent_id = mapping.get(item.parent_old_id, self._container_id("wiki"))
            metadata = WikiMetadata(
                title=item.title,
                kind=item.kind,
                summary=f"Migrated {item.object_type} from the existing Notion wiki",
                tier="episodic",
                confidence=1 if item.kind == "source" else 0.6,
                relations=[f"migrated-from:{item.old_id}"],
                immutable=item.kind == "source",
            )
            response = self.client.create_page(
                parent_id,
                item.title,
                page_blocks(metadata, "Migration content pending.\n"),
            )
            mapping[item.old_id] = str(response["id"])
            metadata_by_old[item.old_id] = metadata
            created += 1

        for item in plan:
            new_id = mapping[item.old_id]
            metadata = metadata_by_old[item.old_id]
            if item.parent_old_id in mapping:
                relation_type = (
                    "source-collection"
                    if item.destination == "sources"
                    else "contained-by"
                )
                parent_relation = f"{relation_type}:{mapping[item.parent_old_id]}"
                metadata.relations = _unique([*metadata.relations, parent_relation])
            if item.object_type == "database":
                markdown = (
                    f"# {item.title}\n\n"
                    "Imported index for an existing Notion database. Its rows are copied "
                    "as child entity pages.\n"
                )
            else:
                source_page = self.client.retrieve_page(item.old_id)
                properties = _page_properties_markdown(source_page)
                content = markdown_from_blocks(self._block_tree(item.old_id))
                markdown = "\n\n".join(
                    part.strip() for part in (properties, content) if part.strip()
                ) + "\n"
                if not markdown.strip():
                    markdown = f"# {item.title}\n\nImported empty page.\n"
            markdown = _rewrite_migration_links(markdown, mapping)
            metadata.updated_at = now_iso()
            self.client.update_page_title(new_id, item.title)
            self.client.replace_content_preserving_children(
                new_id, page_blocks(metadata, markdown)
            )

        self.rebuild_index()
        manifest_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        manifest_path = manifest_dir / f"notion-copy-{timestamp}.json"
        manifest = {
            **preview,
            "created": created,
            "reused": reused,
            "mapping": mapping,
            "completed_at": now_iso(),
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        self.audit(
            "migrate-existing",
            source_root,
            f"Copied {len(plan)} objects; created {created}, reused {reused}; manifest {manifest_path}",
        )
        return {**manifest, "manifest": str(manifest_path)}

    def add_source(
        self,
        *,
        title: str,
        markdown: str,
        summary: str = "",
        origin: str | None = None,
    ) -> WikiPage:
        if self._find_in_container(title, "sources"):
            raise WikiError(
                f"Source {title!r} already exists. Raw sources are immutable; use a new title."
            )
        relations = [f"origin:{origin}"] if origin else []
        page = self.put_page(
            title=title,
            markdown=markdown,
            summary=summary,
            kind="source",
            tier="episodic",
            confidence=1,
            relations=relations,
            immutable=True,
            container="sources",
            audit=False,
        )
        self.audit("ingest-source", title, f"Created immutable source {page.id}")
        return page

    def put_page(
        self,
        *,
        title: str,
        markdown: str,
        summary: str = "",
        kind: str = "concept",
        tier: str = "working",
        confidence: float = 0.5,
        source_ids: list[str] | None = None,
        relations: list[str] | None = None,
        supersedes: list[str] | None = None,
        immutable: bool = False,
        container: str = "wiki",
        audit: bool = True,
    ) -> WikiPage:
        if tier not in TIERS:
            raise WikiError(f"Unknown tier {tier!r}; choose one of {sorted(TIERS)}")
        existing = self._find_in_container(title, container)
        if existing and existing.metadata.immutable:
            raise WikiError(f"{existing.metadata.title!r} is immutable")
        timestamp = now_iso()
        metadata = WikiMetadata(
            title=title,
            kind=kind,
            summary=summary or (existing.metadata.summary if existing else ""),
            tier=tier,
            confidence=confidence,
            source_ids=_unique((existing.metadata.source_ids if existing else []) + (source_ids or [])),
            relations=_unique((existing.metadata.relations if existing else []) + (relations or [])),
            supersedes=_unique((existing.metadata.supersedes if existing else []) + (supersedes or [])),
            immutable=immutable,
            created_at=existing.metadata.created_at if existing else timestamp,
            updated_at=timestamp,
            last_confirmed=timestamp,
            last_accessed=existing.metadata.last_accessed if existing else timestamp,
            access_count=existing.metadata.access_count if existing else 0,
        )
        if existing:
            self.client.update_page_title(existing.id, title)
            self.client.replace_children(existing.id, page_blocks(metadata, markdown))
            page_id = existing.id
            url = existing.url
            action = "update-page"
        else:
            parent_id = self._container_id(container)
            response = self.client.create_page(
                parent_id, title, page_blocks(metadata, markdown)
            )
            page_id = response["id"]
            url = str(response.get("url", _notion_url(page_id)))
            action = "create-page"
        result = WikiPage(
            page_id,
            url,
            existing.parent_id if existing else self._container_id(container),
            metadata,
            markdown,
        )
        if audit:
            self.rebuild_index()
            self.audit(action, title, f"{kind} {page_id}")
        return result

    def put_claim(
        self,
        *,
        subject: str,
        predicate: str,
        object_: str,
        confidence: float,
        source_ids: list[str],
        supersedes: list[str] | None = None,
    ) -> WikiPage:
        title = f"{subject} {predicate} {object_}"
        body = (
            f"# Claim\n\n**Subject:** {subject}\n\n"
            f"**Predicate:** {predicate}\n\n**Object:** {object_}\n\n"
            "## Evidence\n\n"
            + ("\n".join(f"- {source_id}" for source_id in source_ids) or "- No evidence recorded")
        )
        new_claim = self.put_page(
            title=title,
            markdown=body,
            summary=f"{subject} {predicate} {object_}",
            kind="claim",
            tier="semantic" if len(source_ids) > 1 else "episodic",
            confidence=confidence,
            source_ids=source_ids,
            relations=[f"subject:{slugify(subject)}", f"predicate:{predicate}"],
            supersedes=supersedes,
            container="claims",
            audit=False,
        )
        for reference in supersedes or []:
            old_claim = self.find(reference, containers=("claims",))
            old_claim.metadata.status = "superseded"
            old_claim.metadata.superseded_by = new_claim.id
            old_claim.metadata.updated_at = now_iso()
            self._replace(old_claim)
        self.rebuild_index()
        self.audit("put-claim", title, f"Claim {new_claim.id}")
        return new_claim

    def confirm_claim(self, reference: str, source_id: str | None = None) -> WikiPage:
        claim = self.find(reference, containers=("claims",))
        claim.metadata.confidence = 1 - ((1 - claim.metadata.confidence) * 0.5)
        if source_id:
            claim.metadata.source_ids = _unique([*claim.metadata.source_ids, source_id])
        claim.metadata.last_confirmed = now_iso()
        claim.metadata.updated_at = now_iso()
        if len(claim.metadata.source_ids) > 1 and claim.metadata.tier == "episodic":
            claim.metadata.tier = "semantic"
        self._replace(claim)
        self.audit("confirm-claim", claim.metadata.title, f"Confidence {claim.metadata.confidence:.3f}")
        return claim

    def find(
        self, reference: str, *, containers: tuple[str, ...] = ("wiki", "claims", "sources")
    ) -> WikiPage:
        normalized = reference.lower().replace("-", "")
        candidates: list[WikiPage] = []
        for container in containers:
            for page in self.list_pages(container):
                if page.id.lower().replace("-", "") == normalized:
                    return page
                if reference.lower() in {page.metadata.title.lower(), page.metadata.slug.lower()}:
                    return page
                if reference.lower() in page.metadata.title.lower():
                    candidates.append(page)
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            names = ", ".join(page.metadata.title for page in candidates[:5])
            raise WikiError(f"Ambiguous reference {reference!r}: {names}")
        raise WikiError(f"No wiki page matches {reference!r}")

    def list_pages(self, container: str = "wiki") -> list[WikiPage]:
        pages: list[WikiPage] = []

        def walk(parent_id: str) -> None:
            for item in self.client.child_pages(parent_id):
                page = self.read_page(
                    item["id"], parent_id=parent_id, fallback_title=item["title"]
                )
                pages.append(page)
                walk(page.id)

        walk(self._container_id(container))
        return pages

    def read_page(
        self, page_id: str, *, parent_id: str = "", fallback_title: str = "Untitled"
    ) -> WikiPage:
        page = self.client.retrieve_page(page_id)
        blocks = self._block_tree(page_id)
        title = _page_title(page) or fallback_title
        metadata = metadata_from_blocks(blocks) or WikiMetadata(
            title=title, kind="legacy", summary="Unmanaged Notion page"
        )
        parent = page.get("parent", {})
        resolved_parent = parent_id or str(parent.get("page_id", ""))
        return WikiPage(
            id=str(page["id"]),
            url=str(page.get("url", _notion_url(str(page["id"])))),
            parent_id=resolved_parent,
            metadata=metadata,
            markdown=markdown_from_blocks(blocks),
        )

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        include_sources: bool = False,
        record_access: bool = False,
    ) -> list[WikiPage]:
        tokens = [token for token in slugify(query).split("-") if len(token) > 1]
        containers = ["wiki", "claims"] + (["sources"] if include_sources else [])
        scored: list[tuple[float, WikiPage]] = []
        for container in containers:
            for page in self.list_pages(container):
                if page.metadata.status == "superseded":
                    continue
                title = page.metadata.title.lower()
                summary = page.metadata.summary.lower()
                body = page.markdown.lower()
                lexical = sum(
                    (5 if token in title else 0)
                    + (3 if token in summary else 0)
                    + min(2, body.count(token))
                    for token in tokens
                )
                if lexical:
                    score = lexical * (0.5 + self.effective_confidence(page.metadata))
                    scored.append((score, page))
        selected = [page for _, page in sorted(scored, key=lambda item: item[0], reverse=True)[:limit]]
        if record_access:
            for page in selected:
                page.metadata.last_accessed = now_iso()
                page.metadata.access_count += 1
                self._replace(page)
            if selected:
                self.audit("query", query, f"Retrieved {len(selected)} pages")
        return selected

    def context(self, query: str, *, limit: int = 8, record_access: bool = True) -> str:
        pages = self.search(query, limit=limit, include_sources=True, record_access=record_access)
        if not pages:
            return "No relevant wiki context found.\n"
        output = [f"# Wiki context: {query}"]
        for page in pages:
            output.extend(
                [
                    "",
                    f"## {page.metadata.title}",
                    f"Citation: {page.citation()}",
                    f"Kind: {page.metadata.kind} | Tier: {page.metadata.tier} | "
                    f"Confidence: {self.effective_confidence(page.metadata):.3f}",
                    "",
                    page.markdown.strip(),
                ]
            )
        return "\n".join(output).strip() + "\n"

    def effective_confidence(self, metadata: WikiMetadata) -> float:
        try:
            confirmed = datetime.fromisoformat(metadata.last_confirmed)
            if confirmed.tzinfo is None:
                confirmed = confirmed.replace(tzinfo=UTC)
            days = max(0.0, (datetime.now(UTC) - confirmed).total_seconds() / 86400)
        except ValueError:
            days = 0
        half_life = HALF_LIFE_DAYS.get(metadata.tier, HALF_LIFE_DAYS["working"])
        decay = math.pow(0.5, days / half_life)
        reinforcement = min(0.15, math.log1p(metadata.access_count) * 0.02)
        return min(1.0, metadata.confidence * decay + reinforcement)

    def decay_report(self) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for container in ("wiki", "claims"):
            for page in self.list_pages(container):
                effective = self.effective_confidence(page.metadata)
                output.append(
                    {
                        "id": page.id,
                        "title": page.metadata.title,
                        "tier": page.metadata.tier,
                        "base_confidence": page.metadata.confidence,
                        "effective_confidence": round(effective, 4),
                        "status": "stale" if effective < 0.25 else page.metadata.status,
                    }
                )
        return sorted(output, key=lambda item: item["effective_confidence"])

    def lint(self) -> dict[str, Any]:
        pages = self.list_pages("wiki")
        claims = self.list_pages("claims")
        sources = self.list_pages("sources")
        all_pages = [*pages, *claims, *sources]
        known = {page.id for page in all_pages} | {page.metadata.slug for page in all_pages}
        incoming: set[str] = set()
        issues: list[dict[str, str]] = []
        for page in [*pages, *claims]:
            metadata = page.metadata
            if not metadata.summary:
                issues.append(_issue("missing-summary", page, "Add a one-line summary"))
            if len(page.markdown.strip()) < 40:
                issues.append(_issue("thin-page", page, "Expand or consolidate this page"))
            if self.effective_confidence(metadata) < 0.25:
                issues.append(_issue("stale", page, "Confirm, supersede, or archive this knowledge"))
            if metadata.kind == "claim" and not metadata.source_ids:
                issues.append(_issue("unsupported-claim", page, "Attach at least one source ID"))
            for relation in metadata.relations:
                relation_type, separator, target = relation.partition(":")
                if not separator or relation_type == "origin":
                    continue
                if target in known:
                    incoming.add(target)
                elif relation_type not in {"subject", "predicate", "migrated-from"}:
                    issues.append(_issue("broken-relation", page, f"Missing target {target!r}"))
        for page in pages:
            if (
                page.parent_id == self._container_id("wiki")
                and page.id not in incoming
                and page.metadata.slug not in incoming
            ):
                issues.append(_issue("orphan", page, "Link this page from another wiki page"))
        superseded = [page for page in claims if page.metadata.status == "superseded"]
        return {
            "counts": {
                "wiki_pages": len(pages),
                "claims": len(claims),
                "sources": len(sources),
                "superseded_claims": len(superseded),
                "issues": len(issues),
            },
            "issues": issues,
        }

    def rebuild_index(self) -> None:
        if not self.config.containers.get("index"):
            return
        rows = ["# Wiki Index", "", "Generated from Notion page metadata."]
        for container, heading in (("wiki", "Wiki Pages"), ("claims", "Claims"), ("sources", "Sources")):
            rows.extend(["", f"## {heading}"])
            pages = self.list_pages(container)
            if not pages:
                rows.append("- None yet")
            for page in sorted(pages, key=lambda item: item.metadata.title.lower()):
                summary = page.metadata.summary or "No summary"
                rows.append(
                    f"- [{page.metadata.title}]({page.url}) - {summary} "
                    f"(confidence {self.effective_confidence(page.metadata):.2f})"
                )
        index = self.read_page(self._container_id("index"), fallback_title="_Index")
        index.metadata.updated_at = now_iso()
        self.client.replace_children(index.id, page_blocks(index.metadata, "\n".join(rows) + "\n"))

    def audit(self, action: str, subject: str, detail: str = "") -> None:
        if not self.config.containers.get("audit"):
            return
        entry = f"[{now_iso()}] {action} | {subject}"
        if detail:
            entry += f" | {detail}"
        self.client.append_children(self._container_id("audit"), markdown_to_blocks(f"- {entry}"))

    def export(self, output_dir: Path) -> int:
        output_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        for container in ("sources", "wiki", "claims"):
            directory = output_dir / container
            directory.mkdir(exist_ok=True)
            for page in self.list_pages(container):
                frontmatter = json.dumps(page.metadata.to_dict(), indent=2, sort_keys=True)
                content = f"```json\n{frontmatter}\n```\n\n{page.markdown}"
                (directory / f"{page.metadata.slug}.md").write_text(content, encoding="utf-8")
                count += 1
        self.audit("export", str(output_dir), f"Exported {count} pages")
        return count

    def _find_in_container(self, reference: str, container: str) -> WikiPage | None:
        wanted = reference.lower()
        wanted_slug = slugify(reference)
        for page in self.list_pages(container):
            if wanted in {page.metadata.title.lower(), page.id.lower()} or wanted_slug == page.metadata.slug:
                return page
        return None

    def _replace(self, page: WikiPage) -> None:
        self.client.replace_children(page.id, page_blocks(page.metadata, page.markdown))

    def _block_tree(self, block_id: str) -> list[dict[str, Any]]:
        blocks = self.client.list_children(block_id)
        for block in blocks:
            if block.get("has_children") and block.get("type") not in {
                "child_page",
                "child_database",
            }:
                block["_children"] = self._block_tree(str(block["id"]))
        return blocks

    def _container_id(self, key: str) -> str:
        page_id = self.config.containers.get(key)
        if not page_id:
            raise WikiError(f"Missing {key!r} container; run `wiki init` first")
        return page_id


def page_summary(page: WikiPage, service: WikiService | None = None) -> dict[str, Any]:
    effective = service.effective_confidence(page.metadata) if service else page.metadata.confidence
    return {
        "id": page.id,
        "url": page.url,
        "title": page.metadata.title,
        "slug": page.metadata.slug,
        "kind": page.metadata.kind,
        "tier": page.metadata.tier,
        "status": page.metadata.status,
        "confidence": page.metadata.confidence,
        "effective_confidence": round(effective, 4),
        "summary": page.metadata.summary,
        "source_ids": page.metadata.source_ids,
        "relations": page.metadata.relations,
    }


def _page_title(page: dict[str, Any]) -> str:
    for prop in page.get("properties", {}).values():
        if prop.get("type") == "title":
            return "".join(item.get("plain_text", "") for item in prop.get("title", []))
    return ""


def _notion_url(page_id: str) -> str:
    return "https://www.notion.so/" + page_id.replace("-", "")


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _issue(code: str, page: WikiPage, suggestion: str) -> dict[str, str]:
    return {
        "code": code,
        "page_id": page.id,
        "title": page.metadata.title,
        "suggestion": suggestion,
    }


def _container_body(key: str) -> str:
    descriptions = {
        "sources": "Immutable raw inputs. Add new sources; never rewrite an existing source.",
        "wiki": "LLM-maintained entity, concept, comparison, and synthesis pages.",
        "claims": "Atomic claims with evidence, confidence, lifecycle tier, and supersession links.",
        "schema": "The operating schema is defined by the repository AGENTS.md and notion-wiki skill.",
        "index": "Generated catalog of wiki pages, claims, and sources.",
        "audit": "Append-only record of wiki operations.",
    }
    return f"# {CONTAINER_TITLES[key]}\n\n{descriptions[key]}\n"


def _classify_migration_item(
    title: str, ancestors: list[str], has_children: bool
) -> str:
    lowered = title.lower()
    ancestry = " ".join(ancestor.lower() for ancestor in ancestors)
    if "sources" in ancestry:
        return "source"
    if has_children or any(word in lowered for word in ("index", "home", "overview", "directory")):
        return "index"
    if any(word in ancestry for word in ("entities", "people", "persons", "organizations", "companies")):
        return "entity"
    if "project" in ancestry:
        return "project"
    if "decision" in ancestry or "decision" in lowered:
        return "decision"
    if "procedure" in ancestry or "runbook" in ancestry:
        return "procedure"
    if "concept" in ancestry or "topic" in ancestry:
        return "concept"
    return "legacy"


def _page_properties_markdown(page: dict[str, Any]) -> str:
    rows: list[str] = []
    for name, prop in sorted(page.get("properties", {}).items()):
        if prop.get("type") == "title":
            continue
        value = _property_markdown(prop)
        if value:
            rows.append(f"- **{name}:** {value}")
    if not rows:
        return ""
    return "## Properties\n\n" + "\n".join(rows)


def _property_markdown(prop: dict[str, Any]) -> str:
    prop_type = prop.get("type")
    value = prop.get(prop_type) if prop_type else None
    if prop_type in {"title", "rich_text"}:
        return rich_text_markdown(value or [])
    if prop_type == "number":
        return "" if value is None else str(value)
    if prop_type in {"select", "status"}:
        return str((value or {}).get("name", ""))
    if prop_type == "multi_select":
        return ", ".join(str(item.get("name", "")) for item in value or [])
    if prop_type == "date":
        if not value:
            return ""
        start = str(value.get("start", ""))
        end = str(value.get("end", ""))
        return f"{start} to {end}" if end else start
    if prop_type == "checkbox":
        return "true" if value else "false"
    if prop_type in {"url", "email", "phone_number", "created_time", "last_edited_time"}:
        return "" if value is None else str(value)
    if prop_type in {"created_by", "last_edited_by"}:
        return str((value or {}).get("name") or (value or {}).get("id", ""))
    if prop_type == "people":
        return ", ".join(str(item.get("name") or item.get("id", "")) for item in value or [])
    if prop_type == "relation":
        return ", ".join(
            f"[{item.get('id', 'page')}](notion://page/{item.get('id', '')})"
            for item in value or []
        )
    if prop_type == "files":
        rendered: list[str] = []
        for item in value or []:
            file_type = item.get("type")
            url = item.get(file_type, {}).get("url", "") if file_type else ""
            name = str(item.get("name", "file"))
            rendered.append(f"[{name}]({url})" if url else name)
        return ", ".join(rendered)
    if prop_type == "formula":
        formula = value or {}
        return str(formula.get(formula.get("type"), ""))
    if prop_type == "unique_id":
        unique = value or {}
        return f"{unique.get('prefix') or ''}{unique.get('number', '')}"
    if prop_type == "rollup":
        rollup = value or {}
        rollup_type = rollup.get("type")
        return str(rollup.get(rollup_type, ""))
    return "" if value is None else str(value)


def _rewrite_migration_links(markdown: str, mapping: dict[str, str]) -> str:
    output = markdown
    compact_mapping = {
        old_id.replace("-", "").lower(): new_id for old_id, new_id in mapping.items()
    }
    for old_id, new_id in mapping.items():
        new_url = _notion_url(new_id)
        for scheme in ("page", "database"):
            output = output.replace(f"notion://{scheme}/{old_id}", new_url)
            output = output.replace(
                f"notion://{scheme}/{old_id.replace('-', '')}", new_url
            )

    def replace_notion_url(match: re.Match[str]) -> str:
        url = match.group(0)
        compact = re.sub(r"[^a-fA-F0-9]", "", url).lower()
        for old_compact, new_id in compact_mapping.items():
            if old_compact and old_compact in compact:
                return _notion_url(new_id)
        return url

    output = re.sub(r"https?://(?:www\.)?notion\.so/[^\s)]+", replace_notion_url, output)
    output = re.sub(
        r"notion://page/([a-fA-F0-9-]+)",
        lambda match: _notion_url(match.group(1)),
        output,
    )
    output = re.sub(
        r"notion://database/([a-fA-F0-9-]+)",
        lambda match: _notion_url(match.group(1)),
        output,
    )
    return output
