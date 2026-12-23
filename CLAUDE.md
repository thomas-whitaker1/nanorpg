# CLAUDE.md

Guidance for working in **nanorpg** -- a lean, terminal-based
choose-your-own-adventure engine. It records the constraints that are not
obvious from the code alone. The full content-authoring schema lives in
[docs/STORY_FORMAT.md](docs/STORY_FORMAT.md); keep that authoritative for the
JSON format. The README is for players: keep reference material out of it.

## The three principles (these outrank convenience)

1. **Zero runtime dependencies.** Nothing third-party is imported at play time.
   Dev tools (ruff/mypy/pytest/coverage) are an optional `dev` extra only.
   Enforced by `tests/test_imports.py`, which AST-scans every module under
   `src/nanorpg` against `sys.stdlib_module_names`. The opt-in MCP server
   (`src/nanorpg_mcp`) lives *outside* that boundary because it imports the
   `mcp` SDK; the same test asserts no engine module imports it back. Never
   "fix" a third-party import by widening the allowlist; move the code out.
2. **Runs in any terminal.** Only widely-supported ANSI escapes; color
   auto-detects and degrades to plain text. Everything the engine prints --
   prose, structure, error messages -- is ASCII-only (no box-drawing,
   em-dashes, or curly quotes; use `--`, `"`, `...`). Enforced by
   `tests/test_ascii_output.py`. No raw-mode/termios; input is line-based.
3. **Dumb engine, modular content.** The engine knows nothing about any
   specific story. Swapping games = swapping the content directory. Never bake
   story-specific logic, flag names, or text into the engine.

## Architecture

Layering in `src/nanorpg/engine/`:

- **`shapes.py`** -- `ShapeChecker`: "type-check parsed JSON and name the
  offender" checks, bound to an injected exception type (`ContentError` for
  content, `SaveError` for saves -- only the exception differs between layers).
  Also owns `check_printable` (the ASCII gate) and `duplicate_key_hook`
  (repeated JSON keys are rejected). Add checks here, not inline.
- **`models.py`** -- frozen dataclasses with `from_dict` parsing; defines
  `ContentError`/`ValidationError`. `AddonSpec` is the inert record of a
  story's declared addon; live addons are resolved later.
- **`loader.py`** -- parses a story directory; `StorySource` registry +
  `load_any` for pluggable formats; `merge_stories` is the append-only fold
  behind `--with` expansions (new scenes added, existing scenes patched with
  choices appended so base indices and `once` keys stay stable).
- **`bundle.py`** / **`scaffold.py`** / **`graph.py`** / **`replay.py`** --
  opt-in plugins behind `--export`/`--new`/`--graph`/`--record`/`--replay`.
  The CLI composes them; the loader and play loop never import them. Replay
  steps are `(scene_id, authored index)`, never typed position; a rewind
  (`back`/`load`/`reset`) breaks a recording and is reported, not repaired.
- **`validator.py`** -- static graph checks, separate from the loader on
  purpose. Fatal problems raise with all problems listed at once; unreachable
  scenes are non-fatal warnings.
- **`analysis/`** -- offline checker behind `--check` (state-space walk +
  pluggable `Check`s) and `--validate` (walk-free `StaticCheck` author lint).
  A `StaticCheck` takes no walk -- that is how a check declares it costs
  nothing, which is what lets `--validate` afford it. Never imported by the
  play loop.
- **`state.py`** -- mutable `GameState` + evaluate/apply/commit.
- **`renderer.py`**, **`input.py`** -- I/O, fully injectable for tests.
- **`extensions/`** -- two extension points: *commands* (stateless word ->
  `run(ctx)`) and *addons* (stateful, lifecycle hooks, may contribute header
  lines and choice notes). Addons are content-declared in `meta.json`,
  resolved by `build_addons` via `ADDON_REGISTRY`, instantiated per `Game`,
  and off by default. New hooks are added only when a real addon consumes them
  (the 100% gate forbids empty hooks).
- **`save.py`** -- versioned JSON save/load.
- **`game.py`** -- the loop; natively handles only choice numbers and quit.
- **`cli.py`** -- the composition root: story resolution, `--with` overlays
  merged *before* validation, addons resolved from `meta.json`.
- **`src/nanorpg_mcp/`** -- opt-in MCP authoring server, designed for small
  models; a second composition root over the same functions the CLI composes.
  `server.py` is the only module importing `mcp`; tools are plain functions in
  `tools.py` whose pydantic `Field` descriptions, `Literal` enums and
  `inputs.py` TypedDicts (mirroring the scene JSON, `"if"` included) *are* the
  schema a model reads -- every parameter must be described (tested). Every
  tool answers the one shape in `results.py`: `ok`, `problems` (severity,
  stable `code`, scene/choice, the engine message verbatim, a `fix` keyed off
  the code) and `next_steps` naming the tool to call. `reading.py` reads a
  story mid-draft and even unparsed (raw scene JSON); `writing.py` parses
  before writing, writes atomically, and answers only about what was written;
  `playtest.py` replays authored indices statelessly. No resource is a
  hand-written copy: format topics slice `docs/STORY_FORMAT.md` and craft
  topics slice `docs/AUTHORING.md` (both copied into the wheel at build time
  by `_build_hooks.py` via `setup.py`; an editable install reads `docs/`).

## Key design decisions (don't re-litigate these)

