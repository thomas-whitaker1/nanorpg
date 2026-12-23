# Checking a story too large to walk whole

`nanorpg --check` normally proves a story sound by visiting every state a player
could ever be in. That is exact, and for most stories it takes a moment. A story
with hundreds of scenes and dozens of flags that matter for a long time has more
states than any computer can visit.

This document explains the other way to check, `"check": "regions"`: what it
proves, how, and why the proof can be trusted. It is for people working on the
engine, and for authors who want to know what a finding rests on. To *use* it,
read [the story format](../STORY_FORMAT.md#regions-region) and the
[author's guide](../AUTHORING.md#checking-a-large-story) instead.

## Contents

1. [The idea](#1-the-idea)
2. [What an author declares](#2-what-an-author-declares)
3. [Shared machinery](#3-shared-machinery)
4. [Scenes that are total on their own](#4-scenes-that-are-total-on-their-own)
5. [Regions](#5-regions)
6. [Reachability](#6-reachability)
7. [Modes, commands and the report](#7-modes-commands-and-the-report)
8. [Folding state](#8-folding-state)
9. [Design choices](#9-design-choices)
10. [How the checker is tested](#10-how-the-checker-is-tested)

Appendices: [a worked example](#appendix-a-a-worked-example) and
[the finding codes](#appendix-b-finding-codes).

---

## 1. The idea

Most scenes in a large story depend on very little. A scene with one choice that
is always open cannot strand anybody, whatever happened in the four hundred
scenes before it. So instead of asking one enormous question about the whole
story, the checker asks many small ones:

| Part | Proves | Looks at | Runs in |
| --- | --- | --- | --- |
| **Total scenes** (4) | The scene offers a choice in every state the story allows | The few keys its own conditions read | `--validate`, `--check` |
| **Regions** (5) | A group of scenes cannot strand the player, however they arrive | Those scenes, from every arrival state | `--check`, with its static half in `--validate` |
| **Reachability** (6) | Every scene, choice and ending can be reached, or never can | Small abstractions of the story, and real playthroughs | `--check` |

The first two say **nobody gets stuck**. The third says **nothing is wasted**.
They fail in opposite directions, on purpose:

- **Stuck players are never missed.** If the check completes and reports no
  soft-lock, there is none. It may report one that play can never actually
  reach (a false alarm), because it considers some states that play never
  produces.
- **Reachability is never guessed.** "Reachable" is only said with a route the
  real engine has replayed. "Dead" is only said when a search that can find
  *more* than play can still never gets there. Everything else is reported as
  **unconfirmed**, by name.

There is no "trust me" switch anywhere. Whatever could leave the proof with a
hole -- an undeclared dependency, a way into the middle of a region, an
assumption nothing guarantees, a walk that ran out of budget -- is itself a
finding.

### What it does not prove

- **Livelock.** It does not prove that every state can still reach an ending. A
  player could in principle wander a loop with no way out of it. The whole walk
  does not prove this either.
- **Conditional paragraphs.** Whether a paragraph can ever show is only checked
  statically: a condition naming state that nothing sets is a lint warning.

### Vocabulary

| Term | Meaning |
| --- | --- |
| **key** | A flag, an item, a var, or whether a `once` choice has been taken |
| **valuation** | A value for each key in some set |
| **available** choice | Its `when` and `if` pass, and it is not a `once` choice already taken |
| **total** scene | In every valuation the story allows, at least one choice is available |
| **region** | An entry scene and every scene reachable from it without passing one of its exits |
| **arrival state** | A valuation the player can enter a region with |
| **outcome** | One way a path leaves a region: the exit or ending, and the net effect on what the rest of the story reads |
| **witness** | A list of choices from the start that the real engine replays |

---

## 2. What an author declares

### 2.1 In `meta.json`

```json
{
  "title": "The Fencing School",
  "start": "spring",
  "check": "regions",
  "groups": {
    "rank": { "flags": ["novice", "squire", "knight"], "exactly_one": true }
  }
}
```

`check` selects the mode. `groups` names flags or items of which at most one, or
exactly one, is ever set. A name may belong to one group only. A group is a
claim, and the checker proves it ([4.4](#44-groups-are-proved-not-believed)).

### 2.2 On a region's entry scene

```json
"yard": {
  "text": "The training yard.",
  "region": {
    "exits": ["spring"],
    "reads": { "vars": ["skill"] }
  },
  "choices": [ ... ]
}
```

- `exits` are the scenes where the region ends. They are not part of it.
- `reads` lists every key whose value on arrival can change what happens inside.
- `assume` (optional) is a condition that holds on every arrival. It narrows the
  states the region is checked from, and every way in must guarantee it.
- `row` (optional) groups several regions for contracts ([5.8](#58-contracts)).

A region's id is its entry's id. Most scenes need no region. One is for scenes
that are only complete because of how the player got there: a venue entered only
while it is open, or a fork on something the scenes before it decided.

### 2.3 Membership is computed

Members are the entry and every scene reachable from it without passing an exit.
Every `goto` of a member therefore lands on a member, an exit or an ending.

An **ending is never a member**, even without being listed as an exit. It has no
choices, so it cannot strand anybody, and nothing about the arrival can change
what happens there. This lets any number of regions lead to the same ending.

Regions may nest or overlap. Each is proved independently, so overlap costs
time and never correctness.

### 2.4 Expansions

Merging stays append-only. The base story owns `check`. An expansion may add
groups, add members to a group, add regions, and widen a base region's `exits`
and `reads`. It may not give a base region an `assume` or move it to another
row: where a base region starts is a promise between scenes the expansion did
not write.

---

## 3. Shared machinery

Every part decides conditions over *all* the values a few keys can take. Three
small, exact pieces make that possible.

### 3.1 Facts about vars

Computed once per story from the starting state and every effect:

| Fact | Meaning |
| --- | --- |
| `whole` | The var starts as a whole number and is only ever changed by whole numbers |
| `low`, `high` | The least and greatest value it can ever hold, where there is one. A var no effect lowers can never be below its lowest starting or `set` value |
| `values` | For a var that is only ever `set`, the complete list of values it can hold |

Likewise a flag nothing sets, or an item nothing grants, is known to be absent.
Each fact holds in the starting state and is preserved by every choice, so it
holds in every state of every playthrough. None is declared, so none can be
declared wrongly.

### 3.2 Cells

A set of conditions compares a var with a handful of thresholds. These cut the
number line into **cells**: each threshold as a point, and each open interval
between neighbours. Every comparison gives one answer across a whole cell, so
one decision per cell covers infinitely many values.

A comparison is decided on the cell itself, never on a number picked to
represent it. Picking a representative (the threshold plus one, say) goes wrong
for fractions, and for numbers so large that adding one changes nothing.

Cells no value can occupy are dropped, using the facts above.

### 3.3 Enumerating valuations

The enumerator lists every valuation of a small set of keys that the story
allows. Flags and items take two values each, and vars one per cell. Members of
a group are listed together: "none of them", then each one alone. A group of
sixteen ranks is at most 17 cases, not 65,536.

When only some members of an exactly-one group are read, "none of these" is kept
as a case, because the one that is set may be one nobody asked about.

Everything that uses the enumerator has a cap, and says so when it is exceeded.
Nothing samples.

---

## 4. Scenes that are total on their own

### 4.1 The question

A scene is total if, in every valuation of the keys its conditions read, at least
one choice is available. Keys it does not read cannot matter.

A `once` choice never counts. Whether it has been taken is not tracked here, so
the safe reading is that it may already be gone.

### 4.2 The method

1. An ending, or a scene with an unconditional repeatable choice, is settled at
   once. That is most scenes.
2. Otherwise every valuation is tried, up to 65,536. The first one that leaves
   the player nothing is reported.
3. A scene too wide for that is tried by its narrowest choices. If a few of them
   are total between them, so is the scene. A hub with fifty gated visits and a
   simple pair of "wait" and "move on" choices passes this way.

The order is fixed, so the same story always reports the same gap.

### 4.3 The findings

```
scene 'yard' offers no choice when skill is above 2 (e.g. 3). Make the choices
cover that case, or declare a region that rules it out.
```

This is `not-total`, or `not-total-undecided` for a scene too wide to decide.
Neither is reported for a scene inside a region: the region decides it, with the
states that can actually arrive.

### 4.4 Groups are proved, not believed

Every proof here leans on the groups, so a false group would undermine all of
them. `group-broken` proves each one by induction:

- **Start:** the starting state satisfies it.
- **Step:** take each choice that writes a member, from every valuation the
  groups and the choice's own conditions allow. The group must still hold after
  the effect.

A group that can break is an error, reported with the choice that breaks it. This
runs in both modes.

---

## 5. Regions

### 5.1 Static checks

These need no walk, so `--validate` runs them too. A region with an error here is
reported as unproven and is not walked.

| Code | Why it matters |
| --- | --- |
| `region-side-entry` | A choice outside leads past the entry. Play could arrive in a state the check never started from |
| `region-undeclared-read` | Something inside depends on a key `reads` does not list ([5.2](#52-what-a-region-reads)) |
| `region-assume-unmet` | Some way in does not guarantee `assume` ([5.3](#53-discharging-assume)) |
| `region-var-unbounded` | A var changed inside has no limit, so its arrival values cannot be listed ([5.4](#54-arrival-states)) |
| `region-too-wide` | More than 65,536 arrival states |

Two are warnings, and only point at something stale: `region-unused-read` and
`region-exit-unreached`.

Ways in are counted only from scenes that can be reached from the story's start.
A region nothing leads into is checked from the starting state if it holds the
story's start.

### 5.2 What a region reads

The checker computes the keys that matter on arrival: those that some path from
the entry reads before overwriting. Setting or clearing a flag, adding or removing
an item, and setting a var all overwrite. Adding to a var does not, since the
result still depends on what it was.

`reads` must cover that set. Why declare something that can be computed? Because
the declaration is a budget and a promise. A reviewer can see what a venture is
allowed to depend on, and one that quietly grows a new dependency fails with a
message instead of becoming slower to check. The message is ready to paste:

```
region 'yard' depends on var 'skill' on arrival (read by 'yard' choice 0) but
does not declare it. Set its "reads" to {"vars": ["skill"]}.
```

A key the region only uses internally needs no declaration if the entry's choices
set it first.

### 5.3 Discharging `assume`

An assumption comes with an obligation. For each choice that leads into the
region from outside, every state in which that choice is available must satisfy
`assume` once its effect is applied. Conditions are conjunctions over independent
keys, so this is decided exactly: flags and items by enumeration, vars by moving
intervals.

Where exactness would be lost, such as arithmetic on a var past 2**52, the way in is
reported as unmet. That can only cause a false alarm.

An `assume` may mention a flag the region never reads. An arrival is then allowed
if *some* value of that flag satisfies it. Reading the flag as unset instead
would drop real arrivals, and with them real soft-locks.

### 5.4 Arrival states

The region is checked from every valuation of its live keys that the story and
`assume` allow:

| Key | Values tried |
| --- | --- |
| Flag or item | Absent and present |
| Members of one group | None, and each one alone |
| A `once` choice inside the region | Taken and not taken |
| A var nothing inside adds to | One per cell of the region's own thresholds |
| A var that only rises inside | Each whole number up to the top threshold, and one class for everything beyond |
| A var that only falls inside | The mirror image |
| A var that does both | Each whole number in a finite range |

A var that is added to inside must be listed number by number, because two values
in one cell can reach a threshold after different numbers of steps. That is why
it must be a whole number with a bound on the side it starts from. The bound can
come from the story or from `assume`.

Keys that are not live on arrival are given a fixed value. By definition, nothing
inside can tell the difference.

### 5.5 The walk

The region becomes a small story of its own: its members, unchanged, and an empty
scene for each exit and ending. The checker's ordinary walk explores it from
every arrival state at once, so arrivals that converge share their work. All the
state folding in [section 8](#8-folding-state) applies, using only the
thresholds and effects inside the region.

The walk yields three things:

- **`region-softlock`:** a member that has choices was reached with none
  available. The finding names the arrival state and the choices that lead there.
- **Dead scenes and choices:** members never reached, or choices never offered,
  from any arrival.
- **`region-truncated`:** the walk passed `--max-states`. The region is unproven.

```
region 'yard': arriving when skill is above 2, nothing is offered at 'yard'
itself. This arrival state may not be reachable in play; if it is not, rule it
out: tighten the region's "assume" (the scenes that lead here must then
guarantee it), or declare a group.
```

### 5.6 Soundness

This section argues that no soft-lock is missed.

A *play* is a sequence of states from the story's start, each step taking an
available choice. A *visit* to a region is a maximal stretch of a play that
begins by arriving at the entry from outside (or at the start of the story) and
stays among the members.

**Lemma 1 (facts and groups).** Every state of every play satisfies every group
and every var fact. *Proof:* both are proved for the starting state and for every
choice (3.1, 4.4).

**Lemma 2 (visits cover members).** If there is no `region-side-entry`, every
state of a play at a member scene lies in a visit. *Proof:* trace the play
backwards. Each step came from a member, or from outside. A step from outside
lands on the entry, or `region-side-entry` would have fired. A play is finite, so
the trace ends at such an arrival or at the start of the story, which is then the
entry.

**Lemma 3 (arrivals satisfy `assume`).** If there is no `region-assume-unmet`,
the state at the start of every visit satisfies `assume`. *Proof:* the state
before the arriving choice satisfies the groups and facts (Lemma 1) and that
choice's own conditions, since it was taken. Every such state was checked (5.3).

**Lemma 4 (arrivals are enumerated).** If the remaining static checks pass, then
for the state at the start of any visit there is an enumerated arrival state that
agrees with it on every key live at the entry, up to the classes of section 8.
*Proof:* by Lemmas 1 and 3 the state satisfies the facts, the groups and
`assume`, and 5.4 lists every valuation that does.

**Lemma 5 (the walk follows the visit).** From two states that agree on the live
keys, the same choices are available, and taking the same choice from both keeps
them in agreement. *Proof:* this is exactly the property the folds in section 8
must have for the whole-story walk to be correct. Regions add no new reasoning
about states of their own. A step to an exit ends the visit, and the walk ends
there too.

**Theorem (regions).** If a region's static checks pass and its walk completes,
every soft-lock that play can reach at one of its members is reported as
`region-softlock`. *Proof:* Lemma 2 places the state in a visit. Lemmas 3 to 5
give a walked state at the same scene that offers the same choices: none.

**Theorem (stories).** Suppose no group is broken, and every scene with choices is
either total, or a member of some region whose static checks passed, whose walk
completed, and which reported no `region-softlock`. Then no play reaches a
soft-lock. *Proof:* a total scene offers a choice in every state that satisfies
the groups and facts, which by Lemma 1 is every state of play. Any other scene is
covered by the theorem above.

**Where false alarms come from.** Two places only: an arrival state that play
never produces, and a valuation in 4.1 that play never produces. Both sets
contain everything real, and more.

**What would void the proof, and how it shows:**

| Hazard | Reported as |
| --- | --- |
| A dependency nobody declared | `region-undeclared-read` |
| A way into the middle of a region | `region-side-entry` |
| An assumption nothing guarantees | `region-assume-unmet` |
| A group that is not exclusive | `group-broken` |
| A walk that did not finish | `region-truncated` |
| A scene too wide to decide | `not-total-undecided` |

### 5.7 Removing a false alarm

In order of preference, each of these makes the story more robust rather than the
checker quieter:

1. Make the scene total. End a ladder of `eq` choices with `gte`, or give a hub a
   choice that is always open.
2. Declare the group that makes the state impossible.
3. Tighten `assume`, which obliges every way in to guarantee it.
4. Set scratch state on the way in, so its old value cannot matter.

There is deliberately no fifth option.

### 5.8 Contracts

A large story is often planned before it is written: this venture may end in one
of these four ways, and nothing downstream should expect a fifth. `--against`
turns such a plan into a check.

**A region's summary is a stub scene.** The net effect of a path is itself an
effect. The last write to a flag wins, additions add up, and a `set` overwrites. So
one outcome is exactly one choice: the arrival as its `if`, the net effect as its
`effect`, and the exit as its `goto`. A skeleton story made of such stubs is a
contract, with no new file format, and it can be read and played.

**Comparing.** For each region with a stub of the same id, the declarations must
match, and then the summaries must be **equal**, over the same arrival states:

```
arriving when skill is 2 or more, region 'yard' can end at 'watched' changing
nothing; the skeleton allows no such outcome
```

A summary covers the keys that are written inside and read somewhere outside: by
a condition, a paragraph, a term, an addon's display or another region's
`assume`. Everything else is the region's own business.

Summaries are computed by playing the region out in the real engine with exact
values, not by the folded walk. A loop that keeps changing a summarised key has no
finite summary and is reported as `contract-unsummarized`. The soft-lock proof is
not affected.

**Rows.** Several regions can share a `row`, named after the first of them, and
are then compared as one with the stub of that name. A row is played from its
first region and from every other region in it that the outside story leads into,
so a later way in cannot change its outcomes unnoticed.

---

## 6. Reachability

### 6.1 Three verdicts

| Verdict | Only ever justified by |
| --- | --- |
| **Confirmed** | A route from the start that the real engine replays to the target |
| **Dead** | A completed search of something that contains every real play, in which the target never occurs |
| **Unconfirmed** | Neither of those, within the budget |

The targets are every scene, every choice and every ending. A replay confirms
everything it passes: each scene it stands in, and each choice it is *offered*
along the way.

### 6.2 Cheap answers first

- The story's own `witnesses.json`, or the files given with `--witness`, are
  replayed first. For a story that ships complete witnesses, that settles
  everything.
- A scene or choice that no arrival reached in a completed region walk is dead.
  The arrivals include every real one, so this is a proof.

A witness the engine refuses is reported as `witness-broken`, with the step it
stopped at. A label that names a scene is a claim that the route ends there, and
one that replays to somewhere else is `witness-astray`.

### 6.3 The search

What is left is searched for in a **slice**: the same story with all but a few
keys forgotten, always in the direction that makes choices easier to take.

| In the story | In the slice |
| --- | --- |
| `all`, `none`, `items` | Forgotten names are dropped |
| `any`, `count` | Kept only if every name is tracked |
| `vars` | Checks on forgotten vars are dropped |
| `when` | The same as `if` |
| `once` | Kept only if tracked, otherwise the choice can be repeated |
| Effects and starting state | Restricted to tracked keys |

Every real play is therefore also a play of the slice. If a completed walk of the
slice never reaches a target, no play does. If the walk finds a route, the route
is only a candidate, and the real engine decides:

```
track the few keys the target depends on
repeat, up to 12 times:
    walk the slice
        never reaches the target   ->  dead (proved)
        ran out of budget          ->  unconfirmed
    replay its shortest route in the real engine
        arrives                    ->  confirmed (proved)
        refused at some choice     ->  track that choice's keys too
give up                            ->  unconfirmed
```

Each refusal must come from a forgotten key, because the slice and the engine
agree about the tracked ones. So the tracked set grows every time round. Walks
are shared between targets that track the same keys, and a completed walk proves
dead every target it never reaches, not only the one it was run for.

### 6.4 Finding witnesses

The slice search is good at proofs and poor at long, specialised playthroughs. For
those, `--witness-out` plays the real game:

1. **Broad play.** Simulated players, each with its own random taste for the
   story's flags, items and vars, play from the start.
2. **Exploring from known states.** Each target still missing gets a search that
   restarts from states earlier routes have passed, preferring the ones tried
   least. Preferring states that *look* promising works worse: it keeps returning
   to late states with the wrong history.
3. **Beam search.** Some targets need a player who specialised early and stayed
   with it. For these, every move is tried from the best few states per scene.

A greedy pass then keeps a small set of routes that covers everything found. The
search is seeded, so the same story always gives the same routes. Every route it
writes has been replayed, so it is a proof as it stands.

When scenes are rewritten, routes through them stop replaying. `--witness-out`
repairs those first. It finds the regions a route crossed, tries other ways
through them, and keeps a repair only if the rest of the route still arrives where
it used to.

### 6.5 Checkpoints

A replay passes through many states, and the way to each is known. Up to four per
scene are kept as checkpoints. Before walking a slice from the start of the
story, the search tries the nearest checkpoints, over just the scenes between
them and the target. That keeps the cost of a late target from growing with
everything that comes before it.

This is used only when those scenes are at most a quarter of the story. A
checkpoint walk that finds nothing proves nothing, so the search falls back to the
walk from the start.

### 6.6 What is complete

- **"Dead" and "confirmed" are always proofs.**
- **Finding a route is best effort.** A target that can be reached may still be
  reported as unconfirmed.

### 6.7 Reporting a miss

An unconfirmed target is never called dead and never dropped. The message says
what was tried and which choice blocked the way. If no ending could be confirmed,
that is an error, `no-ending-confirmed`. If every ending is proved dead, it is
`no-ending`, as in the whole-story check.

---

## 7. Modes, commands and the report

| `meta.json` | `--check` | `--validate` |
| --- | --- | --- |
| No `check`, or `"whole"` | Walks every reachable state. Regions are ignored | The author lint and `group-broken` |
| `"check": "regions"` | Sections 4, 5 and 6 | Also section 4 and the static half of section 5 |

| Option | Use |
| --- | --- |
| `--check-mode whole` or `regions` | Override the mode for one run |
| `--region ID` | Check one region: the fast loop while writing it |
| `--witness PATH`, `--witness-out PATH` | Replay known routes, or find and repair them |
| `--against PATH` | Compare with a skeleton story |
| `--max-states N` | Limit each walk |

The report opens with a tally, so that "no problems" can never mean "nothing was
checked":

```
mode: regions  |  scenes total on their own: 6  |  regions: 1  |  states explored: 101
left to region checks: 0 scenes  |  not total: 0
regions: 1 proven
  widest: yard (3 arrival states, 4 scenes, 7 states)
reachability: 8/8 scenes and 12/12 choices confirmed, 0 dead, 0 unconfirmed
endings confirmed: 2
endings: watched, won
no structural problems found.
```

The MCP server's `check_story` gives the same answers as structured data. It
limits the reachability search in total, so an interactive check always comes
back, saying what it left unconfirmed.

---

## 8. Folding state

Both modes use the same walk, and it stays small by merging states that no
condition can ever tell apart. Region walks inherit this, and it is what Lemma 5
relies on.

### 8.1 Forgetting what no longer matters

A key stops distinguishing states once nothing reachable from here reads it
before it is overwritten. The analysis follows the scene graph and ignores
conditions, so it can only keep too much. Anything new that observes state during
a walk has to count as a read, or this stops being safe.

### 8.2 Saturating vars

A var that only rises, and has passed the highest number any condition compares
it with, will answer every future question the same way. All such values become
one class, stored as infinity. The same holds in reverse for a var that only
falls.

Whether the highest threshold itself joins that class depends on how it is
compared:

| Comparison with the top threshold `c` | At `c` | Above `c` | May `c` join? |
| --- | --- | --- | --- |
| `gte`, `lt` | the same | the same | yes |
| `gt`, `lte`, `eq`, `ne` | one answer | the other | no |

So `c` joins only when every comparison at `c` is `gte` or `lt`. This matters
because ladders ending in `gte` are the usual way to write a gate, and saving one
value per var multiplies across vars.

The class is stored as infinity and never as `c` or `c + 1`, because no ordinary
number answers every comparison the way the whole class does.

### 8.3 Regions fold tighter

The fold looks only at the story it is given. Inside a region, that is the
region's own thresholds and effects. A var the story compares with 6, but a
venture compares with 3, has fewer classes in that venture's walk. The arrival
states of 5.4 use the same rule, so the two always agree about what a class is.

---

## 9. Design choices

**The mode is declared, not detected.** A story near the limit would otherwise
switch modes after a small edit, and the two modes can differ in their false
alarms. An expansion could also change how its base story is checked.

**Regions are declared on the scene where they begin.** A separate file would
drift away from the scenes it describes, and several authors would contend for
it. The cost is that a scene carries data that play ignores.

**A contract must match exactly.** Allowing a region to do *less* than its stub
would be friendlier, but a promised outcome could then vanish, and with it an
ending somewhere else.

**There is no way to suppress a finding.** Every suppression considered was also
a way to ship a soft-lock.

**Soft-locks are warnings, and holes in the proof are errors.** A reported
soft-lock may be a false alarm. A broken group or an undeclared read means the
checker cannot vouch for its answer. The stories bundled with nanorpg are held to
zero findings of either kind.

**Witnesses are kept beside the story.** They are proof rather than content, but
an installed copy needs them for `--check` to be quick, and authoring tools can
then keep them up to date.

**Small stories should stay with the whole walk.** It is exact, needs no
declarations, and on a small story usually explores fewer states than this
method does.

---

## 10. How the checker is tested

A checker that misses a soft-lock looks exactly like one that found nothing, so
most of the tests are about catching it out.

### 10.1 The differential oracle

Random stories small enough to walk whole are given random regions, assumptions
and groups, and checked both ways. For every story:

- each scene where the whole walk strands the player must be flagged by the
  compositional check;
- each scene or choice the compositional check calls dead must be absent from the
  whole walk.

False alarms are allowed, and their rate can be printed. Some of the story
families are also refereed by a plain walk of the real engine, so that a mistake
shared by both checkers would still show. Separate tests confirm that the
generated stories really do contain the features being tested, so the oracle
cannot pass by being empty.

The generators are in `benchmarks/`: `storygen.py`, `densegen.py`, `regiongen.py`
and `fuzzgen.py`.

### 10.2 Properties of the pieces

The cells, the enumerator, the slices and the folds each have their own tests,
several against brute force. One property ties the modes together: a single region
around the whole story must report exactly the soft-locks the whole walk does.

### 10.3 Named counterexamples

Random tests can miss a bug for a long time. For the conditions the proof depends
on, there are small hand-built stories in which the answer changes if that
condition is dropped. For example:

- a `once` choice that is a scene's only way out does not make it total;
- a `when` beside an `if` counts as a read on arrival;
- a threshold in a `when` splits the arrival classes.

### 10.4 Scale

Generated stories of about a thousand scenes and 250 regions are checked under a
time limit loose enough for a shared build machine. This is the test that would
notice the cost starting to grow faster than the story.

---

## Appendix A. A worked example

A year at a fencing school. Each spring the player trains, works, or, once four
years have passed, rides to the tourney.

```json
{
  "spring": {
    "text": "A new year at the fencing school.",
    "choices": [
      { "label": "Train in the yard.", "goto": "yard",
        "if": { "none": ["yard_shut"], "vars": { "year": { "lte": 3 } } },
        "effect": { "vars": { "year": { "inc": 1 } } } },
      { "label": "Work, and let the year pass.", "goto": "spring",
        "if": { "vars": { "year": { "lte": 3 } } },
        "effect": { "vars": { "year": { "inc": 1 } } } },
      { "label": "Ride to the tourney.", "goto": "tourney",
        "if": { "vars": { "year": { "gte": 4 } } } }
    ]
  },
  "yard": {
    "text": "The training yard.",
    "region": { "exits": ["spring"], "reads": { "vars": ["skill"] } },
    "choices": [
      { "label": "Learn to stand.", "goto": "yard_stand",
        "if": { "vars": { "skill": { "eq": 0 } } } },
      { "label": "Learn to move.", "goto": "yard_move",
        "if": { "vars": { "skill": { "eq": 1 } } } },
      { "label": "Spar with the master.", "goto": "yard_spar",
        "if": { "vars": { "skill": { "gte": 2 } } } }
    ]
  },
  "yard_stand": {
    "text": "You learn to stand.",
    "choices": [
      { "label": "Rest.", "goto": "spring",
        "effect": { "vars": { "skill": { "inc": 1 } } } }
    ]
  },
  "yard_move": {
    "text": "You learn to move.",
    "choices": [
      { "label": "Rest.", "goto": "spring",
        "effect": { "vars": { "skill": { "inc": 1 } } } }
    ]
  },
  "yard_spar": {
    "text": "The master is waiting.",
    "choices": [
      { "label": "Lose with grace.", "goto": "spring",
        "effect": { "vars": { "skill": { "inc": 1 } } } },
      { "label": "Strike after the bell.", "goto": "spring",
        "effect": { "flags": { "yard_shut": true } } }
    ]
  },
  "tourney": {
    "text": "The lists are open.",
    "choices": [
      { "label": "Fight.", "goto": "won",
        "if": { "vars": { "skill": { "gte": 3 } } } },
      { "label": "Watch.", "goto": "watched" }
    ]
  },
  "won": { "text": "You win." },
  "watched": { "text": "You watch." }
}
```

What each part concludes:

1. **Facts.** `skill` and `year` are whole numbers that start at 0 and never fall.
2. **Total scenes.** `spring` has no choice that is always open, but `lte 3` and
   `gte 4` cover every whole number between them, so it is total. `yard` is total
   too: `eq 0`, `eq 1` and `gte 2` leave nothing out.
3. **The region.** Its members are `yard` and the three `yard_` scenes. The only
   key that matters on arrival is `skill`. `yard_shut` is written inside but never
   read there, so it need not be declared.
4. **Arrival states.** `skill` rises inside, and its top gate is `gte 2`, so its
   classes are 0, 1, and 2 or more: three arrival states.
5. **The walk.** Seven states in all. Every path returns to `spring`, so the
   region is proven.
6. **Reachability.** The search finds and replays routes to both endings. The
   first ending of all needs only patience: work for four years, ride, and watch.

The report for this story is the one shown in [section 7](#7-modes-commands-and-the-report).

Now change the last choice in `yard` from `gte 2` to `eq 2`. A player who has
trained three times finds nothing on offer, and the check answers with the
`region-softlock` shown in [5.5](#55-the-walk).

## Appendix B. Finding codes

| Code | Severity | Section |
| --- | --- | --- |
| `group-broken` | error | 4.4 |
| `not-total`, `not-total-undecided` | warning | 4.3 |
| `region-missing-exit` | error | 2.2 (an exit that names no scene) |
| `region-side-entry` | error | 5.1 |
| `region-undeclared-read` | error | 5.2 |
| `region-assume-unmet` | error | 5.3 |
| `region-var-unbounded` | error | 5.4 |
| `region-too-wide` | error | 5.1 |
| `region-unused-read`, `region-exit-unreached` | warning | 5.1 |
| `region-softlock`, `region-truncated` | warning | 5.5 |
| `contract-declaration-differs` | error | 5.8 |
| `contract-extra-outcome`, `contract-missing-outcome` | error | 5.8 |
| `contract-row-entry`, `contract-unsummarized` | error | 5.8 |
| `contract-region-missing` | warning | 5.8 |
| `witness-broken`, `witness-astray` | warning | 6.2 |
| `unconfirmed-scene`, `unconfirmed-choice`, `unconfirmed-ending` | warning | 6.7 |
| `no-ending-confirmed`, `no-ending` | error | 6.7 |
| `ghost-scene`, `dead-choice` | warning | 5.5, 6.3 |
