"""XP-Abzug nach Stufenabstand zwischen Charakter und Zone (Leveltracker_Experience, Formel aus dem Wiki).

Innerhalb der „sicheren Zone“ (3 + Stufe/16 Stufen um die eigene) gibt es volle XP, darüber hinaus
sinkt sie steil. Ab Stufe 95 kommt bei PoE 1 ein fester Abzug dazu. Bei PoE 2 gibt es nach unten keine
sichere Zone: jede Stufe über der Zone kostet XP, dafür fällt der Abzug flacher aus.
"""
from __future__ import annotations

from dataclasses import dataclass

HIGH_LEVEL_PENALTY = {95: 1.069518717, 96: 1.129943503, 97: 1.2300123, 98: 1.393728223, 99: 1.666666667}
MIN_MULTIPLIER = 0.01
MAP_LEVEL_START = 70  # ab hier ist die Monsterstufe nicht mehr die „effektive“ Stufe der Zone


@dataclass(frozen=True)
class XpRules:
    exponent: float
    safe_below: bool  # gilt die sichere Zone auch für Zonen unter der eigenen Stufe?
    endgame: bool  # effektive Zonenstufe ab 71 und Abzug ab Stufe 95


POE1_XP = XpRules(exponent=1.5, safe_below=True, endgame=True)
POE2_XP = XpRules(exponent=1.3, safe_below=False, endgame=False)  # Formel für das Endgame ist nicht bekannt


@dataclass(frozen=True)
class Experience:
    percent: float  # XP in % der vollen XP
    low: int  # sichere Zone: niedrigste …
    high: int  # … und höchste Zonenstufe ohne Abzug
    beyond: int = 0  # so viele Stufen liegt die Zone über (+) bzw. unter (−) der sicheren Zone

    def text(self) -> str:
        """Wie im Original: ganze Prozent, dahinter die Stufen außerhalb der sicheren Zone („71 % (+2)“)."""
        return f"{self.percent:.0f} %" + (f" ({self.beyond:+d})" if self.beyond else "")


def effective_area_level(area_level: int) -> float:
    if area_level <= MAP_LEVEL_START:
        return area_level
    return -0.03 * area_level ** 2 + 5.17 * area_level - 144.9


def experience(level: int, area_level: int, in_town: bool = False, rules: XpRules = POE1_XP) -> Experience:
    """In Stadt und Versteck zählt die eigene Stufe (dort gibt es nichts zu holen)."""
    safe = int(3 + level / 16)
    safe_below = safe if rules.safe_below else 0
    low, high = max(level - safe_below, 1), level + safe
    if in_town:
        return Experience(100.0, low, high)
    area = effective_area_level(area_level) if rules.endgame else area_level
    beyond = round(area - (high if area > level else level - safe_below)) if not low <= area <= high else 0
    difference = max(abs(level - area) - (safe if area > level else safe_below), 0) ** 2.5
    multiplier = ((level + 5) / (level + 5 + difference)) ** rules.exponent
    if rules.endgame and level > 94:
        multiplier *= 1 / (1 + 0.1 * (level - 94)) / HIGH_LEVEL_PENALTY.get(level, 1)
    return Experience(max(multiplier, MIN_MULTIPLIER) * 100, low, high, beyond)