- `GameState` carries the current scene id; a save file is the serialized state.
- Conditions are AND across populated fields; an empty field imposes no
  constraint; a missing var reads as `0`. Operators: `eq ne lt lte gt gte`.
- Validator messages use 0-based choice indices and ASCII `->`.
- Reading untrusted content never leaks a traceback: the load paths catch
  `UnicodeDecodeError` on read and `(ValueError, RecursionError)` on
  `json.loads`. Don't narrow these back to `json.JSONDecodeError`.
- Unknown JSON fields and repeated JSON keys are rejected at parse time.
  Numbers reject `bool`. Content strings must be printable ASCII (tab/newline
  excepted), enforced at parse time across the whole content and save surface.
- Inventory holds distinct items (add dedups); use a `var` for counts.
- `once` is keyed `scene_id#index` in `GameState.consumed`.
- Art renders verbatim at column 0; title/text/choices get a 2-space margin.
- `Game.read_line` resolves `input` lazily so it's monkeypatchable; never
  capture a builtin as a default argument.
- Save files store sets as sorted lists, carry a `version` int, and a load is
  refused if its `scene` isn't in the current story.

## Conventions

- Python 3.11+, full type hints, `mypy --strict`, `from __future__ import
  annotations` everywhere.
- Content models are frozen dataclasses using tuples; parse raw JSON via
  `from_dict` -- the rest of the engine never touches raw dicts.
- Error messages are written for story authors, naming the offending
  scene/choice/field.
- `ruff` for lint + format (line-length 88; rule groups `E W F I UP B SIM C4
  RUF`).
- Tests use small inline fixtures with injected I/O, not the bundled stories.
  Shipped content is guarded once by `tests/test_shipped_content.py`, which
  discovers stories and expansions from the filesystem -- never pin a scene
  count, title, or start id in a test. A `"check": "regions"` story's witness
  routes live beside it in `witnesses.json` (package data, so a plain
  `--check` is quick for everyone) and its frozen contract in
  `tests/contracts/<story>/`, found by directory name; the test needs
  zero findings, every region proven, every target confirmed, and the
  contract matched.
- **100% line and branch coverage is enforced.** Don't paper over unreachable
  code with `# pragma: no cover` -- if it can't run, delete it. Conditional
  *expressions* are invisible to branch coverage; those need a test asserting
  the rendered text.
- Commits are conventional (`feat(scope): ...`).

## Dev workflow

```sh
pip install -e ".[dev]"
ruff check
ruff format --check
mypy src
coverage run -m pytest && coverage report   # must report 100%
```

Play while iterating:

```sh
printf '1\n1\n1\n1\n1\nquit\n' | python -m nanorpg --story demo --no-color
```

For a path you mean to walk more than once, prefer `--record`/`--replay` over
a pipeline of numbers: a typed number is a position, so a piped script follows
an added gate silently, while a recording names the scene and authored index.

Both `nanorpg` (console script) and `python -m nanorpg` are entry points and
must keep working; the bundled demo must remain playable to its three endings.

## Gotchas

- Content ships as package data (`content/**/*.json|txt`). After adding
  content files, verify a built wheel includes them (`pip wheel . --no-deps`).
- Oath and Ivory (`content/ivory`, ~930 scenes): check it with `--check
  --against tests/contracts/ivory`. After editing its scenes, keep
  `content/ivory/witnesses.json` complete (`--witness-out`, or the MCP witness
  tools), or `--check` searches for the missing routes itself, slowly. Edits
  that change a region's outcomes are contract changes: refresh the file under
  `tests/contracts/ivory/` on purpose and log it in
  `docs/kingdom/SKELETON_NOTES.md`. Its design notes live in `docs/kingdom/`,
  never beside the content, and stay out of the public copy (`export-ignore`).
- A test that drives `Game.run` must be able to quit: the loop re-prompts at
  an ending, so bound every scripted reader (`next(feed, "quit")`).
- `.gitattributes` normalizes line endings to LF; don't fight it.
- A renamed heading in `docs/STORY_FORMAT.md` or `docs/AUTHORING.md` breaks
  `get_reference` topics loudly (tested).
- `docs/design/` is public: write how things work, with no names, dates, issue
  numbers or accounts of particular runs. Those go in `docs/internal/`, which
  stays out of the public copy (`export-ignore`), as `docs/kingdom/` does.
- `setup.py` and `_build_hooks.py` exist only to copy those two documents into
  the wheel; all metadata stays in `pyproject.toml`.
- Changing what an MCP tool returns? Dogfood it with small models: they find
  blocking problems no unit test does -- e.g. that a story which does not
  parse could not be read at all.

## If asked to extend

- New scene/condition/effect features: update `models.from_dict`, `state`,
  `validator`, `docs/STORY_FORMAT.md`, and add tests -- keep coverage at 100%.
- New player commands: add an `extensions/<name>.py` exporting a `Command`,
  add it to `DEFAULT_COMMANDS`, add a unit test. No edits to `input`/`game`.
- New stateful features: subclass `Addon`, register it in `ADDON_REGISTRY` so
  a story can declare it in `meta.json`.
- New stories: drop a directory and run `nanorpg --story PATH`; no engine
  changes. New expansions: an ordinary story layered with `--with`; because
  merging is append-only, never renumber or remove a base scene's choices.
- Tempting but forbidden: any third-party runtime import, non-ASCII output,
  story-specific logic in the engine.
