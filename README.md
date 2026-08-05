# nanorpg

A lean, terminal-based engine for **choose-your-own-adventure** games with small
ASCII-art vignettes. It ships with three stories you can play the moment you
install it -- a cozy `demo`, plus the longer `olympiad` and `convention` -- and
it will run any story directory you point it at.

Three principles drive the design:

1. **Lean / zero runtime dependencies.** The engine runs on a stdlib-only Python
   install. Nothing third-party is imported at play time (a test enforces this).
2. **Runs in any terminal.** Only widely-supported ANSI escapes, with color
   auto-detection and the [`NO_COLOR`](https://no-color.org/) convention, so
   output degrades cleanly to plain text on a dumb terminal.
3. **Modular content, dumb engine.** The engine knows nothing about any specific
   story. Swapping games means swapping the content directory -- no engine code
   changes.

---

## Install

Python **3.11+**, no other runtime dependencies.

```sh
pip install -e .
pip install -e ".[dev]"   # adds the linter, type checker and tests
```

## Play

```sh
nanorpg                 # choose a bundled story from a menu
python -m nanorpg       # identical to the above
nanorpg --story demo    # skip the menu: play a bundled story by name
nanorpg --story PATH    # play an external story directory or .nanostory file
nanorpg --list          # list the bundled stories and exit
```

Options:

| Flag                  | Effect                                                       |
| --------------------- | ------------------------------------------------------------ |
| `--story NAME-OR-PATH`| Play a bundled story by name, or a story directory / `.nanostory` file by path; skips the menu. |
| `--with PATH`         | Layer an expansion onto `--story`; repeatable, applied in order. See [Expansions](#expansions---with). |
| `--list`              | List the bundled stories, then exit.                         |
| `--new PATH`          | Write a new, ready-to-play story directory at `PATH`, then exit. Refuses a path that already holds anything. |
| `--save PATH`         | Use `PATH` as the save file (default: `./nanorpg.nanosave`). |
| `--no-color`          | Force plain text (also honored via the `NO_COLOR` env var).  |
| `--validate`          | Load and validate the story, report problems and author-lint notes, then exit. |
| `--check`             | Deep state-aware structural analysis of the story, then exit. |
| `--max-states N`      | State budget for `--check` (default: 500000).                |
| `--export PATH`       | Export the story to a single-file `.nanostory` bundle, then exit. |
| `--graph PATH`        | Write the story's scene graph to `PATH` for a visualizer, then exit. |
| `--graph-format FMT`  | `dot` (Graphviz, the default) or `mermaid`.                  |
| `--graph-labels MODE` | Node labels: `id` (default) or `text` (id plus the start of the scene text). |
| `--record PATH`       | Play normally, writing the path taken to `PATH`.             |
| `--replay PATH`       | Drive play from a recording; report whether it still reaches its ending. |
| `--version`           | Print the version and exit.                                  |

At the prompt, type the **number** of a choice and press Enter, or a
meta-command (`help` lists exactly what the running story enables): `reset`
(start over), `save` / `load`, `quit` (also Ctrl-D / Ctrl-C), and `back` (undo;
offered only when the story enables the [`undo` addon](#addons-addons)).

A scene with no available choices is an **ending**.

### Sharing a story

To hand a story around as a single file, export it to a `.nanostory` bundle --
one self-contained JSON file, validated before it is written. It works anywhere
`--story` does:

```sh
nanorpg --story mytale --export mytale.nanostory
nanorpg --story mytale.nanostory
```

### Seeing the shape (`--graph`)

`--graph` writes the scene graph as text for a visualizer -- nodes are scenes,
edges are choices:

```sh
nanorpg --story olympiad --graph olympiad.dot            # Graphviz (default)
nanorpg --story olympiad --graph olympiad.mmd --graph-format mermaid
```

Feed the result to Graphviz (`dot -Tsvg olympiad.dot -o olympiad.svg`), Mermaid,
or any online viewer. Styling: a **bold** node is the start; a
**double-outlined**/**rounded** node is an ending; a **dashed** node is
unreachable. A **solid** edge is a free choice, **dashed** is gated,
**dotted**/**thick** is `once` (gated wins when both). Like `--export`,
`--graph` runs after expansions are merged. The render is purely structural and
instant; state-aware questions belong to `--check`.

### Recording a path (`--record` / `--replay`)

Piping numbers to replay a branch is fragile: a typed number is a *position
among the choices currently available*, so adding a gate silently sends the same
script somewhere else. `--record` writes the path down properly as you play:

```sh
nanorpg --story olympiad --record crown.nanopath
nanorpg --story olympiad --replay crown.nanopath      # walk it again
```

A recording stores each step as the scene id plus the choice's **authored
index** (the same key `once` markers use, which append-only expansion merging
keeps valid), plus the choice's text so the file reads as a description of the
path. `--replay` plays it through the ordinary loop and exits `0` only if every
step was taken *and* play ended in the recorded `ending`; otherwise it stops at
the first step that no longer fits and names it, exiting `1`:

```
nanorpg: replay diverged:
step 4 ('Offer the trainer silver'): choice 2 of scene 'p03_yard' is not available
```

The `label` is descriptive and never compared (rewording a choice is a
legitimate edit), and there is no per-step snapshot of flags or vars -- that
would make every ordinary content edit "diverge". One caveat: `back`, `load` and
`reset` rewind play, so a session using them does not record one straight path;
`--record` warns, naming the step where the trail broke, and `--replay` stops
there.

### Expansions (`--with`)

An expansion is itself an ordinary story (a directory or `.nanostory` bundle),
layered onto a base at launch; `--with` is repeatable and applies in order:

```sh
nanorpg --story mytale --with cellar-pack --with winter-event
```

The base story stays untouched on disk. Merging is **append-only**:

- a scene id new to the base is **added**;
- a scene id the base already has is **patched** -- the expansion's choices are
  *appended* (base choices keep their numbers, so existing saves stay valid),
  and its `text`/`art` replace the base's only if set. A patch like
  `{"text": "", "choices": [...]}` grafts a new branch onto a base scene
  without disturbing its prose.

So a "hidden cellar" pack can add a `Cellar` choice to the base `tavern` scene
*and* supply the `cellar` scene it leads to, without editing the base. Art ids
must stay unique across layers; the base owns `title` and `start`; declared
`addons` are unioned. The merged story is validated as a whole, so a dangling
link between base and pack is caught before play. `--export` exports the merged
result.

Three worked examples ship in the repo, all layering onto `olympiad`:
[`olympiad-sideshows`](expansions/olympiad-sideshows) (four optional historical
vignettes), [`olympiad-rivals`](expansions/olympiad-rivals) (a recurring rival
threaded across three acts), and
[`olympiad-heavy-purse`](expansions/olympiad-heavy-purse) (a Corinthian fixer
whose silver earns a new ending):

```sh
nanorpg --story olympiad --with expansions/olympiad-rivals
./play-olympiad.sh        # bash: olympiad with every expansion layered on
```

(On Windows, run the `nanorpg --story olympiad --with ...` form directly; the
`play-*.sh` launchers are bash scripts.)

---

## Authoring a story

A story is just a directory. The engine loads it, validates the whole graph
**before play begins**, and fails loudly with a human-readable message if
anything is broken.

```
mystory/
├─ meta.json      # { "title": ..., "start": "<scene id>" }
├─ scenes/        # one or more *.json files, merged into one scene map
└─ art/           # <art_id>.txt raw ASCII art (optional)
```

Run it with `nanorpg --story path/to/mystory`.

The rest of this section is the **reference**: every field, what it means, and
what is rejected. For the craft -- how to branch without exploding the graph,
flags versus vars, ending ladders, and what any of it costs `--check` -- see the
[author's guide](docs/AUTHORING.md).

### Starting from a scaffold (`--new`)

`--new` writes a complete story you can play immediately -- the
[minimal story](#a-complete-minimal-story) at the end of this section, plus an
empty `art/` directory. It validates and `--check`s clean out of the box.

```sh
nanorpg --new mystory
nanorpg --story mystory     # it already plays
```

`--new` refuses a path that already holds anything (an existing *empty*
directory is fine), and if a write fails partway it removes what it made.

> The snippets below are **annotated** with `//` comments for explanation. Real
> files are strict JSON — no comments, no trailing commas.

**Every string in a story must be printable ASCII.** That covers the title,
scene ids, scene text, choice labels and locked text, flag/item/var names, and
the contents of your art files — tabs and newlines are the only exceptions.
Anything else is refused at load with a message naming the field and the
offending code point, which keeps the "runs in any terminal" promise honest: a
downloaded story cannot repaint or spoof your terminal, and nothing turns into
mojibake. Write `--` for a dash and `"` for quotes.

### `meta.json`

```jsonc
{
  "title": "My Story",   // shown as the screen header
  "start": "front_door", // id of the first scene; must exist
  "addons": ["undo", "locked"] // optional; opt-in engine features (see below)
}
```

Unknown top-level fields are rejected (to catch typos like `"addonz"`).

#### Addons (`addons`)

Addons are **opt-in**: a story runs only the engine features it declares here.
Each entry is a bare name string or an object `{ "name": ..., }` carrying that
addon's options. An unknown name fails the load, naming the addons this build
provides.

| Name     | Options                                  | Effect                                                        |
| -------- | --------------------------------------- | ------------------------------------------------------------- |
| `undo`   | none                                     | Adds the `back` command; steps and `reset` become undoable.   |
| `locked` | none                                     | Shows a gated choice's `locked` text as a dimmed hint.        |
| `status` | `vars` (list of names), `items` (bool)   | Draws a one-line status bar of those vars (and held items).   |

```jsonc
"addons": [
  "undo",
  "locked",
  { "name": "status", "vars": ["vigor", "charis"], "items": true }
]
```

### Scenes (`scenes/*.json`)

Every file is a JSON object mapping **scene id → scene**. All files in `scenes/`
are merged into one map; **scene ids are global** and are the only links between
scenes. Defining the same id twice -- in two files or twice within one file --
is an error rather than a silent overwrite, as is repeating any key within a
single JSON object. A scene:

```jsonc
{
  "front_door": {
    "art": "cottage",          // optional; -> art/cottage.txt. Omit for no art.
    "text": "A thatched cottage glows amber in the dusk. The door is shut.",
    "choices": [               // optional; omit (or empty) to make this an ending
      { "label": "Knock softly", "goto": "inside" }
    ]
  }
}
```

| Field     | Required | Meaning                                              |
| --------- | -------- | ---------------------------------------------------- |
| `text`    | yes      | The narrative shown for the scene.                   |
| `art`     | no       | Art id; loads `art/<id>.txt` (rendered verbatim).    |
| `choices` | no       | List of choices. None available ⇒ this is an ending. |

### Choices

```jsonc
{
  "label": "Take the honey cake from the sill",  // shown next to the number
  "goto": "front_door",        // destination scene id (self-goto: act, then stay)
  "effect": { ... },           // optional: state change applied when taken
  "if": { ... },               // optional: condition gating visibility
  "once": true,                // optional: choice disappears after being taken
  "locked": "The door is barred."  // optional: shown (dimmed) while `if` fails
}
```

| Field    | Required | Meaning                                                       |
| -------- | -------- | ------------------------------------------------------------- |
| `label`  | yes      | Text shown for the choice.                                    |
| `goto`   | yes      | Destination scene id. A self-goto re-renders the same scene.  |
| `effect` | no       | State mutation applied **before** transitioning (see below).  |
| `if`     | no       | Condition; the choice is hidden unless it passes (see below). |
| `once`   | no       | If `true`, the choice is removed after being taken once.      |
| `locked` | no       | Hint text shown (dimmed, unselectable) while `if` fails, instead of hiding the choice. |

A choice whose `if` fails is hidden. Give it `locked` text and -- when the story
enables the [`locked` addon](#addons-addons) -- it is instead shown as a dimmed,
unnumbered hint that a path exists but is currently barred. A consumed `once`
choice is always hidden, never shown locked.

### Conditions (`if`)

Every key is optional, and **every key present must pass** (logical AND). An
empty/absent key imposes no requirement. No expression strings, no `eval` — just
structured checks:

```jsonc
{
  "all":   ["flag_a", "flag_b"],   // all of these flags are set
  "any":   ["flag_c", "flag_d"],   // at least one of these flags is set
  "none":  ["flag_e"],             // none of these flags is set
  "items": ["lantern"],            // inventory contains all of these
  "vars":  {                       // numeric comparisons on state variables
    "gold":  { "gte": 10 },        // gold >= 10  AND
    "turns": { "lt": 5 }           // turns < 5
  }
}
```

Comparison operators for `vars`: `eq`, `ne`, `lt`, `lte`, `gt`, `gte`. A variable
that has never been set reads as `0`.

### Effects (`effect`)

```jsonc
{
  "flags": { "met_witch": true, "gate_open": false },   // set / clear flags
  "items": { "add": ["lantern"], "remove": ["coin"] },  // add / remove items
  "vars":  { "gold": { "inc": -5 }, "score": { "set": 10 } }  // inc (add) or set
}
```

- **Inventory holds distinct named items.** Adding an item you already have is a
  no-op; use a `var` if you need to count quantities (e.g. `gold`).
- `inc` adds to the current value (default `0`); `set` assigns it.

### Player state

The engine tracks, per game: **flags** (boolean switches), **inventory** (item
names), **vars** (named numbers, missing ⇒ `0`), the **current scene**, and
which one-time (`once`) choices have been consumed.

### Art

Each `art/<id>.txt` is rendered **verbatim**, so keep lines within ~70 columns
and use only ASCII (enforced, not advisory -- see above). A scene references it
by stem: `"art": "<id>"`.

### Endings & validation

- An **ending** is any scene with no currently-valid choices.
- On load the engine checks that the `start` scene exists, every `goto`
  resolves, and every referenced art file is present; it raises with all
  problems listed. Unreachable scenes are non-fatal warnings.
- `nanorpg --story PATH --validate` loads and checks a story without playing
  it, runs the **author lint** below, and exits non-zero if the story is
  broken. The lint reads the story alone -- no state-space walk -- so it stays
  instant however large the story is. A lint note is advice, not a failure.
- `nanorpg --story PATH --check` walks the whole **reachable state space**
  (following conditions and effects as the game would) and reports what the
  static validator cannot see:
  - **no reachable ending** — every path loops forever (a hard error, exit 1);
  - **soft-lock** — a scene reachable in a state where no choice is available,
    stranding the player;
  - **dead choice** — a choice whose `if` can never pass on arrival;
  - **ghost scene** — linked in the graph but never reachable in play.

  It also runs the same author lint `--validate` does:

  - **write-only flag / var / item** — state an effect writes that no condition
    ever reads back. A var or item shown on screen by a declared addon (a
    `status` bar) *is* read, and is not reported;
  - **read-never-set flag** — a flag named by a condition that no effect sets;
  - **unsatisfiable var gate** — an `if` comparing a var no effect writes,
    where the comparison already fails at its default `0`;
  - **unreferenced art** — an art file loaded but named by no scene.

  It also confirms which endings are actually reachable. The walk dedups on
  state and finishes quickly and exactly for ordinary stories; a story with an
  unbounded counter in a loop stops at the state budget (`--max-states`) and
  reports the result as partial rather than certifying it.

### A complete minimal story

`meta.json`:

```json
{ "title": "The Lantern", "start": "porch" }
```

`scenes/story.json`:

```json
{
  "porch": {
    "text": "A dark porch. A lantern hangs by the door, and stairs lead down into a cellar.",
    "choices": [
      {
        "label": "Take the lantern.",
        "goto": "porch",
        "effect": { "items": { "add": ["lantern"] } },
        "once": true
      },
      {
        "label": "Go down to the cellar.",
        "goto": "cellar",
        "if": { "items": ["lantern"] }
      },
      { "label": "Turn back and go home.", "goto": "home" }
    ]
  },
  "cellar": { "text": "The lantern lights a cozy, forgotten room. You rest here a while. The end." },
  "home": { "text": "You head home under the stars. The end." }
}
```

This exercises an item pickup (`once`), a gated choice, and two endings. Save it
and run `nanorpg --story path/to/it` -- or let `nanorpg --new path/to/it` write
exactly this story for you.

### Save files

Saves are JSON (`./nanorpg.nanosave` by default) capturing the current scene,
flags, inventory, vars, consumed choices, and a `version` integer (a mismatched
version is refused, not upgraded). A save is refused if it doesn't belong to the
story being played.

---

## Authoring with an agent (MCP server)

An optional [MCP](https://modelcontextprotocol.io) server exposes the authoring
checks above as tools, so a coding agent can write a story and verify it without
shelling out to the CLI:

```sh
pip install -e ".[mcp]"     # pulls in the MCP SDK; the engine stays stdlib-only
claude mcp add nanorpg -- nanorpg-mcp    # e.g. for Claude Code (stdio)
```

| Tool | What it answers |
| --- | --- |
| `validate_story` | Does it parse, and does every `goto` resolve? The cheap first check. |
| `lint_story` | The author lint — write-only state, gates that can never open, unreferenced art. |
| `check_story` | The full state-space walk: soft-locks, dead choices, ghost scenes, reachable endings. |
| `graph_story` | The scene graph as DOT or Mermaid **text**. |
| `export_story` | A whole story as one object. |
| `validate_bundle` | Check a story drafted *in memory*, before writing it. |
| `merge_preview` | What layering expansions would produce; which scenes each pack adds versus patches. |
| `scaffold_story` | Write a new, ready-to-play story directory. |

Everything that takes a path accepts a story directory or a `.nanostory`
bundle, and most accept a list of expansion overlays to layer on first — the
same composition the CLI performs. It also serves three **resources** an agent
can read before writing a scene:

| Resource | What it is |
| --- | --- |
| `nanorpg://schema` | The authoring reference above, sliced from this README. |
| `nanorpg://minimal-story` | The starter story `--new` writes, as JSON. |
| `nanorpg://addons` | The addon names *this build* accepts, each with a summary. |

None of these is a hand-written copy — each is a live view of the single copy of
its fact (this README's authoring section, the scaffold literal, the addon
registry), so none can drift from the docs. Two deliberate properties: only
`scaffold_story` writes to disk (`graph_story`/`export_story` *return* content),
and engine error messages are passed through verbatim as
`{"ok": false, "error": ...}` — they name the offending scene, choice and field,
which is the most useful thing the server has to say.

---

## Development

```sh
pip install -e ".[dev]"      # includes the MCP extra
ruff check                   # lint
ruff format --check          # formatting
mypy src                     # type checking (strict)
coverage run -m pytest && coverage report   # tests + 100% coverage gate
```

## Project layout

```
src/nanorpg/
├─ cli.py              # entry point: arg parsing, story resolution, launch
├─ engine/
│  ├─ models.py        # typed Scene/Choice/Condition/Effect/Story dataclasses
│  ├─ loader.py        # read + merge scene JSON, load art; StorySource/load_any
│  ├─ bundle.py        # single-file `.nanostory` export/import (opt-in source)
│  ├─ scaffold.py      # the story directory `--new` writes (opt-in plugin)
│  ├─ graph.py         # scene graph as Graphviz/Mermaid text (opt-in plugin)
│  ├─ replay.py        # record/replay a played path (opt-in plugin)
│  ├─ validator.py     # static graph validation
│  ├─ analysis/        # state-aware checker behind `--check`
│  ├─ state.py         # GameState + condition evaluation + effects
│  ├─ renderer.py      # draw art/text/choices, ANSI + NO_COLOR
│  ├─ input.py         # numbered-choice prompt + command registry
│  ├─ extensions/      # opt-in commands + lifecycle/render addons
│  ├─ save.py          # versioned JSON save/load
│  └─ game.py          # the play loop tying it together
└─ content/            # bundled stories: demo, olympiad, convention
src/nanorpg_mcp/       # optional MCP authoring server (imports the SDK, so it
                       #   lives outside the zero-dependency engine package)
expansions/            # optional --with packs for olympiad
```

## License

MIT — see [LICENSE](LICENSE). Use it for anything, commercial included; just
keep the copyright notice.
