# Writing for nanorpg

A craft guide. [README.md](../README.md#authoring-a-story) is the authoritative
reference for the JSON -- every field, every operator, what is rejected. This
document assumes you have read it and answers the next question: given that all
of it is legal, what is any of it *good for*?

Everything here is advice, not rules, except
[What your story costs `--check`](#what-your-story-costs---check), which is
arithmetic: it describes how the analyzer folds your state space, and ignoring
it is how a story becomes too large to check.

The engine's principles reach into your content in exactly two places you will
feel: **every string you write is printable ASCII** (write `--`, not an
em-dash; `"`, not curly quotes), and **the engine knows nothing about your
story** -- no scripting hook, no randomness, no timer. Everything a player
experiences comes from scenes, choices, conditions and effects.

---

## The loop you will actually work in

Start from a scaffold (`nanorpg --new mystory`), then settle into this rhythm,
fastest check first:

| Command | Answers | Cost |
| --- | --- | --- |
| `--validate` | Is it loadable and linked up? Any author-lint notes? | Instant, any size |
| play it | Does it *read*? | A minute |
| `--check` | Is it sound in every reachable state? | Seconds to minutes |
| `--graph` | What shape have I actually built? | Instant |

`--validate` is the one to run constantly -- most of your mistakes are typos,
and it catches typos. `--check` is the one to run before you call a draft
finished: it plays every reachable state and reports what static reading cannot
see, above all which endings are actually reachable.

Two habits worth forming early:

- **Record paths, do not pipe numbers.** `printf '1\n2\n1\n' | nanorpg ...`
  works until you insert a gate, at which point the same numbers silently walk
  somewhere else. A recording names the scene and the authored choice index, so
  `--replay` stops and tells you where the path stopped matching:

  ```sh
  nanorpg --story mystory --record paths/good-ending.nanopath
  nanorpg --story mystory --replay paths/good-ending.nanopath   # exits 1 on divergence
  ```

  One recording per ending is a cheap regression suite for a branching story.

- **Look at the graph when the story stops fitting in your head.** A tangle you
  cannot describe in a sentence is usually a tangle a player cannot navigate.

---

## Scenes are beats, not rooms

A scene is one moment with one decision in it. Plan on roughly 70 columns; a
scene that scrolls has usually swallowed two beats that wanted to be separate.

The reliable shape is: **establish, complicate, offer.** A sentence or two of
where you are, a sentence of what makes it interesting right now, then choices
that are genuinely different answers to the same question.

Choice labels are imperatives spoken in the player's voice -- "Put him on his
back in the dust where he belongs", not "Fight". The label is where character
lives, because it is the only text the player *chooses*; two labels should
differ in attitude, not merely in outcome.

Give a scene art when it is a place or a turn the player should remember. Art
every scene is wallpaper.

---

## Four branching shapes

Nearly every structure in the bundled stories is one of these four, and knowing
which one you are writing tells you what it will cost.

### The corridor

Choices that all converge on the same next scene, differing only in the state
they leave behind.

```json
{
  "label": "Take the hard mountain track, and let it hurt.",
  "goto": "a1_xenia",
  "effect": { "vars": { "vigor": { "inc": 1 } } }
},
{
  "label": "Take the easy coast road and save your strength.",
  "goto": "a1_xenia"
}
```

That is `olympiad`'s whole first act: seven scenes in a line, each a real moral
choice, none of them forking the graph. Use it for the bulk of your story --
branch the *state*, not the graph, and cash the state in later. A corridor
scales to any length; a tree of true forks does not.

### The mirror-pair fork

The engine has no if/else routing. You express it as **two choices with the
same label and complementary conditions**:

```json
"a5_home": {
  "text": "And then, the long road home ...",
  "choices": [
    {
      "label": "Come down at last toward Stymphalos.",
      "goto": "end_truce_breaker",
      "if": { "all": ["broke_truce"] }
    },
    {
      "label": "Come down at last toward Stymphalos.",
      "goto": "a5_gate",
      "if": { "none": ["broke_truce"] }
    }
  ]
}
```

Exactly one is ever available, so the player sees a single option and never
knows a decision was made for them. This is the idiom for paying off a flag.

Two things to get right. **The conditions must be exhaustive** -- `all` paired
with `none`, or `gte 5` paired with `lt 5`; leave a gap and the player arrives
in a state where neither is available, which is a soft-lock. And **do not use
it for three-way splits with overlapping ranges** -- past two arms, route
through an intermediate scene per branch.

### The hub

One scene the player returns to, with `once` choices that spend themselves and
a gated exit:

```json
"workshop": {
  "text": "A cold workshop, shutters drawn. A brass key lies among the shavings, an oil lamp hangs by the door, and a tall cabinet stands against the far wall.",
  "choices": [
    {
      "label": "Pocket the brass key.",
      "goto": "workshop",
      "effect": { "items": { "add": ["brass key"] } },
      "once": true
    },
    {
      "label": "Lift the oil lamp down from its hook.",
      "goto": "workshop",
      "effect": { "items": { "add": ["oil lamp"] } },
      "once": true
    },
    {
      "label": "Unlock the cabinet and look inside.",
      "goto": "cabinet",
      "if": { "items": ["brass key", "oil lamp"] },
      "locked": "The cabinet is locked, and dark besides."
    },
    { "label": "Leave the workshop as you found it.", "goto": "street" }
  ]
}
```

The `goto` back to the scene's own id is the whole trick: the effect applies,
then the scene redraws with one fewer choice. It gives the player agency over
*order* rather than *route*, which is cheap in scenes and generous in feel.
**Always leave a hub by a route that needs nothing** -- without the
unconditional exit above, a player who skipped the key is stranded.

### The true fork

Two genuinely different sequences of scenes that do not converge. Expensive --
every subsequent beat is written twice -- so spend it where the split is the
point. `olympiad` uses exactly one, at the crowning, and merges immediately
after.

---

## Choosing your state

| Use | For | Test |
| --- | --- | --- |
| **flag** | A fact about the past: something happened, or did not. | Would you write it in a diary? |
| **item** | A thing carried, that the player should be able to picture. | Could they drop it? |
| **var** | A quantity you compare: a score, a purse, a count. | Does more of it mean something? |

Guidance that has held up across the bundled stories:

- **Name a flag for what is true, not for what it unlocks.** `broke_truce`
  describes the world; `can_get_good_ending` describes your implementation, and
  will be wrong the moment you add a second way in.
- **Inventory holds distinct names, so it cannot count.** Three coins is a
  `var`, not three `"coin"` entries.
- **Do not track what you can derive.** A flag set at one choice, read at one
  gate, and never mentioned again is usually just that gate.
- **Prefer a few vars that mean something.** `olympiad` runs four, each a
  different axis of the same character. Ten vars is a spreadsheet.
- **A var the player is meant to weigh should be visible.** The `status` addon
  draws a bar of named vars and the inventory:

  ```json
  "addons": ["undo", "locked", { "name": "status", "vars": ["vigor", "charis"], "items": true }]
  ```

  This is also how the author lint learns those vars are *read* -- by the HUD
  rather than by a condition. A var you neither gate on nor display is
  genuinely doing nothing, and the lint is right to say so.

**Soft marks:** not every flag needs to open a door. A soft mark colours scenes
without ever, by itself, deciding an outcome -- the `heavy-purse` expansion's
`fixer_debt` changes what an altar scene says, but only `took_bribe` reaches
the dark ending. Soft marks make a story feel responsive without multiplying
its endings. And one flag paid off *late* is stronger than five paid off
immediately: a consequence the player has forgotten is one they will remember
afterward.

---

## Gating: hidden, or teased

A choice whose `if` fails is **hidden**. Give it `locked` text and, when the
story enables the `locked` addon, it is shown instead as a dimmed, unnumbered
line:

```json
{
  "label": "Pay the ferryman his obol and cross dry.",
  "goto": "a1_temptation",
  "if": { "vars": { "silver": { "gte": 1 } } },
  "effect": { "vars": { "silver": { "inc": -1 } } },
  "locked": "Pay the ferryman -- but you have no coin to spare."
}
```

- **Tease it** when the player could plausibly have satisfied it and the
  frustration is the point. `locked` text should say what is missing without
  naming the mechanism: "your purse is empty", not "requires silver >= 1".
- **Hide it** when knowing would spoil something, when the requirement is far
  behind them, or when a locked line would become furniture.

`locked` text is authored on the choice but only *displayed* if the story
declares the addon -- writing it is free either way. A consumed `once` choice
is always hidden, never shown locked: it is done, not barred.

---

## Designing endings

An ending is any scene with **no currently available choices** -- usually one
with no `choices` key at all. A scene that *has* choices, all gated out, is not
an ending; it is a soft-lock, and `--check` reports it as one.

The structure that works is a **ladder**: coarse flags choose the branch, then
a var chooses the shade.

```json
"a5_win_branch": {
  "text": "You wear the olive crown of Olympia ...",
  "choices": [
    {
      "label": "Let them carry you home.",
      "goto": "end_pious",
      "if": { "vars": { "charis": { "gte": 5 } } }
    },
    {
      "label": "Let them carry you home.",
      "goto": "end_triumphant",
      "if": { "vars": { "charis": { "lt": 5 } } }
    }
  ]
}
```

`olympiad`'s ladder reads: did you break the truce, then did you win, then --
within winning -- were you pious. Each rung is one mirror-pair fork and one
flag. Five endings, four gates, no combinatorial explosion.

- **Threshold vars once, near the end.** A var compared in five places is five
  numbers to rebalance every time you add a beat that grants it.
- **Endings are prose, not summaries.** They are the only scene a player reads
  with nothing left to decide; tell them who they turned out to be.
- **An unreachable ending is a bug your readers will never report.** `--check`
  lists exactly which endings play can reach.
- **Give every failure an ending worth reaching.** The interesting stories do
  not have a losing branch; they have a different life.

---

## What your story costs `--check`

`--check` walks every reachable *state*, not every scene, and dedups on a key
built from:

> the current scene, the flags set, the inventory held, the vars **that some
> condition reads**, and the set of consumed `once` choices.

Two exact folds keep that finite, and they are worth authoring toward:

1. **A var no condition ever reads is dropped from the key entirely.** A pure
   flavour score shown in the `status` bar is free, however far it climbs.
2. **A var that only ever rises is saturated one past its highest threshold.**
   If the only gates on `charis` are `gte 5` and `lt 5`, then 6 and 600
   collapse into one state.

The second fold applies only to vars that are **never `set` and never
incremented by a negative amount**. One decrement anywhere, and that var's
entire reachable range lives in the key from then on. This is the single
largest lever you have over check cost, and it has a design answer: make a cost
a *forgone gain*. The `heavy-purse` temptation reads as expensive -- take the
fixer's silver and you lose standing with the god -- but nothing decrements
`charis`; the clean refusals simply grant it and the corrupt path does not.

What multiplies, roughly:

| Feature | Effect on the walk |
| --- | --- |
| A flag read by any condition | Doubles the states in its scope |
| An item read by any condition | Doubles |
| A `once` choice | Doubles its subtree (consumed is in the key) |
| A rising, gated var | Bounded: about (highest threshold + 2) values |
| A var that is `set` or decremented | Its whole reachable range |
| A var nothing gates on | Free |

The default budget is 500000 states; `--max-states` raises it at roughly linear
cost. When `--check` truncates, its absence-based findings go quiet -- it stops
being able to promise a choice is dead or a scene is a ghost. If you blow the
budget, look for: a var you decrement, a var you `set` from several places, a
long chain of independent `once` pickups, and flags set but read nowhere (the
lint will name those).

---

## Prose and art

- **Printable ASCII only**, tabs and newlines excepted, everywhere -- including
  art file contents. Write `--` for a dash, `...` for an ellipsis, straight
  quotes.
- **Art is drawn verbatim at column 0.** Keep it under ~70 columns and
  square-edged. Reuse an art id across scenes freely; a returning place should
  look like the same place.
- **Scene ids are your only links, and they are global** across every file in
  `scenes/`. Prefix them by act or region (`a2_gymnasion`, `purse_dice`).
- **Split `scenes/` by act, not by size.** All files merge into one map, so the
  split is purely for you.

---

## Writing an expansion

An expansion is an ordinary story directory (or `.nanostory`) layered on with
`--with`, folded in *before* validation. Merging is **append-only**: a new
scene id is added; an existing one is patched (overlay choices appended,
`text`/`art` replaced only if set). Everything else follows from that rule:

- **Never renumber or remove a base scene's choices.** `once` is keyed
  `scene_id#index`, so shifting an index moves what every existing save
  considers spent. Appending is safe; inserting is not.
- **The base must stay playable alone.** If a pack is required for the base to
  make sense, it is not a pack.
- **Art ids must be unique across base and packs** -- a redefinition is an
  error. Reusing a base id by reference is free and usually right.
- **Feed the base's economy rather than inventing one.** The strongest packs
  add a new payoff for state the base already tracks.
- **Check the merge, not just the pack**: `--story BASE --with PACK --check`. A
  pack sound alone can still strand a player once grafted onto a base scene.

The three packs under `expansions/` each carry a README explaining what they
add and why -- `olympiad-heavy-purse` is written as a worked example.

---

## Before you ship

```sh
nanorpg --story mystory --validate     # clean, including lint notes
nanorpg --story mystory --check        # no findings, every ending listed
nanorpg --story mystory --graph mystory.dot    # does the shape match your intent?
nanorpg --story mystory --replay paths/good-ending.nanopath   # once per recording
nanorpg --story mystory --export mystory.nanostory  # one file to hand around
```

Then read your endings out loud, and play once with `NO_COLOR=1` in an
80-column window, which is the terminal you are actually promising to run in.
