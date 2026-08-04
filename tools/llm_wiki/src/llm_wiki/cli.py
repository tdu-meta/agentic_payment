from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .config import ConfigError, WikiConfig, find_config, notion_token
from .notion import NotionClient, NotionError
from .service import WikiError, WikiService, page_summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wiki", description="Maintain an LLM wiki in Notion")
    parser.add_argument("--config", type=Path, help="Path to .llm-wiki.toml")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="Create the wiki containers under a Notion page")
    init.add_argument("--root-page-id", required=True)

    subparsers.add_parser("doctor", help="Check Notion credentials and container access")

    source = subparsers.add_parser("source", help="Manage immutable raw sources")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    source_add = source_sub.add_parser("add", help="Add a file, URL, or stdin as a source")
    source_add.add_argument("input", help="File path, URL, or - for stdin")
    source_add.add_argument("--title")
    source_add.add_argument("--summary", default="")

    page = subparsers.add_parser("page", help="Manage compiled wiki pages")
    page_sub = page.add_subparsers(dest="page_command", required=True)
    page_put = page_sub.add_parser("put", help="Create or update a compiled page")
    page_put.add_argument("title")
    page_put.add_argument("--body", required=True, help="Markdown file or - for stdin")
    page_put.add_argument("--summary", default="")
    page_put.add_argument("--kind", default="concept")
    page_put.add_argument("--tier", choices=("working", "episodic", "semantic", "procedural"), default="working")
    page_put.add_argument("--confidence", type=float, default=0.5)
    page_put.add_argument("--source", action="append", default=[])
    page_put.add_argument("--relation", action="append", default=[])

    claim = subparsers.add_parser("claim", help="Manage evidence-backed atomic claims")
    claim_sub = claim.add_subparsers(dest="claim_command", required=True)
    claim_put = claim_sub.add_parser("put", help="Create a claim and optionally supersede older claims")
    claim_put.add_argument("--subject", required=True)
    claim_put.add_argument("--predicate", required=True)
    claim_put.add_argument("--object", dest="object_", required=True)
    claim_put.add_argument("--confidence", type=float, default=0.5)
    claim_put.add_argument("--source", action="append", default=[])
    claim_put.add_argument("--supersedes", action="append", default=[])
    claim_confirm = claim_sub.add_parser("confirm", help="Reinforce a claim with optional evidence")
    claim_confirm.add_argument("reference")
    claim_confirm.add_argument("--source")

    get = subparsers.add_parser("get", help="Read a page by ID, slug, or title")
    get.add_argument("reference")
    get.add_argument("--json", action="store_true")

    list_command = subparsers.add_parser("list", help="List pages in one wiki layer")
    list_command.add_argument("--kind", choices=("wiki", "claims", "sources"), default="wiki")

    search = subparsers.add_parser("search", help="Search wiki metadata and page content")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--include-sources", action="store_true")

    context = subparsers.add_parser("context", help="Render cited context for an LLM query")
    context.add_argument("query")
    context.add_argument("--limit", type=int, default=8)
    context.add_argument("--no-record-access", action="store_true")

    subparsers.add_parser("lint", help="Report stale, unsupported, thin, broken, and orphan content")
    subparsers.add_parser("decay", help="Report effective confidence after retention decay")

    migrate = subparsers.add_parser(
        "migrate", help="Copy an existing Notion page tree into the managed wiki"
    )
    migrate.add_argument(
        "--from-page-id",
        help="Existing wiki root; defaults to the configured root page",
    )
    migrate.add_argument(
        "--apply",
        action="store_true",
        help="Perform the copy; without this flag only print a migration plan",
    )
    migrate.add_argument(
        "--manifest-dir",
        type=Path,
        default=Path(".llm-wiki-migrations"),
        help="Directory for reversible old-to-new ID manifests",
    )

    log = subparsers.add_parser("log", help="Append a manual audit entry")
    log.add_argument("action")
    log.add_argument("subject")
    log.add_argument("--detail", default="")

    export = subparsers.add_parser("export", help="Export sources, pages, and claims to Markdown")
    export.add_argument("output_dir", type=Path)
    return parser


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service: WikiService | None = None
    try:
        config_path = (args.config or find_config()).expanduser().resolve()
        if args.command == "init":
            config = WikiConfig(root_page_id=args.root_page_id)
        else:
            config = WikiConfig.load(config_path)
            config.validate_initialized()
        client = NotionClient(notion_token(), notion_version=config.notion_version)
        service = WikiService(config, client)
        return _dispatch(args, service, config_path)
    except (ConfigError, NotionError, WikiError, httpx.HTTPError, OSError) as error:
        print(f"wiki: {error}", file=sys.stderr)
        return 2
    finally:
        if service:
            service.client.close()


