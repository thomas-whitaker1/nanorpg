# Writing for nanorpg

A craft guide. [The story format](STORY_FORMAT.md) is the authoritative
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
- **Keep numbers human-sized.** A var counts coins or days, not atoms: story
  numbers must stay within +/-2**52, where whole numbers still add exactly,
  so `--check` and play always agree.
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
- **Say so when flags exclude each other.** A title, a spouse, a side taken:
  if at most one of a set of flags can ever be set, declare them a group in
  `meta.json` (`"groups": {"spouse": {"flags": [...]}}`). The lint then
  *proves* it -- the marriage choice must gate on `"none"` of the other
  spouses, or clear them -- and the checks stop imagining a player wed twice.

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

One choice often wants both: hidden outside its season, teased within it. Put
the season in `when` -- a failing `when` always hides, `locked` or not -- and
the requirement in `if`:

```json
{
  "label": "Petition the council for a seat.",
  "goto": "y4_council",
  "when": { "vars": { "year": { "eq": 4 } } },
  "if": { "vars": { "renown": { "gte": 3 } } },
  "locked": "The council will not hear someone so little known."
}
```

Outside year 4 the player sees nothing; in year 4 without the renown they see
the dimmed line. A `when` is a real gate to `--check`, exactly like an `if`.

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

Exact folds keep that finite, and they are worth authoring toward:

1. **A var no condition ever reads is dropped from the key entirely.** A pure
   flavour score shown in the `status` bar is free, however far it climbs.
2. **A var that only ever rises is saturated past its highest threshold.** If
   the only gates on `charis` are `gte 5` and `lt 5`, then 6 and 600 collapse
   into one state. A var that only ever falls is saturated below its lowest
   threshold the same way.
3. **State nothing can read again is forgotten.** A flag, item, `once` choice
   or var counts only while some scene still reachable from where the player
   stands has a condition that reads it (a `once` choice reads itself; a var
   stops counting where a `set` will overwrite it before any read). Chapter
   flags no later scene mentions, and `once` pickups in rooms the player has
   left behind for good, stop multiplying states the moment they go out of
   reach.

The rising fold applies only to vars that are **never `set` and never
incremented by a negative amount**, and the falling fold only to vars **never
incremented by a positive amount**. A var that moves both ways keeps its
entire reachable range in the key while it is live. This is the single largest
lever you have over check cost, and it has a design answer: make a cost a
*forgone gain*. The `heavy-purse` temptation reads as expensive -- take the
fixer's silver and you lose standing with the god -- but nothing decrements
`charis`; the clean refusals simply grant it and the corrupt path does not.

What multiplies, roughly, *in the region where something can still read it*:

| Feature | Effect on the walk |
| --- | --- |
| A flag read by a condition | Doubles the states until no reachable scene reads it |
| An item read by a condition | The same |
| A `once` choice | Doubles them until its scene is out of reach |
| A var that only rises (or only falls), gated | Bounded: the values up to its outermost threshold, plus one |
| A var that moves both ways | Its whole reachable range |
| A var nothing gates on | Free |

So scope state to where it matters: a flag a later chapter never reads costs
nothing once that chapter starts, but one "memory" flag read at the finale
doubles every state between where it is set and the end.

The default budget is 2000000 states (a few seconds); `--max-states` raises it
at roughly linear cost -- about 1.5 s and 100-200 MB per million states. When
`--check` truncates, its absence-based findings go quiet -- it stops being able
to promise a choice is dead or a scene is a ghost, and its warning says whether
the walk was still growing when it stopped. If you blow the budget, look for: a
var that moves both ways, a long chain of independent `once` pickups in a hub
the player keeps returning to, and flags read late in the story but set early.

### Checking a large story

Some stories are too big for any budget: a dozen bond meters, a year clock and
a hundred done-flags multiply past what any walk can visit. Such a story says
`"check": "regions"` in `meta.json`, and `--check` proves it piece by piece
instead -- at a cost that grows with the number of scenes, not states. Two
habits make that work:

