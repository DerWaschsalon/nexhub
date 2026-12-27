"""Stammdaten des Guides aus Exile-UI: Zonen je Akt, Gems mit ihren Quests, Quests mit Akt und NPC.

Je Spiel ein Ordner (data/poe1, data/poe2) mit denselben Dateien; gems.json gibt es nur für PoE 1, weil nur
dort Quest-Belohnungen vom Build abhängen. Die Symbole (data/icons) teilen sich beide.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

DATA_DIR = Path(str(resources.files("deckbar_daemon.poe.leveling").joinpath("data")))
FALLEN_FROM_GRACE = "fallen from grace"  # Lilly verkauft ab Akt 6 jedes Gem: das Original hängt das an jedes an
NOT_A_GEM = ("flask", "quest", "comment")
POE2_ACT = re.compile(r"g(\d)_")  # Zonen von PoE 2 tragen den Akt im Namen („g3_2_1“)


@dataclass
class Area:
    name: str
    act: int  # ab 1; der letzte ist der Epilog
    map_name: str = ""  # Name auf der Wegpunktkarte, wenn er anders lautet
    recommendation: str = ""  # nur PoE 2: empfohlene Stufe beim Betreten und Verlassen („2 | 4“)


@dataclass
class LevelingData:
    acts: int = 0  # mit Epilog
    areas: dict[str, Area] = field(default_factory=dict)
    gems: dict[str, dict[str, Any]] = field(default_factory=dict)
    quests: dict[str, dict[str, Any]] = field(default_factory=dict)  # Quest → {act, npc}

    def act_of(self, area_id: str) -> int:
        area = self.areas.get(area_id.lower())
        if area:
            return area.act
        numbered = POE2_ACT.match(area_id.lower())  # Nebenzone, die nicht in der Liste steht
        return int(numbered.group(1)) if numbered else 0

    def act_name(self, act: int) -> str:
        if not act:
            return ""
        return "Epilog" if act == self.acts else f"A{act}"

    def gem(self, name: str) -> dict[str, Any]:
        return self.gems.get(name) or {}


def _read(game: str, name: str) -> Any:
    return json.loads((DATA_DIR / game / name).read_text(encoding="utf-8"))


def _areas(acts: list[list[dict[str, Any]]]) -> dict[str, Area]:
    out: dict[str, Area] = {}
    for act, areas in enumerate(acts, start=1):
        for area in areas:
            # erster Treffer gilt wie im Original: Labyrinth_Airlock steht in Akt 3, 4, 7 und 10 und zählt als Akt 3
            out.setdefault(area["id"].lower(), Area(
                area["name"], act, area.get("map_name", ""), area.get("recommendation", "")))
    return out


def _gems(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    gems = {name: obj for name, obj in raw.items()
            if isinstance(obj, dict) and not name.startswith("_") and name != "renamed"}
    for name, obj in gems.items():
        if not any(word in name for word in NOT_A_GEM):
            obj.setdefault("quests", {})[FALLEN_FROM_GRACE] = {"vendor": []}
    return gems


@cache
def load(game: str) -> LevelingData:
    """Einmal je Prozess und Spiel laden (die Dateien ändern sich nur mit einem Update)."""
    acts = _read(game, "areas.json")
    gems = _read(game, "gems.json") if (DATA_DIR / game / "gems.json").is_file() else {}
    return LevelingData(len(acts), _areas(acts), _gems(gems), gems.get("_quests", {}))


def default_guide(game: str) -> list[Any]:
    """Der mitgelieferte Guide als eine Liste von Seiten (alle Akte hintereinander)."""
    return [page for act in _read(game, "default-guide.json") for page in act]


def layouts(game: str) -> dict[str, Path]:
    """Layout-Bilder unter ihrem Namen im Guide („opposite corners1“)."""
    return {file.stem.replace("_", " "): file for file in sorted((DATA_DIR / game / "hints").glob("*.jpg"))}
