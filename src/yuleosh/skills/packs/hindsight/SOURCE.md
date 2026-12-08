# Hindsight Skill Pack — Source & Attribution

This pack vendors the upstream `hindsight-docs` skill verbatim so yuleOSH
agents can reference the canonical Hindsight memory model (memory banks,
retain / recall / reflect, dispositions, mental models, retrieval strategies)
without a network fetch at runtime.

- Upstream repository: https://github.com/hindsightai/hindsight
- Skill source: `skills/hindsight-docs/SKILL.md` on the `main` branch
  (`https://raw.githubusercontent.com/hindsightai/hindsight/main/skills/hindsight-docs/SKILL.md`).
- Vendored date: 2026-12-08.
- License: see the upstream repository. Only the documentation skill text is
  included here; no Hindsight runtime, server, SDK, or vector-store code is
  copied.

yuleOSH does **not** run the Hindsight server or depend on its SDKs. The
conceptual model is re-implemented natively and deterministically inside
`yuleosh memory` (SQLite + FTS5, no external services). See the
`yuleosh-hindsight-memory` built-in skill for the exact concept → CLI mapping.

To refresh the vendored content, re-fetch the upstream `SKILL.md` and
re-run `scripts/generate-hindsight-pack.py` (or regenerate
`packs/hindsight/skills.json`).
