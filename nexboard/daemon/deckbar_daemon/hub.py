"""NexHub-Anbindung: dieses NexBoard mit einem Konto im NexHub koppeln.

Kopplung wie beim Fernseher (RFC 8628): „Koppeln“ holt beim Hub einen kurzen Code und zeigt ihn mit
Link in der Web-UI. Wer ihn im Hub unter „Geräte“ bestätigt, verbindet dieses NexBoard mit seinem
Konto. Der Daemon fragt währenddessen alle paar Sekunden nach und bekommt danach sein Geräte-Token.
Das Token steht nur hier (hub.yaml, Rechte 600); im Hub lässt sich das Gerät jederzeit entfernen.

Runs hochladen (Einstellung `upload`, standardmäßig aus): Nach jedem beendeten Run (runs.py) baut
der Daemon ein NexLog (proto/README.md) aus den Kampfdateien und Einzeltreffern des Mitschnitts und
legt es in den Postausgang (`~/.local/share/deckbar/outbox/`). Von dort geht es raus, sobald der Hub
erreichbar ist; was nicht ankommt, bleibt liegen und wird später erneut versucht. Nichts davon
hält Mitschnitt, Leiste oder Overlay auf. Ist das Modul aus, spricht der Daemon den Hub nicht an.

Inventar (braucht `upload`): Der Mitschnitt meldet Tasche und persönliches Lager des eigenen Charakters
(`plugin_feed` `inventory`, ganz, bei jeder Änderung). Der Daemon sammelt INVENTORY_DELAY_S und schickt dann den
letzten Stand an den Hub (PUT /api/inventory/device); nur der jeweils neueste zählt, nichts geht in den Postausgang.
Nach jedem hochgeladenen Run geht der Stand sofort noch einmal mit, auch ohne Änderung. Klappt es nicht, versucht
er es nach INVENTORY_RETRY_S erneut.

Runs in Discord (Einstellung `discord`, braucht `upload`): Neben dem NexLog liegt im Postausgang der
Run-Bericht (report.py, nexproto RunReport). Nach dem Upload geht er an den Hub, der ihn an TheWashBot
weiterleitet – der einzige Weg vom NexBoard nach Discord (Daemon → Hub → Bot). Kommt der Bericht nicht
an, entfällt nur dieser Post; der Run ist im Hub.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import time
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlsplit

import aiohttp
from nexcore.settings import HIDDEN, SECRET, SettingsStore
from nexproto.hubapi import API_HEADER, HUB_API, REQUEST_ID_HEADER, new_request_id, request_id
from pydantic import Field, field_validator

from . import __version__
from .config import _Strict
from .feed_buffer import FeedBuffer
from .report import run_report
from .run_image import Parses, render_run, run_image
from .run_model import Fight, Run, dungeon_parts_en

log = logging.getLogger(__name__)

SETTINGS_FILE = "hub.yaml"  # im Konfig-Ordner, benannt nach dem Modul
SETTINGS_HEADER = "NexHub-Anbindung – wird von der Web-UI überschrieben. Enthält das Geräte-Token."

TIMEOUT_S = 15
CHECK_EVERY_S = 600  # Gerät noch gültig? So oft, solange das Modul an ist
MIN_POLL_S = 1.0  # schneller fragt der Daemon nie nach, egal was der Hub sagt
UPLOAD_TIMEOUT_S = 120
OUTBOX_MAX_BYTES = 500 * 1024 * 1024  # darüber fliegen die ältesten Runs raus
REPORT_RUNS_MAX = 5  # Runs im Speicher, deren Bild nach dem Upload mit Parses neu gemalt wird
KILL_PARSES_TIMEOUT_S = 3  # Parses direkt nach dem Kill: später passt die Plakette nicht mehr zum Meter
KILL_PARSES_MAX = 24  # Spieler je Kill, so viele nimmt der Hub an
LOOT_GRACE_MS = 60_000  # die Beute des Endbosses steht erst nach seinem Tod zum Würfeln
NEXLOG, REPORT = ".nexlog.gz", ".report.json"  # Dateien im Postausgang: <Start>-<Dungeon> + Endung
RETRY_S = (60, 300, 900, 1800)  # Wartezeiten nach einem Fehlschlag, dann bleibt es bei der letzten
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
INVENTORY_DELAY_S = 30  # Änderungen am Inventar so lange sammeln (Umräumen schickt viele), dann senden
INVENTORY_RETRY_S = 300
INVENTORY_MAX_STACKS = 2000  # Sicherung, so viele nimmt der Hub an
PLACES = ("bag", "warehouse")


def _url(v: str) -> str:
    """https://… oder, für einen SSH-Tunnel, http://localhost:…; das Token geht nie unverschlüsselt
    über ein fremdes Netz."""
    v = v.strip().rstrip("/")
    if not v:
        return v
    u = urlsplit(v)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("keine http(s)-Adresse")
    if u.scheme == "http" and u.hostname not in LOCAL_HOSTS:
        raise ValueError("ohne https nur localhost (z. B. per SSH-Tunnel)")
    if u.path or u.query:
        raise ValueError("nur die Adresse des Hubs, ohne Pfad")
    return v


class HubSettings(_Strict):
    url: str = Field("", max_length=200, title="Adresse des Hubs", description="z. B. https://nex-hub.de")
    name: str = Field(default_factory=lambda: socket.gethostname()[:64] or "NexBoard", min_length=1, max_length=64,
                      title="Name dieses Geräts", description="So erscheint die NexBoard im Hub")
    # Geräte-Token: setzt allein die Kopplung, nie die Web-UI
    token: str = Field("", max_length=200, json_schema_extra=SECRET | HIDDEN)
    # eigene Oberfläche mit Zustimmung (modules/hub.js), deshalb kein Formularfeld
    upload: bool = Field(False, title="Runs hochladen",
                         description="Schickt fertige Runs mit den Namen deiner Mitspieler an den Hub",
                         json_schema_extra=HIDDEN)
    discord: bool = Field(False, title="Runs in Discord posten",
                          description="Über den Bot des Hubs in dessen Kanal, mit Link zum Run im Hub",
                          json_schema_extra=HIDDEN)

    @field_validator("url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        return _url(v)


class HubError(Exception):
    """Hub nicht erreichbar oder unerwartete Antwort; Text für die Web-UI."""


def default_outbox() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "deckbar" / "outbox"


def loot_drop(roll: dict, at_ms: int) -> dict | None:
    """Würfel-Ereignis des Mitschnitts → Zeile für den NexLog. Nur „steht zum Würfeln“ zählt als Beute;
    wer gewürfelt oder gewonnen hat (mit Namen), bleibt draußen."""
    if roll.get("type") != "open":
        return None
    return {"t_ms": at_ms, "item_id": int(roll["itemId"]), "count": int(roll.get("count") or 1)}


def drop_row(event: dict, at_ms: int) -> dict | None:
    """Drop-Ereignis des Mitschnitts → Zeile für den NexLog; ohne Gegenstand oder Besitzer: weglassen."""
    owner = event.get("owner")
    count = event.get("count")
    if event.get("itemId") is None or event.get("mob") is None:
        return None
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        return None  # NexLog verlangt count >= 1; ein ungültiger Drop darf den Upload nicht blockieren
    if not isinstance(owner, str) or not owner or len(owner) > 64:
        return None  # nicht kürzen: ein gekürzter Name gehörte einer anderen Spielerin
    return {"t_ms": at_ms, "mob": int(event["mob"]), "item_id": int(event["itemId"]),
            "count": count, "owner": owner}


def inventory_body(data: object) -> dict | None:
    """Inventar-Meldung des Mitschnitts → Body für den Hub; ohne Namen oder mit kaputten Stapeln: None."""
    if not isinstance(data, dict):
        return None
    name, server, stacks = data.get("name"), data.get("serverId"), data.get("stacks")
    if not isinstance(name, str) or not name.strip() or len(name) > 64 or "*" in name:
        return None
    if not isinstance(stacks, list) or len(stacks) > INVENTORY_MAX_STACKS:
        return None
    is_int = lambda v: isinstance(v, int) and not isinstance(v, bool)  # noqa: E731
    rows = []
    for st in stacks:
        if not isinstance(st, dict) or not is_int(st.get("item")) or not is_int(st.get("count")):
            return None
        expires = st.get("expires")
        if st["count"] < 1 or st.get("place") not in PLACES or not (expires is None or is_int(expires)):
            return None
        rows.append({"item_id": st["item"], "count": st["count"], "place": st["place"], "expires_ms": expires})
    return {"name": name.strip(), "server_id": server if is_int(server) else None, "stacks": rows}


class DropFeed:
    """Persönliche Drops des eigenen Mitschnitts für den NexLog. Eine Liste gibt es erst, wenn der laufende
    Mitschnitt beim Start angesagt hat, dass er die eigene Beute liefert (`plugin_feed` `dropFeed` mit `own`,
    `party`: auch die der Gruppe). Bis dahin None (nicht mitgeschrieben): ein älteres Programm darf nicht als
    „nichts gefallen“ zählen, das drückte die Raten. Das gilt auch für Programme, die `dropFeed` ohne `own`
    ansagen: sie lasen eigene Beute nur aus Drops im Blick, die es in Dungeons nicht gibt, und meldeten deshalb
    immer eine leere Liste. Ein neu gestarteter Mitschnitt (`hello`) muss neu ansagen."""

    def __init__(self) -> None:
        self.rows = FeedBuffer("drop", drop_row)
        self.party: bool | None = None  # None: keine Ansage vom laufenden Mitschnitt

    async def on_capture(self, kind: str, payload: dict) -> None:
        """Abnehmer für Capture.data_listeners."""
        if kind == "hello":
            self.party = None
        elif kind == "plugin_feed" and payload.get("event") == "dropFeed":
            data = payload.get("data") or {}
            self.party = bool(data.get("party")) if data.get("own") else None
        await self.rows.on_capture(kind, payload)

    def between(self, start_ms: int, end_ms: int) -> list[dict] | None:
        return None if self.party is None else self.rows.between(start_ms, end_ms)


def build_nexlog(run: Run, history_dir: Path, you: dict | None, language: str, capture: str | None,
                 deaths: list[dict] | None = None, loot: list[dict] | None = None, drops: list[dict] | None = None) -> bytes:
    """Run → gepacktes NexLog. `loot` None heißt: Beute wurde nicht mitgeschrieben (eine leere Liste: nichts
    gewürfelt). Liest die Kampfdateien und Einzeltreffer des Mitschnitts von der Platte;
    läuft in einem Thread (Packen großer Runs dauert bis ~0,1 s)."""
    from nexproto import (  # erst hier: fehlt das Paket, scheitert nur das Hochladen
        NexLog,
        pack,
    )

    fights, hits = [], {}
    for f in run.fights:
        fights.append(json.loads((history_dir / f"{f.id}.json").read_text()))
        hit_file = history_dir.parent / "hits" / f"{f.id}.json"
        if hit_file.is_file():
            hits[f.id] = json.loads(hit_file.read_text())
    name, difficulty = dungeon_parts_en(run.dungeon)
    return pack(NexLog.model_validate({
        "recorder": {"nexboard": __version__, "capture": capture, "language": language},
        "run": {"dungeon_id": run.dungeon, "dungeon": name, "difficulty": difficulty, "start_ms": run.start_ms,
                "end_ms": run.end_ms, "complete": run.complete, "bosses_total": len(run.bosses()),
                "bosses_killed": run.kills},
        "you": you,
        "names": run.names,
        "fights": fights,
        "hits": hits,
        "deaths": deaths or [],  # Todesursachen vom Radar, falls es lief
        "loot": loot,  # Würfel-Beute aus dem Feed des Mitschnitts; None, wenn er sie nicht mitschreibt
        "drops": drops,  # persönliche Drops (Monster, Gegenstand, Besitzer); None, wenn nicht mitgeschrieben
    }))


class Hub:
    def __init__(self, config_dir: Path, outbox: Path | None = None) -> None:
        self.store = SettingsStore(config_dir / SETTINGS_FILE, HubSettings, header=SETTINGS_HEADER)
        self.settings = self.store.value
        self.enabled = False  # Modul an (modules/hub.py)
        self.listeners: list[Callable[[], Awaitable[None]]] = []
        # Anzeige: "unpaired" | "pairing" | "paired" | "offline"
        self.status = "paired" if self.settings.token else "unpaired"
        self.detail = ""
        self.pairing: dict | None = None  # {user_code, uri, expires_at} während der Kopplung
        self.account: dict | None = None  # {device, owner} laut Hub
        self._poll_task: asyncio.Task | None = None
        self._session: aiohttp.ClientSession | None = None
        # Hochladen: Postausgang, eigener Charakter aus den Live-Daten, letztes Ergebnis
        self.outbox = outbox or default_outbox()
        self.you: dict | None = None
        self.last_upload: dict | None = None  # {ok, text, at, url}
        self._wake = asyncio.Event()
        self._failures = 0
        self._report_runs: dict[str, Run] = {}  # Name im Postausgang -> Run, für das Bild mit Parses
        # setzt app.py: wo die Kampfdateien liegen, in welcher Sprache, welcher Mitschnitt
        self.history_dir: Callable[[], Path] = lambda: Path()
        self.language: Callable[[], str] = lambda: "en"
        self.capture_build: Callable[[], str | None] = lambda: None
        self.deaths: Callable[[int, int], list[dict]] = lambda start_ms, end_ms: []
        self.loot: Callable[[int, int], list[dict] | None] = lambda start_ms, end_ms: None
        self.drops: Callable[[int, int], list[dict] | None] = lambda start_ms, end_ms: None
        # Inventar: letzter noch nicht gesendeter Stand und die Aufgabe, die ihn nach INVENTORY_DELAY_S schickt
        self._inventory: dict | None = None
        self._inventory_seen: dict | None = None  # zuletzt gemeldeter Stand, auch wenn schon gesendet
        self._inventory_task: asyncio.Task | None = None

    # ------------------------------------------------------------ Einstellungen
    def save(self, settings: HubSettings) -> None:
        self.store.save(settings)
        self.settings = settings

    def update(self, data: dict) -> HubSettings:
        """Adresse, Gerätename und die Schalter Hochladen/In Discord posten aus der Web-UI. Eine neue
        Adresse heißt ein anderer Hub: das alte Token gilt dort nicht, also neu koppeln."""
        merged = self.settings.model_dump()
        merged.update({k: v for k, v in data.items() if k in ("url", "name", "upload", "discord")})
        settings = HubSettings.model_validate(merged)
        if settings.upload and not self.settings.upload:
            self._wake.set()  # liegt schon etwas im Postausgang: gleich versuchen
        if settings.url != self.settings.url and settings.token:
            settings = settings.model_copy(update={"token": ""})
            self._forget("Neue Hub-Adresse – bitte neu koppeln")
        self.save(settings)
        return settings

    def info(self) -> dict:
        s = self.settings
        return {"settings": {"url": s.url, "name": s.name, "upload": s.upload, "discord": s.discord},
                "status": self.status,
                "detail": self.detail, "pairing": self.pairing, "account": self.account,
                "outbox": len(self._queued()), "last_upload": self.last_upload, "you": self.you}

    async def _changed(self) -> None:
        for fn in self.listeners:
            await fn()

    def _forget(self, detail: str) -> None:
        self.status, self.detail, self.account = "unpaired", detail, None

    # ------------------------------------------------------------ HTTP
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
                headers={"User-Agent": f"NexBoard/{__version__}", "X-NexBoard-Version": __version__,
                         API_HEADER: str(HUB_API)})
        return self._session

    async def _call(self, method: str, path: str, *, auth: bool = False, json: dict | None = None) -> tuple[int, dict]:
        if not self.settings.url:
            raise HubError("Keine Hub-Adresse eingetragen")
        headers = {"Authorization": f"Bearer {self.settings.token}"} if auth else {}
        try:
            async with self.session().request(method, self.settings.url + path, json=json, headers=headers) as r:
                body = await r.json(content_type=None) if r.content_length != 0 else {}
                return r.status, body if isinstance(body, dict) else {}
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            raise HubError(f"Hub nicht erreichbar ({e.__class__.__name__})") from None

    async def close(self) -> None:
        await self.cancel_pairing(notify=False)
        if self._inventory_task:
            self._inventory_task.cancel()
        if self._session and not self._session.closed:
            await self._session.close()

    # ------------------------------------------------------------ Kopplung
    async def start_pairing(self) -> None:
        """Code beim Hub holen und im Hintergrund auf die Bestätigung warten."""
        await self.cancel_pairing(notify=False)
        status, body = await self._call("POST", "/api/devices/pair",
                                        json={"name": self.settings.name, "version": __version__})
        if status != 200:
            raise HubError(body.get("detail") or f"Hub antwortet {status}")
        self.pairing = {"user_code": body["user_code"], "uri": body["verification_uri_complete"],
                        "expires_at": int(time.time()) + int(body["expires_in"])}
        self.status, self.detail = "pairing", ""
        self._poll_task = asyncio.create_task(
            self._poll(body["device_code"], float(body.get("interval", 5)), int(body["expires_in"])))
        await self._changed()

    async def cancel_pairing(self, notify: bool = True) -> None:
        task, self._poll_task = self._poll_task, None
        if task and task is not asyncio.current_task():
            task.cancel()
        if self.pairing:
            self.pairing = None
            if self.status == "pairing":
                self.status = "paired" if self.settings.token else "unpaired"
            if notify:
                await self._changed()

    async def _poll(self, device_code: str, interval: float, expires_in: int) -> None:
        deadline = time.monotonic() + expires_in
        while time.monotonic() < deadline:
            await asyncio.sleep(max(interval, MIN_POLL_S))
            try:
                status, body = await self._call("POST", "/api/devices/pair/poll", json={"device_code": device_code})
            except HubError:
                continue  # kurz weg (Tunnel, WLAN): weiter versuchen, bis der Code abläuft
            if status == 200 and body.get("status") == "approved" and body.get("token"):
                self.save(self.settings.model_copy(update={"token": body["token"]}))
                self.pairing, self._poll_task = None, None
                log.info("NexHub: gekoppelt als %s", body.get("device_name"))
                await self.check()
                return
            if status != 200:
                break  # 410: abgelaufen oder unbekannt
        self.pairing, self._poll_task = None, None
        self._forget("Code abgelaufen – bitte neu koppeln")
        await self._changed()

    async def unpair(self) -> None:
        """Abkoppeln: im Hub austragen (wenn erreichbar) und das Token hier vergessen."""
        if self.settings.token:
            try:
                await self._call("DELETE", "/api/devices/me", auth=True)
            except HubError as e:
                log.warning("NexHub: Abmelden im Hub fehlgeschlagen (%s), Token wird trotzdem gelöscht", e)
        self.save(self.settings.model_copy(update={"token": ""}))
        self._forget("Abgekoppelt")
        await self._changed()

    # ------------------------------------------------------------ Laufender Betrieb
    async def check(self) -> None:
        """Gilt das Token noch, und wem gehört das Gerät? Ergebnis in status/account."""
        if not self.settings.token:
            if self.status != "pairing":
                self._forget(self.detail)
        else:
            try:
                status, body = await self._call("GET", "/api/devices/me", auth=True)
            except HubError as e:
                self.status, self.detail = "offline", str(e)
            else:
                if status == 200:
                    self.status, self.detail = "paired", ""
                    self.account = {"device": body.get("name"), "owner": body.get("owner")}
                elif status == 401:
                    # Im Hub entfernt oder Konto gesperrt: das Token ist wertlos
                    self.save(self.settings.model_copy(update={"token": ""}))
                    self._forget("Im Hub entfernt – bei Bedarf neu koppeln")
                elif status == 426:
                    self.status, self.detail = "offline", body.get("detail") or "NexBoard zu alt, bitte aktualisieren"
                else:
                    self.status, self.detail = "offline", f"Hub antwortet {status}"
        await self._changed()

    async def watch(self) -> None:
        """Modul-Aufgabe: Gerät prüfen (beim Einschalten, dann alle 10 min) und den Postausgang leeren,
        sobald etwas Neues drin liegt oder die Wartezeit nach einem Fehlschlag um ist."""
        next_check = 0.0
        while True:
            # Vor dem Leeren zurücksetzen: ein Run, der währenddessen dazukommt, weckt sofort wieder
            self._wake.clear()
            if time.monotonic() >= next_check:
                await self.check()
                next_check = time.monotonic() + CHECK_EVERY_S
            await self.flush_outbox()
            wait = next_check - time.monotonic()
            if self._failures and self._queued():
                wait = min(wait, RETRY_S[min(self._failures, len(RETRY_S)) - 1])
            try:
                await asyncio.wait_for(self._wake.wait(), max(1.0, wait))
            except TimeoutError:
                pass

    # ------------------------------------------------------------ Inventar
    def _may_upload(self) -> bool:
        return self.enabled and self.settings.upload and bool(self.settings.token) and bool(self.settings.url)

    async def on_capture(self, kind: str, payload: dict) -> None:
        """Abnehmer für Capture.data_listeners: Inventar des eigenen Charakters merken und bald senden."""
        if kind != "plugin_feed" or payload.get("event") != "inventory" or not self._may_upload():
            return
        body = inventory_body(payload.get("data"))
        if body is None:
            log.warning("Inventar-Meldung des Mitschnitts unlesbar, nicht gesendet")
            return
        self._inventory = self._inventory_seen = body
        self._schedule_inventory(INVENTORY_DELAY_S)

    def _schedule_inventory(self, delay: float) -> None:
        if self._inventory_task is None or self._inventory_task.done():
            self._inventory_task = asyncio.create_task(self._send_inventory(delay))

    def inventory_with_run(self) -> None:
        """Nach einem hochgeladenen Run: den letzten Stand gleich mitschicken (wartet schon einer, geht er mit)."""
        if self._inventory_seen is not None and self._may_upload():
            self._inventory = self._inventory or self._inventory_seen
            if self._inventory_task is not None and not self._inventory_task.done():
                self._inventory_task.cancel()
            self._inventory_task = asyncio.create_task(self._send_inventory(0))

    async def _send_inventory(self, delay: float) -> None:
        while True:
            await asyncio.sleep(delay)
            body = self._inventory
            if body is None or not self._may_upload():
                return
            try:
                status, _ = await self._call("PUT", "/api/inventory/device", auth=True, json=body)
            except HubError as e:
                log.info("Inventar nicht gesendet: %s", e)
                status = 0
            if status in (200, 204):
                if self._inventory is body:  # sonst kam inzwischen ein neuerer Stand
                    self._inventory = None
                    return
                delay = INVENTORY_DELAY_S
            else:
                if status:
                    log.info("Inventar nicht gesendet: Hub antwortet %s", status)
                delay = INVENTORY_RETRY_S

    # ------------------------------------------------------------ Runs hochladen
    async def on_fight(self, fight: dict) -> None:
        """Kampfende (DpsFeed.fight_listeners): merkt sich den eigenen Charakter für `you`."""
        for row in fight.get("rows") or []:
            if row.get("you") and row.get("name") and "*" not in row["name"]:
                self.you = {"name": str(row["name"])[:64], "cls": row.get("cls")}

    async def publish(self, run: Run) -> None:
        """Beendeter Run (RunPublisher): als NexLog in den Postausgang legen, wenn Hochladen an ist."""
        if not (self.enabled and self.settings.upload and self.settings.token):
            return
        try:
            data = await asyncio.to_thread(build_nexlog, run, self.history_dir(), self.you, self.language(),
                                           self.capture_build(), self.deaths(run.start_ms, run.end_ms),
                                           self.loot(run.start_ms, run.end_ms + LOOT_GRACE_MS),
                                           self.drops(run.start_ms, run.end_ms + LOOT_GRACE_MS))
        except ImportError:
            self._note(False, "Paket nexproto fehlt: im Repo `uv tool install --force --editable ./daemon`")
            return
        except (OSError, ValueError) as e:  # Datei weg oder ungültig (ValidationError ist ein ValueError)
            self._note(False, f"Run nicht verpackt: {str(e)[:200]}")
            return
        name = f"{run.start_ms}-{run.dungeon}"
        if self.settings.discord:
            report = run_report(run, await run_image(run)).model_dump_json()
            await asyncio.to_thread(self._enqueue_report, name, report)
            self._report_runs[name] = run  # nach dem Upload kommt das Bild mit Parses (send_report)
            while len(self._report_runs) > REPORT_RUNS_MAX:
                self._report_runs.pop(next(iter(self._report_runs)))
        await asyncio.to_thread(self._enqueue, f"{name}{NEXLOG}", data)
        log.info("NexHub: Run %s in den Postausgang (%d KB)", run.name, len(data) // 1024)
        self._failures = 0
        self._wake.set()
        await self._changed()

    def _queued(self) -> list[Path]:
        try:
            return sorted(p for p in self.outbox.iterdir() if p.name.endswith(NEXLOG))
        except OSError:
            return []

    def _enqueue(self, name: str, data: bytes) -> None:
        self.outbox.mkdir(parents=True, exist_ok=True)
        tmp = self.outbox / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(self.outbox / name)
        # Obergrenze: die ältesten zuerst wegwerfen (Namen beginnen mit der Startzeit)
        files = self._queued()
        total = sum(p.stat().st_size for p in files)
        while total > OUTBOX_MAX_BYTES and len(files) > 1:
            oldest = files.pop(0)
            total -= oldest.stat().st_size
            oldest.unlink(missing_ok=True)
            log.warning("NexHub: Postausgang voll, %s verworfen", oldest.name)

    def _enqueue_report(self, name: str, report: str) -> None:
        self.outbox.mkdir(parents=True, exist_ok=True)
        tmp = self.outbox / (name + REPORT + ".tmp")
        tmp.write_text(report)
        tmp.replace(self.outbox / (name + REPORT))

    async def send_report(self, nexlog: Path, run_id: int) -> None:
        """Run-Bericht zum gerade hochgeladenen NexLog an den Hub (der leitet ihn an den Bot weiter)."""
        name = nexlog.name.removesuffix(NEXLOG)
        path = nexlog.with_name(name + REPORT)
        run = self._report_runs.pop(name, None)
        if not path.exists():
            return
        body = await asyncio.to_thread(path.read_text)
        if run is not None:  # nach einem Neustart fehlt der Run: dann das Bild ohne Parses
            parses = await self.run_parses(run_id)
            if parses:
                image = await asyncio.to_thread(render_run, run, parses)
                body = run_report(run, image).model_dump_json()
        headers = {"Authorization": f"Bearer {self.settings.token}", "Content-Type": "application/json",
                   REQUEST_ID_HEADER: request_id.get()}
        try:
            async with self.session().post(f"{self.settings.url}/api/runs/{run_id}/report", data=body,
                                           headers=headers, timeout=aiohttp.ClientTimeout(total=UPLOAD_TIMEOUT_S)) as r:
                if r.status != 202:
                    log.warning("NexHub: Run-Bericht abgelehnt (%d): %s", r.status, (await r.text())[:200])
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            log.warning("NexHub: Run-Bericht nicht angekommen, kein Discord-Post: %s", e)
        path.unlink(missing_ok=True)

    async def run_parses(self, run_id: int) -> Parses:
        """Parses des hochgeladenen Runs je Boss und Spieler (Hub: /api/parses/device/runs). Leer, wenn der Hub
        sie nicht kennt (älterer Hub, Modul aus) oder keine Zahl dabei ist: dann bleibt das Bild ohne."""
        try:
            status, body = await self._call("GET", f"/api/parses/device/runs/{run_id}", auth=True)
        except HubError as e:
            log.info("NexHub: Parses nicht geholt: %s", e)
            return {}
        if status != 200 or not isinstance(body.get("bosses"), dict):
            return {}
        parses: Parses = {}
        for mob, players in body["bosses"].items():
            if not (str(mob).isdigit() and isinstance(players, dict)):
                continue
            for player, p in players.items():
                if not isinstance(p, dict):
                    continue
                eu, guild = p.get("eu"), p.get("guild")
                eu = eu if isinstance(eu, int) else None
                guild = guild if isinstance(guild, int) else None
                if eu is not None or guild is not None:
                    parses.setdefault(int(mob), {})[str(player)] = (eu, guild)
        return parses

    async def fight_parses(self, fight: Fight) -> dict[str, tuple[int | None, int | None]]:
        """Parses eines eben getöteten Bosses je Name (Hub: POST /api/parses/device/fight), für die Plakette im
        DPS-Meter. Leer, wenn nicht gekoppelt, der Hub die Route nicht kennt, zu lange braucht oder Unsinn schickt."""
        if not (self.enabled and self.settings.token and fight.players):
            return {}
        seconds = max(fight.duration_ms, 1) / 1000
        players = sorted(({"name": p.name, "cls": p.cls, "dps": p.dmg / seconds} for p in fight.players),
                         key=lambda p: -p["dps"])[:KILL_PARSES_MAX]
        try:
            status, body = await asyncio.wait_for(
                self._call("POST", "/api/parses/device/fight", auth=True, json={"mob": fight.mob, "players": players}),
                KILL_PARSES_TIMEOUT_S)
        except (HubError, TimeoutError) as e:
            log.info("NexHub: Parses zum Kill nicht geholt: %s", e or "Zeitlimit")
            return {}
        if status != 200 or not isinstance(body.get("players"), dict):
            return {}
        out: dict[str, tuple[int | None, int | None]] = {}
        for name, p in body["players"].items():
            if not isinstance(p, dict):
                continue
            eu, guild = p.get("eu"), p.get("guild")
            eu = eu if isinstance(eu, int) else None
            guild = guild if isinstance(guild, int) else None
            if eu is not None or guild is not None:
                out[str(name)] = (eu, guild)
        return out

    def _note(self, ok: bool, text: str, url: str | None = None) -> None:
        self.last_upload = {"ok": ok, "text": text, "at": int(time.time()), "url": url}
        (log.info if ok else log.warning)("NexHub: %s", text)

    async def flush_outbox(self) -> None:
        """Alles im Postausgang hochladen, älteste zuerst. Bricht beim ersten Netzfehler ab."""
        if not (self.settings.upload and self.settings.token and self.settings.url):
            return
        token = request_id.set("-")
        try:
            for path in self._queued():
                # Eine Kennung je Run: steht in den Logs von Daemon, Hub und Bot (nexproto.hubapi)
                request_id.set(new_request_id())
                if not await self._upload(path):
                    return
        finally:
            request_id.reset(token)

    async def _upload(self, path: Path) -> bool:
        """Einen Run aus dem Postausgang hochladen. False: abbrechen, der Rest wartet auf später."""
        data = await asyncio.to_thread(path.read_bytes)
        headers = {"Authorization": f"Bearer {self.settings.token}", "Content-Type": "application/gzip",
                   REQUEST_ID_HEADER: request_id.get()}
        try:
            async with self.session().post(self.settings.url + "/api/runs", data=data, headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=UPLOAD_TIMEOUT_S)) as r:
                body = await r.json(content_type=None) if r.content_length != 0 else {}
                status = r.status
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            self._failures += 1
            self._note(False, f"Hub nicht erreichbar ({e.__class__.__name__}), neuer Versuch später")
            await self._changed()
            return False
        body = body if isinstance(body, dict) else {}
        if status in (200, 201):
            if status == 201 and isinstance(body.get("id"), int):
                await self.send_report(path, body["id"])
                self.inventory_with_run()
            path.with_name(path.name.removesuffix(NEXLOG) + REPORT).unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            self._failures = 0
            self._note(True, "schon im Hub" if body.get("duplicate") else "hochgeladen", body.get("url"))
        elif status == 401:
            await self.check()  # Gerät im Hub entfernt: Token weg, Postausgang bleibt für später
            return False
        elif status == 426:
            # Hub ist neuer als dieses NexBoard: Runs bleiben liegen, bis jemand aktualisiert
            self._note(False, body.get("detail") or "NexBoard zu alt, bitte aktualisieren")
            await self._changed()
            return False
        elif status in (413, 422):
            # Der Hub lehnt die Datei selbst ab: beiseitelegen statt sie ewig neu zu schicken
            rejected = self.outbox / "abgelehnt"
            rejected.mkdir(exist_ok=True)
            path.replace(rejected / path.name)
            self._note(False, f"Hub lehnt den Run ab: {body.get('detail') or status}")
        else:
            self._failures += 1
            self._note(False, f"Hub antwortet {status}, neuer Versuch später")
            await self._changed()
            return False
        await self._changed()
        return True
