"""nanorpg: a lean, terminal-based choose-your-own-adventure engine.

The engine is stdlib-only and content-agnostic: it loads a story directory
(``meta.json`` + ``scenes/*.json`` + ``art/*.txt``) and runs a render/input
loop. Swapping stories means swapping the content directory, not the code.
"""

__version__ = "1.1.0"
