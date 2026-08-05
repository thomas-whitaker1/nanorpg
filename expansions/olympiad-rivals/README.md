# Rivals of Elis

A recurring-character `--with` expansion for the bundled **The Olive Crown**
(`olympiad`) story, and a worked example of threading one flag across several
patched scenes in different acts.

```sh
nanorpg --story olympiad --with expansions/olympiad-rivals
```

## What it adds

A rival athlete -- **Theron of Tegea**, a fellow Arcadian from a prouder,
larger city, entered for your own contest -- whom you meet during the
compulsory month of training at Elis and cross again twice more before the
Games are out:

- **Act 2, the palaistra.** The trainers pair you against him in the daily
  drill and he plays it foul and contemptuous. You either answer with clean
  skill and earn his respect, or trade insult for insult and make an enemy.
- **Act 3, the Sacred Way.** On the two-day procession to Olympia he falls into
  step beside you. Here the relationship can *deepen* or *flip*: a respectful
  rivalry can sour into feud, or -- since no man should carry hate across the
  truce of Zeus onto sacred ground -- a feud can be set down with an offered
  hand.
- **Act 5 of the festival, the crowning.** As the victors are drawn up before
  the Temple of Zeus, Theron catches your eye one last time. Whether he salutes
  you or curses you turns on the whole arc of the rivalry *and* on whether you
  won your own event.

It is recurring-character flavour: it changes no ending and leaves the base
perfectly playable on its own.

## How it works (flags threaded across acts)

This pack exists to prove a single flag can be set in one patched scene and read
(and rewritten) in others, several acts apart:

- A `rival_respect` / `rival_feud` pair is **set** in the Act 2 encounter,
  **read and optionally flipped** in the Act 3 encounter (the flip clears the
  old flag by setting it `false`, so the two are never both live), and **read
  again** in the Act 5 payoff -- where it is combined with the base story's own
  `won_event` flag to choose one of four reactions.
- Each encounter is grafted on **append-only**, exactly as the merge demands:
  `scenes/rivals.json` patches three base scenes (`a2_rivals`, `a3_procession`,
  `a4_d5_crowning`) by appending a single choice that runs parallel to the
  base's own "continue" and funnels back to the same next scene -- so the spine
  is never diverted and the base remains fully playable.
- The later two hooks gate their appended choice on `any: [rival_respect,
  rival_feud]`, so they appear only once you have actually met Theron at Elis.
- The vignettes **reuse the base's art** (`palaistra`, `road`, `wreath`) by id,
  so the pack ships no art of its own and never collides.
- Effects land on `arete` (which the base reads in no condition) and on small,
  in-character touches of `charis`; the crowning payoff is pure narrative.

## Historical notes

Set, like the base, in the late fifth century BC. Tegea was one of the great
cities of Arcadia and a natural rival to its smaller neighbours; little
Stymphalos, by its bird-haunted lake, was famed chiefly for the Stymphalian
birds of Herakles. The compulsory thirty-day assembly and drill at Elis under
the Hellanodikai (who could send the unfit home), the rough courtesies of the
palaistra, the two-day procession down the Sacred Way under the Olympic truce
(*ekecheiria*), and the naming of each victor with his father's name and city
before all the assembled Greeks are all attested.
