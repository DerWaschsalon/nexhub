"""Auswertung eines NexLogs: Zusammenfassung für Run-Liste und Run-Seite (`summarize`, beim
Hochladen gespeichert) und Details eines Kampfes (`fight_detail`, beim Aufruf aus der Datei)."""
from __future__ import annotations

from nexproto import JOB_CLASSES, NexLog, player_name
from nexproto.nexlog import A2Fight

# So viel der Boss-HP muss weg sein, damit ein Kampf als Sieg zählt (wie im Daemon, runs.py)
KILL_RATIO = 0.97


BUCKET_MS = 1000  # Auflösung der DPS-Kurve
MAX_CASTS = 5_000  # Zeitpunkte je Fähigkeit, Schutz gegen riesige Weltboss-Kämpfe
MAX_BUFFS = 3_000  # Buff-Spuren je Kampf


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _ints(values: object, limit: int) -> list[int]:
    """Liste aus der Kampfdatei als ganze Zahlen; Unbrauchbares fällt weg."""
    if not isinstance(values, list):
        return []
    return [int(v) for v in values[:limit] if isinstance(v, (int, float)) and not isinstance(v, bool)]


def _segments(segs: object) -> list[list[int]]:
    """Buff-Abschnitte „start,ende,stapel,wie;…“ (A2Tools, fight_buffs.rs) als [[start, ende, stapel, wie]].

    Zeiten in ms seit Kampfbeginn, vor dem Pull negativ. `wie`: wodurch der Abschnitt endete
    (0 = Stapel geändert, 10 = am Kampfende noch aktiv, …). Kaputte Teile fallen weg."""
    out = []
    for part in segs.split(";") if isinstance(segs, str) else []:
        try:
            start, end, stacks, how = (int(float(x)) for x in part.split(","))
        except ValueError:
            continue
        if end >= start:
            out.append([start, end, stacks, how])
    return out


def _dps(damage: int, ms: int) -> int:
    return round(damage * 1000 / ms) if ms > 0 else 0


def summarize(log: NexLog) -> dict:
    """Bosse mit Dauer, Sieg und Schaden je Spieler, dazu die Summe über den Run.

    {"fight_ms": …, "players": [{name, cls, damage, dps}], "loot_tracked": …,
     "bosses": [{fight, name, mob, start_ms, duration_ms, killed, players: [...], loot: [{item_id, count}]}]}

    `loot_tracked`: Die Aufnahme hat Würfel-Beute gemeldet (NexLog.loot ist eine Liste); nur solche Runs
    zählen für Dropraten (loot.py).
    """
    bosses, totals = [], {}
    fight_ms = 0
    for f in log.fights:
        names = {a.actorId: (player_name(log, a), JOB_CLASSES.get(a.jobId)) for a in f.actors}
        damage: dict[int, int] = {}
        for skill in f.details.get("skills") or []:
            damage[skill["actorId"]] = damage.get(skill["actorId"], 0) + max(0, int(skill.get("dmg") or 0))
        players = sorted(
            ({"name": names.get(actor, (f"#{actor}", None))[0], "cls": names.get(actor, (None, None))[1],
              "damage": dmg, "dps": _dps(dmg, f.durationMs)} for actor, dmg in damage.items() if dmg),
            key=lambda p: -p["damage"])
        max_hp = int(f.details.get("maxHp") or 0)
        dealt = int(f.details.get("totalTargetDamage") or (f.model_extra or {}).get("totalDamage") or 0)
        bosses.append({"fight": f.id, "name": f.bossName, "mob": f.mobCode, "start_ms": f.startTimeMs,
                       "duration_ms": f.durationMs, "killed": max_hp > 0 and dealt >= max_hp * KILL_RATIO,
                       "players": players, "loot": [], "drops": []})
        fight_ms += f.durationMs
        for p in players:
            t = totals.setdefault((p["name"], p["cls"]), {"name": p["name"], "cls": p["cls"], "damage": 0})
            t["damage"] += p["damage"]
    players = sorted(totals.values(), key=lambda p: -p["damage"])
    for p in players:
        p["dps"] = _dps(p["damage"], fight_ms)
    _assign_loot(log, bosses)
    _assign_drops(log, bosses)
    return {"fight_ms": fight_ms, "players": players, "bosses": bosses, "loot_tracked": log.loot is not None,
            "drops_tracked": log.drops is not None}


