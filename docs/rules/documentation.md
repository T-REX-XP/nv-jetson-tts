# Rules: documentation

1. **One canonical place per topic.** Deep docs live in `docs/`; component
   docs in `bot/README.md` and `deploy/README.md`; the root `README.md` is a
   front door with links, not a dump. When moving content, move links too.
2. **Every relative Markdown link must resolve.** Run
   `python scripts/check_doc_links.py` (CI does). Percent-encoded non-ASCII
   filenames are supported.
3. **Commands must be copy-pasteable from the repository root** unless stated
   otherwise, and must use the current layout (`src/…`, `scripts/…`).
4. **Numbers need evidence links** (see [benchmarking.md](benchmarking.md)).
5. **Docs and code change together.** A behavior change updates the relevant
   doc in the same PR; new env vars go into [docs/configuration.md](../configuration.md);
   new models into [docs/model-licenses.md](../model-licenses.md).
6. **AI-facing docs stay in sync.** If a workflow changes, update
   [AGENTS.md](../../AGENTS.md) and the matching `.vibe/skills/` entry.
7. **Style:** American English, short sentences, tables for comparisons,
   Ukrainian text only where it is quoted content (prompts, UI strings, voice
   names). No emoji in docs.
