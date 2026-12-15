"""python -m scc_kit: the same as the `scc` command."""
import sys

from .cli import main

sys.exit(main())
