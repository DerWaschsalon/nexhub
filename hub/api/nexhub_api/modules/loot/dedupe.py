"""Doppelte Uploads erkennen: mehrere Spieler laden denselben Kill hoch. Rein, ohne Datenbank.

Derselbe Kill: gleicher Boss (`mob`), gleiche Dungeon-ID, Kampfende (start_ms + duration_ms) höchstens 30 s
auseinander und mindestens ein gemeinsamer Spielername. Die Gleichheit gilt über Ketten (A~B, B~C: ein Kill),
und zwei Kämpfe desselben Uploads sind nie derselbe Kill. Je Kill zählt der Upload mit den meisten Drops;
bei Gleichstand der, dessen Aufnahme Drops meldet, dann der mit der kleineren Run-ID.
"""
from __future__ import annotations

from dataclasses import dataclass, field

WINDOW_MS = 30_000


@dataclass
class RunRow:
    run_id: int
    dungeon_id: int
    dungeon: str
    difficulty: str | None
    summary: dict


@dataclass
class KillRow:
    run_id: int
    dungeon_id: int
    mob: int
    name: str
    end_ms: int
    players: frozenset[str]
    drops_tracked: bool
    loot_tracked: bool
    party: int  # Spieler der Aufnahme (summary["players"]), jeder würfelt seine Drops selbst
    loot: list[dict] = field(default_factory=list)
    drops: list[dict] = field(default_factory=list)


def kills_of(run: RunRow) -> list[KillRow]:
    out = []
    for b in run.summary.get("bosses") or []:
        if not b.get("killed"):
            continue
        players = frozenset(p["name"] for p in b.get("players") or [])
        out.append(KillRow(
            run_id=run.run_id, dungeon_id=run.dungeon_id, mob=b["mob"], name=b["name"],
            end_ms=b["start_ms"] + b["duration_ms"],
            players=players,
            drops_tracked=bool(run.summary.get("drops_tracked")), loot_tracked=bool(run.summary.get("loot_tracked")),
            party=len(run.summary.get("players") or []) or len(players),
            loot=b.get("loot") or [], drops=b.get("drops") or []))
    return out


def same_kill(a: KillRow, b: KillRow) -> bool:
    return (a.run_id != b.run_id and a.mob == b.mob and a.dungeon_id == b.dungeon_id
            and abs(a.end_ms - b.end_ms) <= WINDOW_MS and bool(a.players & b.players))


def unique_kills(runs: list[RunRow]) -> list[KillRow]:
    """Alle besiegten Bosse der Runs, jeder echte Kill einmal (der Upload mit den meisten Drops)."""
    kills = [k for run in runs for k in kills_of(run)]
    parent = list(range(len(kills)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(kills):
        for j in range(i + 1, len(kills)):
            if same_kill(a, kills[j]):
                parent[find(i)] = find(j)
    groups: dict[int, list[KillRow]] = {}
    for i, k in enumerate(kills):
        groups.setdefault(find(i), []).append(k)
    best = [min(g, key=lambda k: (-len(k.drops), not k.drops_tracked, k.run_id)) for g in groups.values()]
    return sorted(best, key=lambda k: (k.end_ms, k.run_id))
