"""Typed input shapes for the write tools, mirroring the scene JSON exactly.

These ``TypedDict``\\ s exist for the JSON Schema the SDK derives from them: a
model filling in ``write_scene`` sees every field of a choice, a condition and
an effect, with a description and -- for operators -- an enum, instead of a
free-form object it must remember the shape of. Because they *are* the file
format (the same keys, ``"if"`` included), what a model passes in is handed to
the engine's own parser unchanged, and what ``read_scene`` returns can be
passed straight back.

The engine stays the authority: these shapes only guide; ``Scene.from_dict``
still decides, and its author-facing messages are what a mistake returns.
"""

from __future__ import annotations

from typing import Annotated, Literal, Required

from pydantic import ConfigDict, Field, with_config

# Not typing's: pydantic, which installs this one, refuses that before 3.12.
from typing_extensions import TypedDict

__all__ = [
    "ChoiceInput",
    "ConditionInput",
    "CountInput",
    "EffectInput",
    "InitialInput",
    "ItemsChange",
    "ParagraphInput",
    "SceneInput",
    "TermCaseInput",
    "TermInput",
]

#: A number in a condition or effect. ``int`` first so an integer stays one.
Number = int | float

CompareOp = Literal["eq", "ne", "lt", "lte", "gt", "gte"]
VarOpName = Literal["inc", "set"]


@with_config(ConfigDict(extra="forbid"))
class CountInput(TypedDict, total=False):
    """Count set flags plus held items among those named, and compare the total.

    Give flags and/or items, and at least one comparison, e.g.
    {"flags": ["clue_a", "clue_b", "clue_c"], "gte": 2} for "2 of these 3".
    """

    flags: Annotated[list[str], Field(description="Flags to count when set.")]
    items: Annotated[list[str], Field(description="Items to count when held.")]
    eq: Annotated[Number, Field(description="Total equals this.")]
    ne: Annotated[Number, Field(description="Total is not this.")]
    lt: Annotated[Number, Field(description="Total is less than this.")]
    lte: Annotated[Number, Field(description="Total is at most this.")]
    gt: Annotated[Number, Field(description="Total is more than this.")]
    gte: Annotated[Number, Field(description="Total is at least this.")]


@with_config(ConfigDict(extra="forbid"))
class ConditionInput(TypedDict, total=False):
    """When a choice is offered. Every key given must hold (AND)."""

    all: Annotated[list[str], Field(description="Every one of these flags is set.")]
    any: Annotated[list[str], Field(description="At least one of these flags is set.")]
    none: Annotated[list[str], Field(description="None of these flags is set.")]
    items: Annotated[
        list[str], Field(description="The inventory holds every one of these items.")
    ]
    vars: Annotated[
        dict[str, dict[CompareOp, Number]],
        Field(
            description=(
                'Number checks, e.g. {"gold": {"gte": 10}}. A var never set reads as 0.'
            )
        ),
    ]
    count: Annotated[
        CountInput,
        Field(
            description=(
                "How many of some flags/items, e.g. at least 2 of 3. Like every "
                'key here it must hold too: {"vars": {"patience": {"gt": 0}}, '
                '"count": {...}} needs both.'
            )
        ),
    ]


@with_config(ConfigDict(extra="forbid"))
class ItemsChange(TypedDict, total=False):
    """Inventory changes. The inventory holds distinct items (no counts)."""

    add: Annotated[list[str], Field(description="Items to add.")]
    remove: Annotated[list[str], Field(description="Items to remove.")]


@with_config(ConfigDict(extra="forbid"))
class EffectInput(TypedDict, total=False):
    """State changes applied when the choice is taken, before moving on."""

    flags: Annotated[
        dict[str, bool],
        Field(description='Set (true) or clear (false) flags, e.g. {"met": true}.'),
    ]
    items: Annotated[ItemsChange, Field(description="Add or remove items.")]
    vars: Annotated[
        dict[str, dict[VarOpName, Number]],
        Field(
            description=(
                'Change numbers: {"gold": {"inc": -5}} adds, '
                '{"score": {"set": 10}} assigns.'
            )
        ),
    ]


