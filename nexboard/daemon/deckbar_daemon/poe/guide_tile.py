"""Die eine Guide-Kachel der Leiste, die sich die Leveling-Guides der Spiele teilen.

Sie gehört dem Spiel, das läuft; danach bleibt es dabei, bis ein anderes läuft oder sein Modul ausgeht.
"""
from __future__ import annotations

from typing import Any

from ..state import State


class GuideTile:
    def __init__(self, state: State) -> None:
        self.state = state
        self.owner: str | None = None  # Modul-ID
        self._contents: dict[str, dict[str, Any]] = {}  # letzter Inhalt je eingeschaltetem Modul

    def show(self, module: str, content: dict[str, Any], playing: bool) -> None:
        self._contents[module] = content
        if playing or self.owner is None:
            self.owner = module
        self._update()

    def drop(self, module: str) -> None:
        """Modul ist aus: die Kachel geht an den anderen Guide, falls es einen gibt."""
        self._contents.pop(module, None)
        if self.owner == module:
            self.owner = next(iter(self._contents), None)
        self._update()

    def _update(self) -> None:
        self.state.update(guide=self._contents.get(self.owner) if self.owner else None)
