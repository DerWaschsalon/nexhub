"""Was die beiden Spiele im Guide unterscheidet; alles andere (Daten je Ordner, Regeln) ist gemeinsam."""
from __future__ import annotations

from dataclasses import dataclass

from ..games import POE1, POE2, PoeGame
from .experience import POE1_XP, POE2_XP, XpRules
from .settings import LevelingSettings, Poe1LevelingSettings


@dataclass(frozen=True)
class Edition:
    game: PoeGame
    start_area: str  # wer hier aufsteigt, ist ein neuer eigener Charakter (Autotrack im Original)
    xp: XpRules
    settings: type[LevelingSettings]


POE1_LEVELING = Edition(POE1, "1_1_1", POE1_XP, Poe1LevelingSettings)
POE2_LEVELING = Edition(POE2, "g1_1", POE2_XP, LevelingSettings)