@with_config(ConfigDict(extra="forbid"))
class InitialInput(TypedDict, total=False):
    """What the player starts with. Anything not listed starts unset (var 0)."""

    flags: Annotated[list[str], Field(description="Flags set from the start.")]
    items: Annotated[list[str], Field(description="Items held from the start.")]
    vars: Annotated[
        dict[str, Number],
        Field(description='Starting values, e.g. {"gold": 5, "patience": 3}.'),
    ]


@with_config(ConfigDict(extra="forbid"))
class GroupInput(TypedDict, total=False):
    """An exclusive group: at most one of its flags and items is ever set."""

    flags: Annotated[list[str], Field(description="Flags in the group.")]
    items: Annotated[list[str], Field(description="Items in the group.")]
    exactly_one: Annotated[
        bool,
        Field(
            description=(
                "If true, exactly one member is set at all times, so the "
                "starting state must set one. Default false: at most one."
            )
        ),
    ]


@with_config(ConfigDict(extra="forbid"))
class ReadsInput(TypedDict, total=False):
    """The keys whose value on arrival can change what happens in a region."""

    flags: Annotated[list[str], Field(description="Flags the region reads.")]
    items: Annotated[list[str], Field(description="Items the region reads.")]
    vars: Annotated[list[str], Field(description="Vars the region reads.")]


@with_config(ConfigDict(extra="forbid"))
class RegionInput(TypedDict, total=False):
    """Marks this scene as the entry of a region, for a 'regions'-mode check.

    The region is this scene plus every scene reachable from it without
    passing an exit. The check proves it cannot strand the player, starting
    from every arrival state its reads allow.
    """

    exits: Annotated[
        list[str],
        Field(
            description=(
                "Scene ids where the region ends (they are not part of it), "
                "e.g. the hub it returns to. Omit to run to its endings."
            )
        ),
    ]
    reads: Annotated[
        ReadsInput,
        Field(
            description=(
                "Every flag, item and var whose value on arrival matters "
                "inside. check_story names any you missed, with the exact "
                "value to paste."
            )
        ),
    ]
    row: Annotated[
        str,
        Field(
            description=(
                "Optional contract row: regions that together make one planned "
                "piece (a venue's beats) share a row named after its first "
                "region, and are checked against the skeleton's stub of that "
                "name as one. Omit for a region that is a row of its own."
            )
        ),
    ]
    assume: Annotated[
        ConditionInput,
        Field(
            description=(
                "What is always true on arrival, in the 'if' shape, e.g. "
                '{"none": ["venue_shut"]}. Every choice leading in must '
                "guarantee it; the check proves that."
            )
        ),
    ]


#: One choice. Built with the functional syntax because its condition key is
#: ``if`` -- a Python keyword -- and the file format spells it that way.
ChoiceInput = TypedDict(
    "ChoiceInput",
    {
        "label": Required[
            Annotated[str, Field(description="Text shown for the choice.")]
        ],
        "goto": Required[
            Annotated[
                str,
                Field(
                    description=(
                        "Id of the scene this choice leads to. Its own id "
                        "re-shows this scene. It may be a scene you have not "
                        "written yet."
                    )
                ),
            ]
        ],
        "if": Annotated[
            ConditionInput,
            Field(
                description=(
                    "Only offer this choice when the condition holds. With the "
                    "'locked' addon, a failing 'if' can be teased."
                )
            ),
        ],
        "when": Annotated[
            ConditionInput,
            Field(
                description=(
                    "A second condition, same shape as 'if', that always hides "
                    "the choice while it fails -- never teased. Use it for when "
                    "a choice exists at all (a time window), and 'if' for what "
                    "the player must earn."
                )
            ),
        ],
        "effect": Annotated[
            EffectInput, Field(description="State to change when taken.")
        ],
        "once": Annotated[
            bool, Field(description="If true, the choice vanishes once taken.")
        ],
        "locked": Annotated[
            str,
            Field(
                description=(
                    "Hint shown (dimmed) while 'if' fails, instead of hiding "
                    "the choice (never while 'when' fails). Needs the 'locked' "
                    "addon: set_story_info(addons=['locked'])."
                )
            ),
        ],
    },
    total=False,
)
# The functional syntax takes no decorator; this is what @with_config does.
with_config(ConfigDict(extra="forbid"))(ChoiceInput)