LOOT_CLOCK_MS = 2000  # Würfel-Ereignis und Kampfende kommen aus zwei Uhren


def _assign_loot(log: NexLog, bosses: list[dict]) -> None:
    """Jede Würfel-Beute zum zuletzt besiegten Boss davor. Beute ohne Boss davor (von Gegnern auf dem Weg)
    gehört zu keinem und fällt weg."""
    kills = sorted((b for b in bosses if b["killed"]), key=lambda b: b["start_ms"] + b["duration_ms"])
    for drop in log.loot or []:
        before = [b for b in kills if b["start_ms"] + b["duration_ms"] <= drop.t_ms + LOOT_CLOCK_MS]
        if before:
            before[-1]["loot"].append({"item_id": drop.item_id, "count": drop.count})


DROP_GRACE_MS = 60_000  # persönliche Drops fallen kurz nach dem Kill, wenn die Leiche geplündert wird


def _assign_drops(log: NexLog, bosses: list[dict]) -> None:
    """Jeden persönlichen Drop dem besiegten Boss mit gleicher Monster-ID zuordnen, in dessen Kampffenster
    (Beginn bis Ende plus DROP_GRACE_MS, beidseitig LOOT_CLOCK_MS Uhrenspiel) er fällt. Sonst fällt er weg."""
    for drop in log.drops or []:
        for b in bosses:
            start, end = b["start_ms"], b["start_ms"] + b["duration_ms"]
            if (b["killed"] and b["mob"] == drop.mob
                    and start - LOOT_CLOCK_MS <= drop.t_ms <= end + DROP_GRACE_MS + LOOT_CLOCK_MS):
                b["drops"].append({"item_id": drop.item_id, "count": drop.count, "owner": drop.owner})
                break


def _rate(part: int, total: int) -> float:
    return round(part * 100 / total, 1) if total else 0.0


CAUSE_WINDOW_MS = 3000  # Radar und Meter sehen denselben Tod mit leicht verschiedenen Uhren


def _with_cause(log: NexLog, fight: A2Fight, death: dict) -> dict:
    """Ursache aus log.deaths (Radar) dazu: gleicher Name, Zeit innerhalb CAUSE_WINDOW_MS."""
    at = fight.startTimeMs + death["t_ms"]
    match = min((d for d in log.deaths if d.name == death["name"] and abs(d.t_ms - at) <= CAUSE_WINDOW_MS),
                key=lambda d: abs(d.t_ms - at), default=None)
    return {**death, "skill": match.skill if match else None, "warning": match.warning if match else None,
            "lead_ms": match.lead_ms if match else None}