def main() -> None:
    raise SystemExit(run())


def _dispatch(args: argparse.Namespace, service: WikiService, config_path: Path) -> int:
    if args.command == "init":
        _json({"config": str(config_path), "containers": service.initialize(config_path)})
    elif args.command == "doctor":
        report = service.doctor()
        _json(report)
        return 0 if report["ok"] else 1
    elif args.command == "source" and args.source_command == "add":
        content, inferred_title, origin = _read_source(args.input)
        page = service.add_source(
            title=args.title or inferred_title,
            markdown=content,
            summary=args.summary,
            origin=origin,
        )
        _json(page_summary(page, service))
    elif args.command == "page" and args.page_command == "put":
        page = service.put_page(
            title=args.title,
            markdown=_read_text(args.body),
            summary=args.summary,
            kind=args.kind,
            tier=args.tier,
            confidence=args.confidence,
            source_ids=args.source,
            relations=args.relation,
        )
        _json(page_summary(page, service))
    elif args.command == "claim" and args.claim_command == "put":
        claim = service.put_claim(
            subject=args.subject,
            predicate=args.predicate,
            object_=args.object_,
            confidence=args.confidence,
            source_ids=args.source,
            supersedes=args.supersedes,
        )
        _json(page_summary(claim, service))
    elif args.command == "claim" and args.claim_command == "confirm":
        claim = service.confirm_claim(args.reference, args.source)
        _json(page_summary(claim, service))
    elif args.command == "get":
        page = service.find(args.reference)
        if args.json:
            _json({**page_summary(page, service), "markdown": page.markdown})
        else:
            print(f"# {page.metadata.title}\n\nSource: {page.url}\n\n{page.markdown}", end="")
    elif args.command == "list":
        _json([page_summary(page, service) for page in service.list_pages(args.kind)])
    elif args.command == "search":
        pages = service.search(
            args.query, limit=args.limit, include_sources=args.include_sources
        )
        _json([page_summary(page, service) for page in pages])
    elif args.command == "context":
        print(
            service.context(
                args.query,
                limit=args.limit,
                record_access=not args.no_record_access,
            ),
            end="",
        )
    elif args.command == "lint":
        _json(service.lint())
    elif args.command == "decay":
        _json(service.decay_report())
    elif args.command == "migrate":
        _json(
            service.migrate_existing(
                source_root_id=args.from_page_id,
                apply=args.apply,
                manifest_dir=args.manifest_dir,
            )
        )
    elif args.command == "log":
        service.audit(args.action, args.subject, args.detail)
        _json({"ok": True})
    elif args.command == "export":
        count = service.export(args.output_dir.resolve())
        _json({"output_dir": str(args.output_dir.resolve()), "pages": count})
    return 0


def _read_source(value: str) -> tuple[str, str, str]:
    if value == "-":
        return sys.stdin.read(), "Untitled source", "stdin"
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"}:
        response = httpx.get(value, follow_redirects=True, timeout=30)
        response.raise_for_status()
        title = Path(parsed.path).name or parsed.netloc
        return response.text, title, value
    path = Path(value).expanduser().resolve()
    return path.read_text(encoding="utf-8"), path.stem, str(path)


def _read_text(value: str) -> str:
    return sys.stdin.read() if value == "-" else Path(value).expanduser().read_text(encoding="utf-8")


def _json(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
