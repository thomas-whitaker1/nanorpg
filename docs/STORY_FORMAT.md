# The story format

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

This page is the **reference**: every field, what it means, and what is
rejected. For the craft -- how to branch without exploding the graph, flags
versus vars, ending ladders, and what any of it costs `--check` -- see the
[author's guide](AUTHORING.md). To have an agent write with you, see
[the MCP server](MCP.md).

## Starting from a scaffold (`--new`)

`--new` writes a complete story you can play immediately -- the
[minimal story](#a-complete-minimal-story) further down, plus an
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

## `meta.json`

```jsonc
{
  "title": "My Story",   // shown as the screen header
  "start": "front_door", // id of the first scene; must exist
  "addons": ["undo", "locked"], // optional; opt-in engine features (see below)
  "initial": {                   // optional; what the player starts with
    "flags": ["has_map"],        //   flags already set
    "items": ["lantern"],        //   items already held
    "vars": { "gold": 5 }        //   starting values (anything else reads 0)
  },
  "terms": { ... },              // optional; words in text that depend on state
  "groups": { ... },             // optional; flags of which at most one is set
  "check": "whole",              // optional; how --check proves it (see below)
  "refrains": ["..."],           // optional; prose repeated on purpose (see below)
  "order": 1                     // optional; where the launcher lists it (see below)
}
```

Unknown top-level fields are rejected (to catch typos like `"addonz"`).

`initial` is applied to every fresh game -- a new game, `reset`, and the state
`--check` walks from. Each name may appear once. An expansion may declare
starting state for flags, items and vars of its own, but naming one the base
story already declares is an error: a pack adds to the start, it never changes
the base's.

`check` is `"whole"` (the default: `--check` walks every reachable state) or
`"regions"`, for a story too large to walk whole, which `--check` proves scene
by scene instead (see [Endings & validation](#endings--validation)). The base
story owns it: an expansion's is ignored.

`refrains` lists passages the story repeats on purpose -- a chorus, a letter
quoted again chapters later -- written as they appear in the scenes (case and
punctuation do not matter). The **repeated prose** lint leaves them out. An
expansion's refrains are added to the base's.

`order` places a story in the launcher's menu and in `--list`: a whole number
from 1 up, lowest first. Stories that declare none follow every story that
does, and ties go by directory name. Play and the checks never read it, and an
expansion's is ignored.

### Addons (`addons`)

Addons are **opt-in**: a story runs only the engine features it declares here.
Each entry is a bare name string or an object `{ "name": ..., }` carrying that
addon's options. An unknown name fails the load, naming the addons this build
provides.

| Name     | Options                                  | Effect                                                        |
| -------- | --------------------------------------- | ------------------------------------------------------------- |
| `undo`   | none                                     | Adds the `back` command; steps and `reset` become undoable.   |
| `locked` | none                                     | Shows a gated choice's `locked` text as a dimmed hint.        |
| `status` | `vars` and `flags` (each a list of names, or name -> label), `items` (bool) | Draws a one-line status bar of those vars (by label), the set flags among those listed (by label), and held items. |

```jsonc
"addons": [
  "undo",
  "locked",
  { "name": "status", "vars": { "vigor": "Vigor", "charis": "Charm" }, "items": true,
    "flags": { "has_map": "a map", "met_witch": "the witch's favour" } }
]
```

### Groups (`groups`)

A group names flags (and items) of which **at most one is ever set or held** --
a spouse, a title, a side taken. With `"exactly_one": true`, exactly one is set
at all times, from the start.

```jsonc
"groups": {
  "spouse": { "flags": ["wed_anna", "wed_bert", "wed_cara"] },
  "title":  { "flags": ["t_knight", "t_count"], "items": ["crown"], "exactly_one": true }
}
```

| Field         | Default | Meaning                                              |
| ------------- | ------- | ---------------------------------------------------- |
| `flags`       | `[]`    | Flags in the group.                                  |
| `items`       | `[]`    | Items in the group.                                  |
| `exactly_one` | `false` | `true`: one member is set or held at every moment.   |

A group needs at least two members, and a flag or item may belong to one group
only. Play never reads a group: it is a promise about your story that the
analysis **proves** and then relies on. The lint's **group broken** error names
the starting state, or the choice, that can break it -- typically a choice that
sets one member without an `"if": {"none": [...]}` on the others, or without
clearing them in the same effect. An expansion may add members to a base group
(listing at least one of the base's beside its new ones), but must agree on
`exactly_one`.

## Terms (`terms` in `meta.json`)

A term is a word in the prose that depends on the player's state -- how people
address them, say -- so a scene need not fork once per title. Declare it in
`meta.json`, then write `{name}` in any scene `text`, paragraph `text`, choice
`label` or `locked` hint:

```jsonc
"terms": {
  "title": {
    "cases": [                                         // checked in order
      { "if": { "all": ["crowned"] }, "text": "Your Majesty" },
      { "if": { "vars": { "renown": { "gte": 3 } } }, "text": "my lord" }
    ],
    "else": "stranger"                                 // when no case holds
  }
}
```

```jsonc
{ "text": "The guard bows. \"Welcome back, {title}.\"" }
```

| Field   | Required | Meaning                                                         |
| ------- | -------- | --------------------------------------------------------------- |
| `cases` | no       | `{ "if": condition, "text": ... }` entries; the first whose `if` passes gives the text. |
| `else`  | yes      | The text when no case passes.                                   |

A term name is one word (letters, digits, `_`). Its text is inserted exactly as
written -- nothing is capitalised for you -- so a term that opens a sentence
wants a capitalised twin (`Title` beside `title`). A term's own text is plain --
no braces, so no term inside a term. In prose, write a literal brace doubled:
`{{` and `}}`. A `{name}` that no term declares fails validation, naming the
scene and suggesting a close name, as does a lone brace. Terms are cosmetic:
`--check` does not walk them, and the lint reads their conditions the way it
reads [paragraphs](#paragraphs-paragraphs) (a case naming state nothing sets is
**prose reads unset**), and also warns of a declared term no text uses
(**unused term**). An expansion may declare terms of its own and use the base's,
but redeclaring one of the base's is an error.

## Scenes (`scenes/*.json`)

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
| `paragraphs` | no    | Extra text shown only while a condition holds (below). |
| `art`     | no       | Art id; loads `art/<id>.txt` (rendered verbatim).    |
| `choices` | no       | List of choices. None available ⇒ this is an ending. |
| `region`  | no       | Makes the scene the entry of a [region](#regions-region), for a `"check": "regions"` story. |

## Paragraphs (`paragraphs`)

A scene can react to what came before without being forked into near-copies:
each entry in `paragraphs` is shown after the scene's `text` only while its
`if` holds. The `if` is an ordinary [condition](#conditions-if).

```jsonc
"smithy": {
  "text": "Hald the smith looks up from the anvil.",
  "paragraphs": [
    { "if": { "all": ["saved_hald_son"] }, "text": "\"You brought my boy home. Ask, and it's yours.\"" },
    { "if": { "none": ["saved_hald_son"] }, "text": "He goes back to his work without a word." }
  ],
  "choices": [ ... ]
}
```

| Field  | Required | Meaning                                                    |
| ------ | -------- | ---------------------------------------------------------- |
| `if`   | yes      | Condition; the paragraph shows only while it passes.       |
| `text` | yes      | The paragraph, printed as its own paragraph after the text. |

Every paragraph whose condition holds is shown, in the order written, each
separated from the text before it by a blank line. Paragraphs are cosmetic:
they change what the player reads, never which choices exist, so `--check`
does not walk them. The lint reads them, though: a flag a paragraph reads is
not "write-only", and a paragraph naming a flag, item or var nothing ever
sets is reported (**prose reads unset**) -- usually a typo.

## Choices

```jsonc
{
  "label": "Take the honey cake from the sill",  // shown next to the number
  "goto": "front_door",        // destination scene id (self-goto: act, then stay)
  "effect": { ... },           // optional: state change applied when taken
  "if": { ... },               // optional: condition gating visibility
  "when": { ... },             // optional: a condition that always hides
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
| `when`   | no       | A second condition, same shape; while it fails the choice is hidden, never shown `locked`. |
| `once`   | no       | If `true`, the choice is removed after being taken once.      |
| `locked` | no       | Hint text shown (dimmed, unselectable) while `if` fails, instead of hiding the choice. |

A choice whose `if` fails is hidden. Give it `locked` text and -- when the story
enables the [`locked` addon](#addons-addons) -- it is instead shown as a dimmed,
unnumbered hint that a path exists but is currently barred. A consumed `once`
choice is always hidden, never shown locked.

`when` takes the same condition as `if`, and the choice is offered only when
both pass. The difference is what a failure looks like: a failing `when` always
hides the choice, `locked` text or not. Put *whether the choice exists at all*
in `when` (a time window: "only in year 4") and *what the player must earn* in
`if` ("needs renown 3"); with `locked`, the player then sees the requirement
only while the choice is in season. (`locked` on a choice with no `if` can never
show, and the lint says so.)

## Conditions (`if`)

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
  },
  "count": {                       // how many of these are set / held
    "flags": ["clue_a", "clue_b", "clue_c"],
    "items": ["gem"],              // optional; held items count too
    "gte": 2                       // at least 2 of the 4
  }
}
```

Comparison operators for `vars`: `eq`, `ne`, `lt`, `lte`, `gt`, `gte`. A variable
that has never been set reads as `0`. A var check may hold several operators,
all of which must pass -- `{ "gte": 1, "lte": 3 }` is a range.

`count` counts how many of the named flags are set plus how many of the named
items are held, and compares that total with the same operators (one or more;
several make a range). It needs at least one name and one operator. Use it for
"any two of these clues" instead of keeping a separate counter var.

## Effects (`effect`)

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
- Every number in a story -- thresholds, `inc` and `set` operands, counts,
  starting values -- must lie strictly between -4503599627370496 and
  4503599627370496 (2**52). Past that, whole numbers stop adding up exactly
  as floats, and play and `--check` could disagree; no story needs them.

## Player state

The engine tracks, per game: **flags** (boolean switches), **inventory** (item
names), **vars** (named numbers, missing ⇒ `0`), the **current scene**, and
which one-time (`once`) choices have been consumed. Everything starts empty
unless `meta.json`'s [`initial`](#metajson) block says otherwise.

## Art

Each `art/<id>.txt` is rendered **verbatim**, so keep lines within ~70 columns
and use only ASCII (enforced, not advisory -- see above). A scene references it
by stem: `"art": "<id>"`.

## Endings & validation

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
  - **dead choice** — a choice whose `if` (or `when`) can never pass on
    arrival;
  - **count out of reach** — a `count` whose names can all be set, but never
    enough of them together by the time the player reaches the choice (they run
    out of patience first, say); reported instead of a dead choice;
  - **ghost scene** — linked in the graph but never reachable in play.

  It also runs the same author lint `--validate` does:

  - **write-only flag / var** — state an effect writes that no condition
    ever reads back. A var or flag shown on screen by a declared addon
    (a `status` bar), or read by a paragraph's or term's condition, *is* read,
    and is not reported. Items are never reported: the `inventory` command
    shows every item held;
  - **read-never-set flag** — a flag named by a condition that no effect sets;
  - **unsatisfiable var gate** — an `if` or `when` comparing a var no effect
    writes, where the comparison already fails at its default `0`;
  - **unsatisfiable count** — a `count` needing more of its flags/items than
    any effect (or the starting state) ever sets or grants;
  - **unshowable locked** — `locked` text on a choice with no `if`, which can
    never be shown;
  - **prose reads unset** — a paragraph's or term case's condition naming a
    flag, item or var that nothing ever sets (the walk does not look at
    either, so this is how a typo there is caught);
  - **unused term** — a term declared in `meta.json` that no text uses;
  - **unreferenced art** — an art file loaded but named by no scene;
  - **group broken** — a [group](#groups-groups) the starting state or some
    choice can break (an error: every proof that uses the group is void);
  - **not total** (`"check": "regions"` stories only) — a scene that offers
    no choice in some state its conditions can see, named in the message
    (`offers no choice when 'met' is unset and gold is below 2 (e.g. 1)`).
    Every combination of the flags, items and vars the scene's conditions
    read is tried, within what the story's effects and groups allow; a
    one-time choice never counts, since it may already be gone. Make the
    choices cover the case (end a ladder of `eq` gates with `gte`), add an
    ungated way out, or declare a group that makes the state impossible.
    A scene reading too many combinations to try is **not total
    (undecided)**;
  - **repeated prose** — a passage of 10 or more words (case and punctuation
    aside) written into two scenes one playthrough can read both of: one
    leads to the other. Text that endings, or the alternatives offered by one
    scene, share is not reported, nor a scene repeating its own paragraphs.
    Reword the copy, or list a deliberate refrain in `meta.json`'s
    `refrains`.

  It also confirms which endings are actually reachable. The walk dedups on
  state and finishes quickly and exactly for ordinary stories; a story with an
  unbounded counter in a loop stops at the state budget (`--max-states`) and
  reports the result as partial rather than certifying it. That warning quotes
  how many new states the last few depths of the walk found: shrinking means a
  larger budget will likely finish, still growing means it may never. On a
  terminal, a walk that runs more than a couple of seconds prints a progress
  line to stderr as it goes.
- In a `"check": "regions"` story, `--check` does not walk the story whole.
  It proves no state play can reach strands the player, piece by piece: the
  lint proves each scene [total](#endings--validation) on its own, and each
  [region](#regions-region) is walked from every state it can be entered in.
  A soft-lock it reports may come from an arrival state play never produces
  (an over-report); it never misses one. Its report opens with the tally:

  ```
  mode: regions  |  scenes total on their own: 861  |  regions: 83  |  states explored: 7250
  left to region checks: 85 scenes  |  not total: 0
  regions: 83 proven
    widest: e2_iberia (24 arrival states, 31 scenes, 412 states)
  reachability: 946/946 scenes and 2611/2611 choices confirmed, 0 dead, 0 unconfirmed
  endings confirmed: 44
  ```

  Reachability is proved the other way round: a scene, choice or ending is
  **confirmed** only by a route from the start that the real engine replays
  to it, and **dead** only when a search that forgets all but a few flags
  and vars (so it can only find *more* than play does) never reaches it. The
  checker looks for routes itself, refining what it tracks each time play
  refuses one; anything it can neither confirm nor prove dead is reported as
  **unconfirmed scene / choice / ending**, by name -- never as dead, never
  dropped. **No ending confirmed** is an error. Hand it the routes it cannot
  find with `--witness`, or have it search for them with `--witness-out`
  (below).
- `--witness PATH` (repeatable) replays known routes first: a witness file,
  a `--record` recording, or a directory of them. A witness file lists routes
  as the choice indices to take from the start -- what the MCP `play_path`
  tool takes -- under any label:

  ```json
  { "nanorpg_witnesses": 1,
    "routes": { "end_cloister": [0, 2, 1, 1, 0], "end_fever": [0, 1, 3] } }
  ```

  Every scene a route passes and every choice offered on the way is confirmed.
  A route the engine refuses is a **witness broken** warning naming the step;
  a label naming a scene is a claim, and a route that replays but ends
  somewhere else is **witness astray**.
  Without `--witness`, `--check` uses the story's own `witnesses.json` (or
  `witnesses/` directory) beside `meta.json`, if it has one. Oath and
  Ivory ships its own, so its check is quick.
- `--witness-out PATH` (with `--check`) first *finds* routes: it plays the
  story in the real engine, searching for a route to every scene and choice
  no witness confirms yet, adds the ones it finds to the witness file at
  `PATH` (keeping every route already there; first it repairs those that
  broke or went astray when a scene they pass was rewritten, re-routing them
  through the regions they cross), and then checks with them.
  Simulated players with random tastes play the story through first; then,
  for each target still unreached, a search restarts from the states any
  route has passed -- those it has tried least, telling states apart by
  what decides the target -- and plays on from them, filing what it passes.
  A target that still escapes it (a late gate that only a player who
  specialized early can open) gets a beam search: every move from the best
  few states per scene, ranked by how much of the target's gate, and of
  what opens it, they already hold. The search is seeded, so the
  same story always gets the same routes; what it cannot reach, the check
  below it reports as usual. `nanorpg --story STORY --check --witness-out
  STORY/witnesses.json` keeps a story's own file complete.
- `--check-mode whole` or `--check-mode regions` overrides `meta.json`'s
  `check` for one run -- `whole` on a regions story is the referee, when it
  fits. `--region ID` (repeatable) checks only those regions and shows each
  one's arrival states, size, reads and exits: the inner loop while writing
  one.

## Regions (`region`)

A story too large to walk whole (`"check": "regions"` in `meta.json`) is
proved piece by piece. Most scenes need nothing: the lint proves each one
**total** on its own. A scene whose choices only cover the cases play can
actually bring -- a venue entered only while it is open, a fork on a meter
the venture itself raised -- sits inside a **region**, declared on the scene
where it begins:

```jsonc
"e1_yard": {
  "text": "Rothar's yard behind the stables.",
  "region": {
    "exits": ["e1_autumn"],                                  // where it ends
    "reads": { "flags": ["e1_rot_shut"], "vars": ["b_rot"] }, // what matters on arrival
    "assume": { "none": ["e1_rot_shut"] }                    // true on every arrival
  },
  "choices": [ ... ]
}
```

| Field    | Default | Meaning                                                    |
| -------- | ------- | ---------------------------------------------------------- |
| `exits`  | `[]`    | Scene ids where the region ends; they are not part of it. None: it runs to its endings. |
| `reads`  | `{}`    | `{"flags": [...], "items": [...], "vars": [...]}`: every flag, item and var whose value on arrival can change what happens inside. |
| `assume` | none    | A [condition](#conditions-if) true on every arrival. It narrows the states the region is checked from, and every way in must guarantee it. |
| `row`    | its id  | The contract row it belongs to (below): regions that together make one planned piece share one. |

The region's id is its entry's id, and its scenes are computed, never listed:
the entry plus every scene reachable from it without passing an exit. An
ending is never one of them: it cannot strand anyone, so a region that leads
to an ending simply ends there, and any number of regions (or scenes outside
them) may lead to the same ending. Regions may nest or overlap. Each `exits` id must name a scene (a missing one fails
validation). Play ignores all of it.

What `--validate` (and the MCP quick check) proves about each region, with no
walk:

- **region side entry** (error) -- a choice outside the region leads to one
  of its scenes other than the entry, or the story starts inside it. A region
  is checked from its entry, so a way in past it would go unchecked.
- **region undeclared read** (error) -- something inside reads a flag, item or
  var on arrival (before anything inside overwrites it) that `reads` does not
  list. The message gives the exact `reads` to paste. Until it is fixed the
  region is not walked: a dependency is never silently ignored. A key a region
  only uses internally needs no declaration if it is set on the way in
  (`"flags": {"seen_scout": false}` on the entry's choices).
- **region unused read** (warning) -- `reads` lists something nothing inside
  reads before overwriting it.
- **region assume unmet** (error) -- some way in (a choice leading to the
  entry, with its effect applied) can arrive in a state `assume` rules out, or
  the story starts in the region in such a state. Every way in is decided
  exactly, over every state the story's groups and var bounds allow.
- **region var unbounded** (error) -- the region changes (`inc`s) a var it
  reads on arrival, so it must be checked from each value the var can arrive
  with: the var must be a whole number, and bounded (from below if it rises
  inside, above if it falls, both if both) -- by what the story can do, or by
  `assume`.
- **region too wide** (error) -- more than 65,536 arrival states.
- **region exit unreached** (warning) -- no scene inside leads to that exit.

A var only ever `set` (a "return register": callers set a constant, the
region routes back on `eq`) arrives as exactly the values set, nothing else; a
flag nothing sets is always unset, and needs no declaration.

What `--check` then proves about each region: it walks the region alone (its
exits are where the walk stops) from **every arrival state** its reads allow
-- each flag and item read on arrival set and unset (members of a group
together: none, or one), each one-time choice inside taken and not, and each
var at every value that behaves differently inside. A scene inside that
offers nothing in some walked state is a **region soft-lock**, reported with
the arrival state and the choices that lead there:

```
region 'e1_yard': arriving when 'shut' is unset and b_rot is 2, choices [0]
lead to 'e1_yard_b2', where nothing is offered. ...
```

If play cannot actually arrive like that, say why: tighten `assume` (every
way in must then guarantee it) or declare a group. A scene or choice no
arrival reaches is dead in play, reported as a **ghost scene** or **dead
choice** naming the region. A walk over `--max-states` is **region truncated**,
and the region is unproven.

**Contracts (`--against SKELETON`).** A region's *summary* is what it can
do: for each arrival state, every way it can leave (its exit, or an ending
it reaches) with the net effect on what the rest of the story reads -- a flag
set or cleared, an item gained or lost, a var added to or set. One outcome is
exactly one choice of a *stub* scene (`"if"`: the arrival, `"effect"`: the net
effect, `"goto"`: the exit), so a skeleton story of stubs is a contract, and
`nanorpg --story STORY --check --against SKELETON` holds every region to the
stub with the same id: declarations equal, then summaries **equal** -- an
outcome the stub does not allow is **contract extra outcome**, one it promises
that the story never gives is **contract missing outcome**, a stub the story
has no region for is **contract region missing**. Regions that together make
one planned piece (a venue's beats) share a `"row"` named after the first of
them; the row ends at every exit that is not one of its own regions, and is
compared as one with the stub of that name -- played from its first region
and from every other region of it that a scene outside the row leads into
(each beat a hub offers), whose declarations must match their stubs' too. A loop that keeps
changing a key the story reads elsewhere cannot be summarised, and says so.

An expansion may declare a region on a scene of its own or on a base scene,
and may widen a base region -- its `exits` and `reads` are added to the
base's -- but may not give a base region an `assume`: where a region starts
is the base story's contract with every scene that leads in. Nor may it move
a base region to another `row`.

## A complete minimal story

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

## Save files

Saves are JSON (`./nanorpg.nanosave` by default) capturing the current scene,
flags, inventory, vars, consumed choices, and a `version` integer (a mismatched
version is refused, not upgraded). A save is refused if it doesn't belong to the
story being played.

## Command-line options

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
| `--max-states N`      | State budget for `--check` (default: 2000000; `500k`, `5M` also work). |
| `--export PATH`       | Export the story to a single-file `.nanostory` bundle, then exit. |
| `--graph PATH`        | Write the story's scene graph to `PATH` for a visualizer, then exit. |
| `--graph-format FMT`  | `dot` (Graphviz, the default) or `mermaid`.                  |
| `--graph-labels MODE` | Node labels: `id` (default) or `text` (id plus the start of the scene text). |
| `--record PATH`       | Play normally, writing the path taken to `PATH`.             |
| `--replay PATH`       | Drive play from a recording; report whether it still reaches its ending. |
| `--version`           | Print the version and exit.                                  |

## Sharing a story

To hand a story around as a single file, export it to a `.nanostory` bundle --
one self-contained JSON file, validated before it is written. It works anywhere
`--story` does:

```sh
nanorpg --story mytale --export mytale.nanostory
nanorpg --story mytale.nanostory
```

## Seeing the shape (`--graph`)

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

## Recording a path (`--record` / `--replay`)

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

## Expansions (`--with`)

An expansion is itself an ordinary story (a directory or `.nanostory` bundle),
layered onto a base at launch; `--with` is repeatable and applies in order:

```sh
nanorpg --story mytale --with cellar-pack --with winter-event
```

The base story stays untouched on disk. Merging is **append-only**:

- a scene id new to the base is **added**;
- a scene id the base already has is **patched** -- the expansion's choices are
  *appended* (base choices keep their numbers, so existing saves stay valid),
  so are its `paragraphs` (after the base's, which stay even if the pack
  replaces the text), and its `text`/`art` replace the base's only if set. A
  pack may declare `terms` of its own and use the base's, never redeclare
  them. A patch like
  `{"text": "", "choices": [...]}` grafts a new branch onto a base scene
  without disturbing its prose.

So a "hidden cellar" pack can add a `Cellar` choice to the base `tavern` scene
*and* supply the `cellar` scene it leads to, without editing the base. Art ids
must stay unique across layers; the base owns `title` and `start`; declared
`addons` are unioned. The merged story is validated as a whole, so a dangling
link between base and pack is caught before play. `--export` exports the merged
result.

Three worked examples ship in the repo, all layering onto `olympiad`:
[`olympiad-sideshows`](../expansions/olympiad-sideshows) (four optional historical
vignettes), [`olympiad-rivals`](../expansions/olympiad-rivals) (a recurring rival
threaded across three acts), and
[`olympiad-heavy-purse`](../expansions/olympiad-heavy-purse) (a Corinthian fixer
whose silver earns a new ending):

```sh
nanorpg --story olympiad --with expansions/olympiad-rivals
./play-olympiad.sh        # bash: olympiad with every expansion layered on
```

(On Windows, run the `nanorpg --story olympiad --with ...` form directly; the
`play-*.sh` launchers are bash scripts.)
