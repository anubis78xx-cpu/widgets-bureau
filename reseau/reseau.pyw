"""Desktop card of the information "reseau" (see widgets/infos.py for what it shows).
In Widgets Bureau, the card can be placed on the desktop or as a page of the top bubble."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import infos  # noqa: E402
from carte import Carte  # noqa: E402


class Reseau(Carte):
    W = 300
    DEFAULT_POS = (790, 24)
    SOURCE = infos.Reseau


if __name__ == "__main__":
    Reseau().run()
