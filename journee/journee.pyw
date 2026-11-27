"""Desktop card of the information "journee" (see widgets/infos.py for what it shows).
In Widgets Bureau, the card can be placed on the desktop or as a page of the top bubble."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import infos  # noqa: E402
from carte import Carte  # noqa: E402


class Journee(Carte):
    MAX_ROWS = 8
    DEFAULT_POS = (450, 24)
    SOURCE = infos.Journee


if __name__ == "__main__":
    Journee().run()
