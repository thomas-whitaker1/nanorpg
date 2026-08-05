# The Heavy Purse

A temptation/economy `--with` expansion for the bundled **The Olive Crown**
(`olympiad`) story, and a worked example of an expansion that leans entirely on
systems the base already tracks -- adding no new variable of consequence, only a
new payoff for an old one.

```sh
nanorpg --story olympiad --with expansions/olympiad-heavy-purse
```

## What it adds

A Corinthian fixer -- **Diphilos**, soft-handed and well-shod, who works the
edges of the Games where money is supposed not to matter -- and a new, darker
ending for the runner who lets him in.

- **Act 2, the month at Elis.** On a tavern evening Diphilos makes his pitch:
  the *other* games pay in silver and oil, and only Olympia asks a man to bleed
  for leaves, so a clever man makes his nothing pay. You may take his
  **retainer** (gain `silver`, and carry his debt), sit down to his **crooked
  dice** (lose your stake honestly, palm a weighted die of your own and win, or
  pocket your stake and leave), or drink his wine and owe him nothing. Taking
  his coin in any form forfeits the `charis` the clean refusals earn and marks
  you with his debt. Either way he promises to find you again on the last
  night -- which is exactly when the base story's fixer comes for the real
  bargain.
- **Act 4, the altars.** The base already lets a heavy purse buy a generous
  offering for `charis`. If you took the Corinthian's silver, a new option lets
  you heap *his* money on the altar of Zeus -- and it buys nothing: tainted
  coin earns the god no goodwill at all.
- **Act 5, the homecoming.** If you took the bribe and still won your crown, a
  new ending opens beneath the cheering: **a bought victory**, the false oath,
  and the bronze Zanes of Olympia waiting in your conscience.

## How it works (a new payoff for an old flag)

This pack is the temptation counterpart to *Sideshows* and *Rivals*: where those
add flavour, this one closes a loop the base story left open.

- The base sets a `took_bribe` flag in `a2_bribe` (spend two silver on the
  fixer's last-night offer) and reads it only once, at the Act 3 oath, for a
  small change of tone. This pack gives it a real **ending**: a single appended
  choice on `a5_win_branch`, gated `all: [took_bribe]`, routes a crowned cheat
  to the new `end_bought_crown`. The base's two clean-victory choices stay put
  (the overlay is append-only), so the bought ending runs *parallel* to them --
  the same shape *Rivals* uses at the crowning.
- The fixer **feeds the base's own economy** rather than inventing one. His
  retainer is `silver` (the base's var), and that silver is precisely what the
  base `a2_bribe` needs (`silver gte 2`) to set `took_bribe` -- so sponsorship
  is the rope a player can hang himself with. The dice swing the same `silver`
  by one piece either way.
- One new flag, `fixer_debt`, marks that you took Corinthian money. It is a
  **soft** mark: it colours the Act 4 altar (his silver buys no `charis`) but
  never, by itself, reaches the dark ending -- only an actual `took_bribe`
  does. Take his coin and stay clean and you simply carry the debt home.
- Each hook is grafted **append-only**: `scenes/heavy-purse.json` patches three
  base scenes (`a2_diet`, `a4_d1_offerings`, `a5_win_branch`) by appending a
  single choice apiece, and supplies the three scenes those lead into
  (`purse_corinth`, `purse_dice`, `end_bought_crown`) -- so base choice indices
  and `once` keys are never disturbed and the base stays fully playable alone.
- There is **no randomness** in the engine, so the "dice" are a deterministic
  choice, not a wager: the table is openly crooked, and the only way to win is
  to bring your own cheat. The gamble is moral, not mathematical.
- The vignettes **reuse the base's art** (`amphora`, `wreath`) by id, so the
  pack ships no art of its own and never collides.
- The economy is built to stay friendly to the `--check` analyzer. The cost of
  the fixer's money is the `fixer_debt` flag and the `charis` you *forgo* by not
  refusing -- the pack never **decrements** `charis`. That matters: `charis` is
  one of the vars the walk saturates at its top threshold *because it only ever
  rises*, and a single decrement anywhere would forfeit that fold and explode
  the state space. The temptation reads as a cost without paying for it in walk
  states.

## Historical notes

Set, like the base, in the late fifth century BC. The economic frame is
attested: Olympia (with Delphi) was a "crown" games giving only a wreath, while
the Isthmian, Nemean, and especially the Panathenaic games paid victors in
cash, amphorae of sacred oil, and other valuables -- and a successful athlete
could indeed tour the circuit as a wealthy professional. Corinth, host of the
Isthmian games, was a byword for commerce (and for sharp practice).

The bribery is attested too. The Eleians fined athletes caught bribing or
fixing contests, and from the fines cast bronze statues of Zeus -- the
**Zanes** -- set in a row along the passage into the stadium, each inscribed
with the offender's name and city as a permanent shame to all who passed on
their way to compete. One liberty of date: the first Zanes were raised in 388
BC (after the boxer Eupolos of Thessaly bribed three opponents), a generation
after this story's setting. The ending invokes them as the institution and the
dread they embody rather than as monuments the runner has literally walked
past -- the bribery, the fines, and the public shaming of cheats before all of
Greece are the older, attested core; the bronze row is their famous later form.