def fight_detail(log: NexLog, fight: A2Fight) -> dict:
    """Ein Kampf im Detail:

    {fight, name, mob, duration_ms, killed, max_hp,
     players: [{actor, name, cls, damage, dps, skills: [{code, name, dot, damage, share, hits,
               crit, back, perfect, double, parry,              Quoten in Prozent der Treffer
               min, max, avg, multi_hits, multi_damage,         Schaden je Treffer, Mehrfachtreffer
               specs, casts}]}],                                aktive Spezialisierungen (1–5), Zeitpunkte in ms
     buffs: [{actor, by, id, up, segments: [[start, ende, stapel, wie]]}],  auf Spielern und dem Boss
     timeline: {bucket_ms, players: [{actor, damage: [je Sekunde]}]} oder None ohne Einzeltreffer,
     deaths: [{name, t_ms, revived_ms, skill, warning, lead_ms}]}    Ursache vom Radar, sonst None
    """
    names = {a.actorId: (player_name(log, a), JOB_CLASSES.get(a.jobId)) for a in fight.actors}
    skills: dict[int, list[dict]] = {}
    for s in fight.details.get("skills") or []:
        dmg, hits = max(0, int(s.get("dmg") or 0)), int(s.get("time") or 0)
        skills.setdefault(s["actorId"], []).append({
            "code": s.get("code"), "name": s.get("name") or f"#{s.get('code')}", "dot": bool(s.get("isDot")),
            "damage": dmg, "hits": hits, "crit": _rate(int(s.get("crit") or 0), hits),
            "back": _rate(int(s.get("back") or 0), hits), "perfect": _rate(int(s.get("perfect") or 0), hits),
            "double": _rate(int(s.get("double") or 0), hits), "parry": _rate(int(s.get("parry") or 0), hits),
            "min": int(s.get("minDmg") or 0), "max": int(s.get("maxDmg") or 0),
            "avg": round(dmg / hits) if hits else 0,
            "multi_hits": int(s.get("multiHitCount") or 0), "multi_damage": int(s.get("multiHitDamage") or 0),
            "specs": [i + 1 for i, on in enumerate(_list(s.get("specs"))[:5]) if on is True],
            "casts": sorted(_ints(s.get("hitTimestamps"), MAX_CASTS))})
    players = []
    for actor, rows in skills.items():
        total = sum(r["damage"] for r in rows)
        if not total:
            continue
        for r in rows:
            r["share"] = _rate(r["damage"], total)
        name, cls = names.get(actor, (f"#{actor}", None))
        players.append({"actor": actor, "name": name, "cls": cls, "damage": total,
                        "dps": _dps(total, fight.durationMs),
                        "skills": sorted((r for r in rows if r["damage"]), key=lambda r: -r["damage"])})
    players.sort(key=lambda p: -p["damage"])

    timeline = None
    hits = log.hits.get(fight.id)
    if hits:
        buckets = fight.durationMs // BUCKET_MS + 1
        series = {p["actor"]: [0] * buckets for p in players}
        for t, actor, owner, _skill, damage, _multi, _flags in hits.rows:
            row = series.get(owner or actor)  # Beschwörungen zählen für ihre Figur, wie im Meter
            if row is not None and 0 <= t < buckets * BUCKET_MS:
                row[t // BUCKET_MS] += damage
        timeline = {"bucket_ms": BUCKET_MS, "players": [{"actor": a, "damage": d} for a, d in series.items()]}

    deaths = [_with_cause(log, fight, {"name": names[d["actorId"]][0], "t_ms": int(d.get("tsMs") or 0),
                                       "revived_ms": d.get("revivedMs")})
              for d in fight.details.get("deaths") or [] if d.get("actorId") in names]
    extra = fight.model_extra or {}
    target = extra.get("targetId") or fight.details.get("targetId")
    # Buffs und Debuffs auf den Spielern des Kampfes und auf dem Boss (Debuffs der Gruppe)
    on_whom = set(names) | ({target} if isinstance(target, int) else set())
    buffs = [{"actor": b["on"], "by": b.get("by") if isinstance(b.get("by"), int) else 0, "id": b["id"],
              "up": int(b.get("up") or 0), "segments": _segments(b.get("segs"))}
             for b in (extra.get("buffs") or [])[:MAX_BUFFS]
             if isinstance(b, dict) and isinstance(b.get("on"), int) and b["on"] in on_whom
             and isinstance(b.get("id"), int)]

    max_hp = int(fight.details.get("maxHp") or 0)
    dealt = int(fight.details.get("totalTargetDamage") or extra.get("totalDamage") or 0)
    return {"fight": fight.id, "name": fight.bossName, "mob": fight.mobCode, "duration_ms": fight.durationMs,
            "killed": max_hp > 0 and dealt >= max_hp * KILL_RATIO, "max_hp": max_hp,
            "target": target if isinstance(target, int) else None,
            "players": players, "timeline": timeline, "deaths": sorted(deaths, key=lambda d: d["t_ms"]),
            "buffs": [b for b in buffs if b["segments"]]}

