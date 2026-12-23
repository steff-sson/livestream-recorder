"""Eigene Test-DB, bevor irgendein Modul "models" importiert (liest den Pfad beim Import).

Sonst träfe der App-Start in den Tests data/livestream.db und würde dort laufende Aufnahmen
als unterbrochen markieren.
"""

import os
from pathlib import Path

_db = Path(os.environ.get("SMOKE_DB_PATH") or "~/tmp/livestream-recorder-smoke/smoke.db").expanduser().resolve()
_db.parent.mkdir(parents=True, exist_ok=True)
os.environ["SMOKE_DB_PATH"] = os.environ["LIVESTREAM_DB_PATH"] = str(_db)
