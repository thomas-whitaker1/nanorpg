# Changelog

## 1.0.0 (2026-08-05)

Initial public release.

- Stdlib-only engine: render/input/mutate/transition loop over JSON story
  directories with optional ASCII art, color auto-detection (`NO_COLOR`
  honored), and line-based input that runs in any terminal.
- Three bundled stories (`demo`, `olympiad`, `convention`) plus three `--with`
  expansion packs for `olympiad`.
- Authoring tools: `--new` scaffold, `--validate` (static checks + author
  lint), `--check` (state-space walk: soft-locks, dead choices, ghost scenes,
  reachable endings), `--graph` (DOT/Mermaid), `--record`/`--replay`,
  `--export` single-file `.nanostory` bundles.
- Opt-in engine addons declared per story: `undo`, `locked`, `status`.
- Versioned JSON saves; `save`/`load`/`reset`/`back` commands.
- Optional MCP authoring server (`pip install "nanorpg[mcp]"`, `nanorpg-mcp`)
  exposing the authoring checks as tools and the schema as resources.
