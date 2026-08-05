# Sideshows of Olympia

A small `--with` expansion for the bundled **The Olive Crown** (`olympiad`)
story, and a worked example of nanorpg's modular-expansion seam.

```sh
nanorpg --story olympiad --with expansions/olympiad-sideshows
```

## What it adds

On the first day of the festival -- before the Hellanodikai call the rolls --
you may wander the sanctuary and spend an hour on one of four wonders the main
story never stops for:

- **The sacred olive** (*Kallistephanos*) behind the temple, from which the
  victors' crowns are cut with a golden sickle.
- **The Victory of Paionios**, the newly raised gilded Nike on the terrace of
  city treasuries below the hill of Kronos.
- **The sophists' colonnade**, where Hippias of Elis holds forth and Gorgias
  of Leontini calls for Greek concord.
- **The great panhellenic fair** under the Sacred Truce, flies and all, where
  the Eleians sacrifice to Zeus Apomyios, the Averter of Flies.

Each is a short historical vignette that grants a little `arete` (glory) and
returns you to the spine exactly where the base story would have gone. It is
pure flavour: it changes no ending and leaves the base perfectly playable on
its own.

## How it works (the modular-expansion seam)

- The base story is untouched on disk; this directory is layered on at launch.
- `scenes/sideshows.json` **patches** the base `a4_d1` scene by appending one
  "wander" choice (base choices keep their numbers), then supplies the new
  `side_*` scenes that choice leads into.
- The vignettes **reuse the base's art** (`olive`, `temple_zeus`, `column`,
  `amphora`) by id, so the pack ships no art of its own and never collides.
- Effects land only on `arete`, which the base reads in no condition -- so the
  pack is balance-neutral and the `--check` analyzer folds it away cleanly.

## Historical notes

Set, like the base, around the late fifth century BC (the chariot-mad Athenian
Alkibiades is contemporary). The sacred wild-olive and the golden-sickle
crowning rite, the Nike of Paionios (dedicated by the Messenians and
Naupaktians c. 421 BC), Hippias's victor-list and self-sufficiency boast,
Gorgias's Olympic oration on Greek concord, the Sacred Truce (*ekecheiria*),
and the cult of Zeus Apomyios are all attested -- the last two in Pausanias.
