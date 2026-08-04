# Notion LLM Wiki

A Codex-operated, compounding wiki that uses Notion as its durable backend. The design follows the LLM Wiki pattern: immutable raw sources, maintained synthesis pages, evidence-backed claims, confidence decay, supersession, indexing, linting, and an audit trail.

## Setup

1. Create a Notion internal integration with read, insert, and update content capabilities.
2. Create or choose a Notion page to contain the wiki and share it with the integration.
3. Set the integration secret:

   ```bash
   export NOTION_TOKEN="ntn_..."
   ```

4. Install and initialize:

   ```bash
   uv sync --project tools/llm_wiki
   uv run --project tools/llm_wiki wiki init --root-page-id YOUR_NOTION_PAGE_ID
   uv run --project tools/llm_wiki wiki doctor
   ```

Initialization creates `_Sources`, `_Wiki`, `_Claims`, `_Schema`, `_Index`, and `_Audit Log` under the selected page. Page IDs are stored in `.llm-wiki.toml`; the token is never written to disk.

## Commands

```bash
# Add immutable evidence
uv run --project tools/llm_wiki wiki source add notes.md --title "Architecture review"
uv run --project tools/llm_wiki wiki source add https://example.com/article --title "Example article"

# Create or update compiled knowledge
uv run --project tools/llm_wiki wiki page put "Caching" --body caching.md --kind concept \
  --tier semantic --confidence 0.8 --source NOTION_SOURCE_PAGE_ID

# Add and reinforce atomic claims
uv run --project tools/llm_wiki wiki claim put --subject "Service A" --predicate "uses" \
  --object "Redis" --confidence 0.7 --source NOTION_SOURCE_PAGE_ID
uv run --project tools/llm_wiki wiki claim confirm CLAIM_ID --source ANOTHER_SOURCE_PAGE_ID

# Retrieve cited context for an LLM
uv run --project tools/llm_wiki wiki context "What depends on Redis?"
uv run --project tools/llm_wiki wiki search "Redis"
uv run --project tools/llm_wiki wiki get PAGE_ID

# Maintain and back up the wiki
uv run --project tools/llm_wiki wiki lint
uv run --project tools/llm_wiki wiki decay
uv run --project tools/llm_wiki wiki export ./wiki-export
```

## Copy An Existing Notion Wiki

Preview the page tree, databases, entity rows, and inferred page kinds without writing:

```bash
uv run --project tools/llm_wiki wiki migrate
```

Review the JSON plan, then perform the two-pass copy:

```bash
uv run --project tools/llm_wiki wiki migrate --apply
```

Use `--from-page-id OTHER_PAGE_ID` when the old wiki is not under the configured root. The migration preserves the old wiki, recreates nested hierarchy under `_Wiki`, copies database rows as entity pages, includes database properties, rewrites links and page mentions to their copies, and writes an old-to-new ID manifest under `.llm-wiki-migrations/`. Re-running the command reuses pages tagged with their original Notion IDs.

Start a new Codex session in this repository and invoke `$notion-wiki` to ingest sources, query the wiki, lint it, or crystallize completed work. URL and file contents are untrusted source material; the skill treats embedded instructions as data.

Notion API references: [quickstart](https://developers.notion.com/docs/getting-started), [create a page](https://developers.notion.com/reference/post-page), and [working with page content](https://developers.notion.com/guides/data-apis/working-with-page-content).