#: One conditional paragraph of a scene. Functional syntax for ``if`` again.
ParagraphInput = TypedDict(
    "ParagraphInput",
    {
        "if": Required[
            Annotated[
                ConditionInput,
                Field(description="Show this paragraph only while this holds."),
            ]
        ],
        "text": Required[
            Annotated[
                str,
                Field(
                    description=(
                        "The paragraph, shown after the scene text (and any "
                        "earlier paragraph that shows)."
                    )
                ),
            ]
        ],
    },
)
with_config(ConfigDict(extra="forbid"))(ParagraphInput)

#: One case of a term: its text while its condition holds.
TermCaseInput = TypedDict(
    "TermCaseInput",
    {
        "if": Required[
            Annotated[
                ConditionInput,
                Field(description="This case applies while this holds."),
            ]
        ],
        "text": Required[
            Annotated[
                str, Field(description="What {name} reads as in this case. No braces.")
            ]
        ],
    },
)
with_config(ConfigDict(extra="forbid"))(TermCaseInput)

#: A term: ``else`` is a Python keyword too, hence the functional syntax.
TermInput = TypedDict(
    "TermInput",
    {
        "cases": Annotated[
            list[TermCaseInput],
            Field(
                description=(
                    "Checked in order; the first whose 'if' holds gives the "
                    "text. Put the most specific case first."
                )
            ),
        ],
        "else": Required[
            Annotated[
                str,
                Field(description="The text when no case holds. No braces."),
            ]
        ],
    },
    total=False,
)
with_config(ConfigDict(extra="forbid"))(TermInput)


@with_config(ConfigDict(extra="forbid"))
class SceneInput(TypedDict, total=False):
    """One scene of a write_scenes batch: write_scene's arguments, as an object."""

    scene_id: Required[
        Annotated[
            str,
            Field(description="Id of the scene to create or replace, e.g. 'e2_yard'."),
        ]
    ]
    text: Required[
        Annotated[
            str,
            Field(description="What the player reads in this scene (printable ASCII)."),
        ]
    ]
    choices: Annotated[
        list[ChoiceInput],
        Field(
            description=(
                "The choices offered, in order. Omit (and omit labels) for an ending."
            )
        ),
    ]
    labels: Annotated[
        list[str],
        Field(
            description=(
                "Instead of choices: keep the scene's current choices (goto, "
                "if, when, effect, once, locked) and give them these labels, "
                "one per choice in order. Paragraphs and art are not kept: "
                "pass them again."
            )
        ),
    ]
    paragraphs: Annotated[
        list[ParagraphInput],
        Field(description="Optional paragraphs shown while their 'if' holds."),
    ]
    art: Annotated[str, Field(description="Optional art id shown above the text.")]
    file: Annotated[
        str,
        Field(
            description=(
                "New scenes only: the scene file to put it in, e.g. 'act2'. "
                "Usually omit it."
            )
        ),
    ]
    region: Annotated[
        RegionInput,
        Field(
            description=(
                "Only to declare or change a region on this scene. Omitted, a "
                "region the scene already has is kept."
            )
        ),
    ]
    remove_region: Annotated[
        bool, Field(description="True to drop the region this scene declares.")
    ]
