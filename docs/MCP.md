# Writing with an agent: the MCP server

An optional [MCP](https://modelcontextprotocol.io) server lets a coding agent
write a story and verify it without touching the CLI. It is designed for small
models: every tool says when to use it, every argument is described in the
schema, and every answer has the same shape -- `ok`, `problems` (each with a
stable `code`, the scene and choice it concerns, the engine's own message and a
`fix`), and `next_steps` naming the tool to call next.

```sh
# pulls in the MCP SDK; the engine stays stdlib-only
pip install "nanorpg[mcp] @ https://github.com/thomas-whitaker1/nanorpg/releases/download/v1.1.0/nanorpg-1.1.0-py3-none-any.whl"
claude mcp add nanorpg -- nanorpg-mcp    # e.g. for Claude Code (stdio)
```

The loop is `new_story` -> `write_scene` (one scene at a time; linking to a
scene not written yet is fine and comes back as a next step) -> `check_story`
-> `play_path`.

| Tool | What it does |
| --- | --- |
| `new_story` | Create a story: the working `starter`, a `blank` one, or an `expansion` pack for an existing story (in an empty folder, or one holding only an `art/` folder drawn first). |
| `story_overview` | Map a story: every scene and where it leads, every flag/item/var with where it is set and read. On a large story, a summary until narrowed to a `prefix` and/or `files` (one author's part: its scenes and its local keys) or paged. |
| `read_scene` | One scene exactly as authored -- the shape `write_scene` takes back -- and what links to it. |
| `write_scene` | Create or replace a scene from typed fields. Parses first: nothing invalid reaches disk. A region the scene declares is kept unless removed; `labels` keeps its choices and changes only their labels. |
| `write_scenes` | Write several scenes in one call: every one is parsed first, then all are saved together (or none). |
| `delete_scene` | Remove a scene (or a list of them); whatever still links to it is reported. |
| `write_art` | Create or replace an ASCII-art picture. |
| `set_story_info` | Change the title, the start scene, the enabled addons, the starting state, terms, groups, check mode, refrains or launcher order. |
| `check_story` | `quick`: links, parse problems and the author lint. `full`: the state-space walk (soft-locks, dead choices, endings), plus the shortest route to every ending -- or, for a `regions` story, the region proofs and replayed routes, with `witnesses` and a skeleton to check `against`. `region=ID` checks one region alone; `prefix`/`files` narrow it to a part. |
| `play_path` | Play a list of choices (or `to` a scene, found for you) and see the player's exact screen, what is on offer, which paragraphs show, and why anything is not. `from_scene` with a `state`, or `from_region` with one of its arrival states, starts elsewhere, with unwritten scenes as endings. |
| `save_witness` | Store a route that replays as a witness, the proof a `regions` check replays. |
| `repair_witnesses` | Re-route the witnesses that stopped replaying after a scene they pass was rewritten. |
| `generate_witnesses` | Search the game for routes to every scene and choice no witness confirms yet, and save them (as `--witness-out`); `fresh` replaces the file's routes with what a search from nothing finds. |
| `get_reference` | One section of the [story format](STORY_FORMAT.md) or of the [author's guide](AUTHORING.md), by topic. |
| `graph_story` | The scene graph as Mermaid or DOT text -- or only a part (`prefix`/`files`), each scene a link leaves it for drawn dotted. |
| `export_story` | A whole story, expansions folded in, as one `.nanostory` object -- or a part's scenes and art, with its links out listed. |
| `preview_expansion` | What layering packs onto a base adds and patches, choice by choice. |

Reading tools accept a story directory or a `.nanostory` bundle, and most take
`overlays` to layer expansions on first -- the same composition the CLI
performs. They also read a story that does not parse, showing broken scenes as
written beside their problems. The write tools change story directories only,
write atomically, and take `base` when the directory is an expansion pack, so
each write is checked against the merged story.

The same material is also served as **resources**, for clients that read them:

| Resource | What it is |
| --- | --- |
| `nanorpg://schema` | The [story format](STORY_FORMAT.md), whole. |
| `nanorpg://minimal-story` | The starter story `--new` writes, as JSON. |
| `nanorpg://addons` | The addon names *this build* accepts, each with a summary. |
| `nanorpg://guide` | The [author's guide](AUTHORING.md), whole. |

None of these is a hand-written copy -- each is a live view of the single copy
of its fact (the two documents, which the build copies into the wheel, the
scaffold literal and the addon registry), so none can drift from the docs.
