"""Reel Studio: one page, cards flowing downward. Start with ./run.sh (it also starts the API)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from studio_ui import page  # noqa: E402

page.run()