- **Write scenes that are total on their own.** The lint tries every
  combination of what a scene's conditions read, and a scene that always
  offers something needs nothing more. Most do already: a hub has a way on, a
  router ends its ladder with `gte` (`eq 0 / eq 1 / gte 2`), a mirror pair is
  `"all": [x]` / `"none": [x]`. A hub of gated ventures is fine as long as some
  part of it is total -- "a season passes" (`lt 4`) beside "the era ends"
  (`gte 4`).
- **Put what depends on how the player arrived in a region.** A venue entered
  only while it is open, a climax that needs a bond the venture itself
  raised: declare a `region` on the entry scene, with `exits` (back to the
  hub) and `reads` (what matters on arrival -- `--validate` names anything
  missing, with the value to paste). Keep regions small and their reads few:
  each is walked from every combination of its reads, so six keys is a lot.

Scratch state a region uses only inside needs no declaration if the entry's
choices set it on the way in (`"flags": {"seen_scout": false}`). Flags that
exclude each other -- a spouse, a title -- belong in a group, which both
shrinks a region's arrivals and makes impossible states impossible.

Reachability -- every ending can be reached, no choice is dead -- is then
proved by routes the engine replays. The checker finds most itself, and
`--check --witness-out witnesses.json` (the MCP `generate_witnesses`) searches
the game for most of the rest and saves them; for what is left (a deep ending
behind a long chain of conditions), play there once with `play_path` or
`--record` and keep the route as a witness. One witness per
ending is a good habit anyway: it is the shortest proof the ending still
works after every later edit.

Several authors writing one story can work to a skeleton: one stub scene per
planned region, one choice per outcome it promises. `--check --against
SKELETON` then says exactly where a finished region does more, or less, than
its stub. When the plan really changes, change the stub first -- the contract
is the coordination point, not the finished scene.

While you write one region, check it alone: `--check --region ID` (its entry
scene's id) proves just that region -- its declaration, its walk from every
arrival, and with `--against` its stub -- in well under a second, however large
the rest of the story is.

When a region reports a soft-lock from an arrival play cannot produce, do not
loosen the scene: say why it cannot happen. Add the missing gate to the way in
and copy it into the region's `assume`, or declare the group. Every `assume` is
proved at every way in, so it can never hide a real soft-lock.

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
- **Let a scene remember instead of forking it.** When the only difference
  between two versions of a scene is a line of reaction, keep one scene and
  put the reaction in a conditional paragraph (`paragraphs`). Fork the scene
  only when the *choices* differ too. Write each paragraph to read well
  whichever of its neighbours also shows -- several can hold at once, in the
  order written -- and pair a reaction with its absence (`all` / `none` on the
  same flag) when silence would read as a gap. Paragraphs never change what
  the player can do, so `--check` ignores them; the lint still catches a name
  in one that nothing sets.
- **Name the player with a term, not a fork.** When a word changes with state
  -- a title, a rank, what the village calls you -- declare it once in
  `meta.json`'s `terms` and write `{title}` wherever it appears. Order the
  cases most specific first (the first that holds wins) and make `else` the
  word for a player who has earned nothing yet. Read a line aloud with every
  case in it: "Welcome back, {title}" must work for "Your Majesty" and for
  "stranger" alike, so keep terms to nouns and phrases that slot in anywhere.
  A term is inserted exactly as written, never capitalised for you: if one
  must open a sentence, declare a capitalised twin (`Title` beside `title`)
  rather than starting the sentence with the lower-case one.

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
- **Patch with only what you add.** A patch scene carries just its new
  choices; give it `"text": ""` to keep the base's text (empty text is not
  applied) and leave out `art`. Your choices land after the base's: patching a
  scene that has four choices puts yours at index 4. Paragraphs work the same
  way: a patch's paragraphs follow the base's, so a pack can make a base scene
  react to the pack's own state.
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
