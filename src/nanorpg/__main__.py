"""Enable ``python -m nanorpg`` to launch the same entry point as the script."""

from nanorpg.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
