"""Dev-only tooling for measuring ``nanorpg --check`` at scale.

Nothing here ships: the package lives beside ``src/``, is never imported by the
engine, and exists to generate large synthetic stories (:mod:`.storygen`), keep
a frozen reference copy of the analysis walk to prove optimisations change no
finding (:mod:`.reference_walk`), and profile the two (:mod:`.profile_walk`).
"""
