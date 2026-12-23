# Changelog

## 1.1.0 (2026-12-23)

A new headline story, a format that can carry one that size, checks that can
prove it, and a rebuilt MCP authoring server.

Saves and recordings made with 1.0.0 still work, and so do its stories and
bundles, with two exceptions, each refused with a message that says what to
change: a literal brace in text is now written `{{` or `}}` (see `terms`), and
a number must lie within +/-2**52. The other way does not work: a 1.0.0 engine
refuses a story that uses the new fields.

### Oath and Ivory

A fictional echo of Charlemagne's realm, from a vassal's oath to the old
emperor's deathbed: forty-two years, five eras, 933 scenes, 79 pieces of art,
six stats, sixteen titles and 44 endings, rated PG-13. It is first in the
launcher (`nanorpg --story ivory`), and `--check` proves it sound in seconds.

### Playing

- `inventory` (or `inv`) lists the items you hold.
- Long choices, locked hints and menu titles wrap at the text width instead
  of running past the edge of an 80-column terminal. So does a long status
  line, never splitting a label from its value.

### Writing stories

- `initial` in `meta.json`: the flags, items and var values the player starts
  with.
- `paragraphs` on a scene: extra text shown only while a condition holds, so
  a character can remember without the scene being copied.
- `terms` in `meta.json`: a word that follows the state, such as how people
  address the player, written `{title}` in any text.
- `when` on a choice: a second condition that always hides the choice when it
  fails, where a failing `if` may be teased as a locked hint.
- `count` in a condition: "at least two of these three clues".
- `groups` in `meta.json`: flags or items of which at most one (or exactly
  one) is ever set. The lint proves it, and the checks use it.
- `order` in `meta.json`: where a bundled story is listed in the launcher.
- The `status` addon can show flags, and label its vars.

### Checking stories

- `--check` is about 8 times faster per state, uses about a twelfth of the
  memory, and forgets state nothing can read again: an 800-scene story went
  from over ten million states to about ten thousand. `--max-states` takes
  `500k` or `5M`.
- `"check": "regions"` proves a story too large to walk whole, piece by
  piece: no scene can strand the player, and every scene, choice and ending is
  confirmed by a route the real engine replays. The parts are declared with
  `region` on a scene.
- A story can ship those routes as `witnesses.json`. `--witness-out` finds and
  repairs them, `--region` checks one region, and `--against` holds every
  region to a frozen contract.
- New author lint: prose repeated within one playthrough (`refrains` lists the
  deliberate repeats), counts that can never be reached, groups that can
  break, text that reads state nothing sets, unused terms, and locked hints
  that can never show. The write-only item lint is gone, since `inventory`
  now shows every item.
- Fixed: a var compared with a threshold of 2**53 or more was reported as a
  soft-lock that play gets out of.

### Robustness

- NaN, Infinity and numbers outside +/-2**52 are refused in content, saves and
  recordings, with a message naming the field. Some of them used to crash
  play.
- Every content problem in a story is reported in one pass, each located by
  scene and choice, saying what was found and suggesting the field meant
  (`'txt' (did you mean 'text'?)`).
- Unreadable files, missing drives and malformed envelopes are reported, never
  tracebacks.

### MCP authoring server

Rebuilt for small models. **This breaks anything that called its 1.0.0 tools
by name.**

- Every answer has one shape: `ok`, `problems` (each with a stable `code`,
  where it is, and a `fix`) and `next_steps`.
- `validate_story`, `lint_story` and `check_story` are one
  `check_story(depth="quick"|"full")`. `scaffold_story` is `new_story`,
  `merge_preview` is `preview_expansion`, and `validate_bundle` is gone.
- New tools write scenes, art and story settings, checking them before
  anything reaches disk: `write_scene`, `write_scenes`, `delete_scene`,
  `write_art` and `set_story_info`.
- `play_path` shows exactly what a player sees along a route, or at any scene
  you name, and why a choice is not on offer.
- `story_overview`, `read_scene`, `graph_story` and `export_story` can show
  one author's part of a large story; `save_witness`, `repair_witnesses` and
  `generate_witnesses` keep its proof routes.
- `get_reference` serves the format reference and the author's guide, which
  now ship with the package.

### Documentation

- The README is for players now. The reference for writing stories moved to
  `docs/STORY_FORMAT.md`, and the MCP server's to `docs/MCP.md`.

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
