# nanorpg

Choose-your-own-adventure games you play in a terminal. Each scene is a picture
drawn in text, a few lines of story and a numbered list of things you could do
about it. You type a number, and live with it.

![A terminal window running Oath and Ivory: the king's palace drawn in ASCII, a paragraph of story about the winter at court, and five numbered choices](docs/images/oath-and-ivory.png)

Three full stories come with it. When you have finished those, you can [write your own](#make-your-own-story) without writing any code.

## The stories

### Oath and Ivory

Your father has died owing the crown forty days' service and a horse he never
delivered. You are eighteen, his land is yours, and a summons calls you to the
hot-spring capital to kneel and swear, with your hands between the king's.

What follows is a whole life: forty-two years at the side of King Carlomar while
he builds an empire out of counts, monks and wagons. You can rise by the sword,
the court, the altar, the pen, the purse or the shadow, and end as a margrave, a
bishop or a chancellor. You can also fall, flee, go east
with a merchant, or go home and mend the mill. People remember what you did to
them, some of them for decades.

The realm is invented, but it is a close echo of Charlemagne's, wars and forced
baptisms included. Think PG-13. This is the big one: 933 scenes, 44 endings, and
an hour or two for a single life.

### The Olive Crown

You are the fastest thing in a small valley in Arcadia, and the Games have been
called at Olympia. You have trained ten months for one morning. First there are
six days of road to walk, with a sacred truce to keep, and judges at the end of
it who may send you home before you ever reach the sand.

Choose your contest (the sprint, the fighting events or the pentathlon), then
see whether you come home crowned, disgraced, or simply changed. 76 scenes and
7 endings.

### The Closed Room

Philadelphia, May 1787. The windows are shut, there are sentries on the doors,
and everyone inside has sworn to say nothing about it. You are James Madison's
clerk, with a stool behind his chair and a copybook to guard as you would your
own name.

You will watch the Constitution get made, bargain by bargain, including the
bargains over slavery, and there is a friendly newspaperman who would love to
hear about any of it. What you believe by the end of the summer is up to you.
91 scenes and 6 endings.

## Play

You need [Python](https://www.python.org/downloads/) 3.11 or newer, and nothing
else. On Windows, tick "Add python.exe to PATH" when you install it.

Open a terminal (**Terminal** on Windows and on a Mac), then paste this to
install nanorpg:

```sh
python -m pip install https://github.com/thomas-whitaker1/nanorpg/releases/download/v1.1.0/nanorpg-1.1.0-py3-none-any.whl
```

and this to play:

```sh
python -m nanorpg
```

Pick a story from the menu and you are in. On a Mac or Linux, type `python3`
wherever this page says `python`. If Linux refuses the install because Python is
"externally managed", use `pipx install` with the same address, and play with
`nanorpg`.

Type the number of a choice and press Enter. These words work too:

| Type | To |
| --- | --- |
| `save`, `load` | Keep your place, and come back to it. The save is a file in the folder you are playing from. |
| `inventory` | See what you are carrying. |
| `back` | Take back your last choice, in stories that allow it. |
| `reset` | Start over. |
| `help` | See every command the story has. |
| `quit` | Leave. |

*The Olive Crown* also has three [expansion packs](expansions), which add a
rival, a crooked fixer and some detours. Download this repository to use them:

```sh
python -m nanorpg --story olympiad --with expansions/olympiad-rivals
```

## Make your own story

A story is a folder of plain text files, and there is no code in it. This writes
a small one that already plays:

```sh
python -m nanorpg --new mystory
python -m nanorpg --story mystory
```

Open the files, change the words, and play it again. When it grows, `--check`
goes looking for the mistakes that are hard to find by playing: places where the
player gets stuck, choices nobody can ever take, endings nobody can reach. It
does that for all 933 scenes of *Oath and Ivory* in a few seconds.

- **[The story format](docs/STORY_FORMAT.md)** is the reference: everything a
  story can do, and every command-line option.
- **[Writing for nanorpg](docs/AUTHORING.md)** is the craft guide: how to branch
  without drowning, and how to write an ending worth reaching.
- **[Writing with an agent](docs/MCP.md)** sets up the MCP server, so that Claude
  or another agent can write, check and playtest a story with you.

## For developers

The engine is standard-library Python with no dependencies (a test fails if one
appears), it prints only plain ASCII, and it knows nothing about any particular
story. It honors [`NO_COLOR`](https://no-color.org/).

```sh
pip install -e ".[dev]"      # includes the MCP extra
ruff check                   # lint
ruff format --check          # formatting
mypy src                     # type checking (strict)
coverage run -m pytest && coverage report   # tests + 100% coverage gate
```

[CLAUDE.md](CLAUDE.md) describes the architecture and the rules the code keeps.

## License

MIT -- see [LICENSE](LICENSE). Use it for anything, commercial included; just
keep the copyright notice.
