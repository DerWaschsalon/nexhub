"""Host des Daemons: baut Komponenten und Module zusammen und stellt Web-API, Web-UI und /ws bereit.

Fachliches steht in den Modulen (deckbar_daemon/modules/); hier bleibt nur, was keinem Modul gehört:
Status, Modulschalter, allgemeine Einstellungen, Neustart und die Auslieferung der Web-UI.
"""
from __future__ import annotations

import asyncio
import logging
import os
from importlib import resources
from pathlib import Path
from typing import Any

from aiohttp import WSCloseCode, web
from nexcore import Context, EventBus, Paths, Registry
from nexcore.errors import ApiError
from nexcore.registry import CHANGED
from nexcore.settings import MASK, SettingsStore, is_mask

from . import __version__
from .a2ui import A2Ui
from .capture_process import find_binary, history_root
from .config import Settings, is_default_config, save_settings
from .core.http import api_errors, local_only, ok, read_object
from .core.live import LiveHub
from .core.topics import LANGUAGE
from .dps import SETTINGS_FILE as dps_settings_file
from .dps import DpsFeed
from .effects import ActiveEffects
from .feed_buffer import FeedBuffer
from .game_process import aion2_running
from .hub import DropFeed, Hub, loot_drop
from .modules import CATEGORIES
from .modules.base import WebModule
from .modules.deck import DeckModule
from .modules.dps import DpsModule
from .modules.effects import EffectsModule
from .modules.hub import HubModule
from .modules.overlay import OverlayModule
from .modules.plugins import PluginsModule
from .modules.poe_client import Poe1ClientModule, Poe2ClientModule
from .modules.poe_leveling import Poe1LevelingModule, Poe2LevelingModule
from .modules.radar import FieldBossModule, RadarModule, WarningsModule
from .modules.runs import RunsModule
from .modules.schedule import ScheduleModule
from .modules.updates import UpdatesModule
from .overlay import UNIT as OVERLAY_UNIT
from .overlay import Overlay
from .proc import have
from .radar import Radar
from .run_model import Fight, a2tools_dir
from .run_webhook import WebhookPublisher
from .runs import SETTINGS_FILE as runs_settings_file
from .runs import DungeonRuns
from .schedule import Schedule
from .setup import Checks, Setup
from .poe.guide_tile import GuideTile
from .state import State
from .updates import Updates

log = logging.getLogger(__name__)

# Einstellungen, die erst nach einem Neustart des Daemons wirken
RESTART_FIELDS = ("host", "port", "token", "mdns", "usb", "heartbeat")
WEB_DIR = Path(str(resources.files("deckbar_daemon").joinpath("web")))
RESTART_DELAY_S = 0.3  # Antwort noch zustellen, dann SIGTERM an sich selbst


class NexBoard:
    def __init__(self, settings: Settings, config_dir: Path, mdns: bool = True) -> None:
        self.settings = settings  # was gerade gilt
        self.saved_settings = settings  # was in config.yaml steht; weicht ab, bis ein Neustart es übernimmt
        self.config_dir = config_dir
        self.restart_requested = False
        # Nur der Daemon mit der echten Konfiguration steuert den Overlay-Dienst (nicht Testinstanzen)
        self.real_config = is_default_config(config_dir)
        self.bus = EventBus()
        ctx = Context(self.bus, Paths("deckbar"))
        self.live = LiveHub(self.bus)
        self.state = State()
        self._build_components()
        self.bar = DeckModule(ctx, self.live, lambda: self.settings, self.state, config_dir, WEB_DIR,
                              mdns and settings.mdns)
        self.radar_module = RadarModule(ctx, self.live, self.radar)
        effects = EffectsModule(ctx, self.live, ActiveEffects(self.dps.capture))
        poe1 = Poe1ClientModule(ctx, self.live, config_dir)
        poe2 = Poe2ClientModule(ctx, self.live, config_dir)
        guide_tile = GuideTile(self.state)
        updates = UpdatesModule(ctx, self.live, Updates(state_path=config_dir / "updates-state.json"), self.state,
                                lambda: [d.fw for d in self.bar.devices.devices])
        self.bar.devices.listeners.append(updates.show_on_bar)  # Firmware der Leiste erst nach dem Verbinden
        # Reihenfolge = Start- und Anzeigereihenfolge
        self.web_modules: list[WebModule] = [
            self.bar,
            DpsModule(ctx, self.live, self.dps, self.state),
            OverlayModule(ctx, self.live, self.overlay, self.state),
            PluginsModule(ctx, self.live, self.a2.plugins),
            RunsModule(ctx, self.live, self.runs, self.state, self.webhook),
            ScheduleModule(ctx, self.live, Schedule(config_dir, lambda: self.settings.language)),
            self.radar_module,
            WarningsModule(ctx, self.live, self.radar, effects.current),
            FieldBossModule(ctx, self.live, self.radar),
            effects,
            poe1,
            Poe1LevelingModule(ctx, self.live, guide_tile, poe1.session, config_dir),
            poe2,
            Poe2LevelingModule(ctx, self.live, guide_tile, poe2.session, config_dir),
            HubModule(ctx, self.live, self.hub),
            updates,
        ]
        # Plugins liefen bis zum eigenen Modul einfach mit dem Overlay: bei alten modules.yaml neu
        self.modules = Registry(self.bus, self.web_modules, config_dir / "modules.yaml", self._initial_modules,
                                introduced=frozenset({"aion2.plugins"}))
        self.bus.on(CHANGED, self._modules_changed)
        self.setup = Setup(self.modules, self._setup_checks(), self._choose_overlay_profile,
                           prepare=self.overlay.refresh_unit)
        for module in self.web_modules:
            self.overlay.register(module.info.id, module.overlay_widgets)
        self.overlay.module_on = self.modules.on
        self.state.subscribe(self._state_changed)
        for key, provider in (("state", lambda: self.state.values), ("status", self.status),
                              ("modules", self.modules_info), ("settings", self.settings_info)):
            self.live.section(key, provider)

    def _build_components(self) -> None:
        """Die Komponenten und ihre Verdrahtung untereinander; sie werden mit ihrem Bereich zerlegt."""
        c = self.config_dir
        self.dps = DpsFeed(self.state, c, self._on_combat, language=lambda: self.settings.language)
        self.runs = DungeonRuns(c)
        self.runs.history_dir = self._history_dir
        own = lambda: self.dps.settings.source == "capture"  # noqa: E731
        self.runs.event_driven = self.runs.own_history = own
        self.dps.capture.data_listeners.append(self._capture_event)
        self.hub = Hub(c)
        self.hub.history_dir = self._history_dir
        self.hub.language = lambda: self.settings.language
        self.hub.capture_build = self._capture_build
        self.dps.combat.fight_listeners.append(self.hub.on_fight)
        self.webhook = WebhookPublisher(lambda: self.runs.settings)
        self.runs.publishers += [self.webhook, self.hub]  # erst das Bild nach Discord, dann der NexHub
        self.runs.kill_listeners.append(self._kill_parses)
        self.overlay = Overlay(c, manage_unit=self.real_config)
        self.overlay.game_check = self._game_running
        self.overlay.page_port = self.overlay_port
        self.radar = Radar(self._publish_radar, c, game_running=self._game_running, capture=self.dps.capture)
        self.hub.deaths = self.radar.deaths_between
        loot = FeedBuffer("lootRoll", loot_drop)
        self.dps.capture.data_listeners.append(loot.on_capture)
        # nur der eigene Mitschnitt meldet Beute; mit dem A2Tools-Meter als Quelle gilt sie als nicht mitgeschrieben
        self.hub.loot = lambda start_ms, end_ms: loot.between(start_ms, end_ms) if own() else None
        # erst eine Liste, wenn der laufende Mitschnitt angesagt hat, dass er Drops liefert (DropFeed)
        drops = DropFeed()
        self.dps.capture.data_listeners.append(drops.on_capture)
        self.hub.drops = lambda start_ms, end_ms: drops.between(start_ms, end_ms) if own() else None
        self.dps.capture.data_listeners.append(self.hub.on_capture)  # Inventar des eigenen Charakters
        self._sync_radar()
        # Oberfläche des A2Tools-Meters mit dem Plugin-Host (eigener Port, siehe __main__); Testinstanzen
        # bekommen eigene Plugin-Ordner, damit sie die installierten Plugins nicht anfassen
        self.a2 = A2Ui(self.dps.capture, c / "a2-settings.json", None if self.real_config else c / "a2")
        self.a2.plugins.overlay = self.overlay.plugin_command
        self.a2.plugins.widgets.listener = lambda state: self.overlay.publish("plugin-widgets", state)
        # eine Sprache für alles: die der allgemeinen Einstellungen (System → Allgemein)
        self.a2.on_language = self.set_language
        self.bus.on(LANGUAGE, self.a2.apply_language)

    def _sync_radar(self) -> None:
        """Name und Sprache der allgemeinen Einstellungen ans Radar."""
        self.radar.sync_profile(self.settings.character_name, self.settings.language)

    def _setup_checks(self) -> Checks:
        """Was die Ersteinrichtung auf diesem PC prüft (Voraussetzungen in setup.py)."""
        return {
            "tools": lambda: all(self.bar.details()["tools"].values()),
            "capture": lambda: find_binary(self.dps.settings.capture_bin) is not None,
            "overlay": lambda: bool(self.overlay.unit.get("installed")),
            "tcpdump": lambda: have("tcpdump"),
            "character": lambda: bool(self.settings.character_name),
        }

    async def _choose_overlay_profile(self, name: str) -> None:
        if name in self.overlay.layout.profiles:
            await self.overlay.update({"profile": name})

    def _initial_modules(self) -> set[str]:
        """Erster Start mit Modulen: was bisher eingerichtet war, bleibt an (Umstieg ohne Überraschung)."""
        c = self.config_dir
        ids = {"deck"}
        if self.settings.update_check:
            ids.add("updates")
        if (c / dps_settings_file).exists() and self.dps.settings.enabled:
            ids.add("aion2.dps")
        if (c / runs_settings_file).exists():
            ids.add("aion2.runs")
        unit = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / OVERLAY_UNIT
        if self.real_config and unit.exists():
            ids.add("aion2.overlay")
        return ids

    # ---------------------------------------------------------------- Verdrahtung
    async def _on_combat(self, active: bool) -> None:
        await self.bar.devices.on_combat(active)

    async def _state_changed(self, diff: dict[str, Any]) -> None:
        await self.live.send({"type": "state", "values": diff})

    async def _modules_changed(self, _: object) -> None:
        await self.live.send({"type": "modules", "modules": self.modules_info()})
        await self.overlay.modules_changed()

    async def _game_running(self) -> bool:
        """Läuft AION 2? Schaut der Mitschnitt ohnehin alle 5 s in /proc, gilt sein Blick."""
        game = self.dps.capture.game
        if self.modules.on("aion2.dps") and self.dps.settings.source == "capture" and game is not None:
            return game
        return await asyncio.to_thread(aion2_running)

    async def _kill_parses(self, fight: Fight) -> None:
        """Getöteter Boss: Parses vom Hub holen und als Plakette ins DPS-Meter (Widget meter.js)."""
        parses = await self.hub.fight_parses(fight)
        if parses:
            await self.overlay.publish("dps-parses", {"fight": fight.id,
                                                      "players": {n: list(v) for n, v in parses.items()}})

    async def _publish_radar(self, stand: dict[str, Any]) -> None:
        """Stand des Radars an seine Widgets. Ist die Karte im Spiel offen, verschwindet das ganze Overlay."""
        await self.overlay.publish("radar", stand)
        veil = {"hidden": bool(stand.get("karte_offen"))}
        if self.overlay.retained.get("veil") != veil:
            await self.overlay.publish("veil", veil)

    async def _capture_event(self, event: str, payload: Any) -> None:
        if event == "fights_saved":
            self.runs.wake()

    @staticmethod
    def _capture_build() -> str | None:
        """Build-Kennung von deckbar-capture (schreibt update.sh), für `recorder.capture` im NexLog."""
        try:
            return (history_root().parent / "capture-build-id").read_text().strip()[:80] or None
        except OSError:
            return None

    def _history_dir(self) -> Path:
        if self.dps.settings.source == "capture":
            return history_root() / "history"
        return a2tools_dir() / "history"

    async def close_clients(self) -> None:
        """Beim Beenden: Overlay-Streams, Geräte und Web-UI-Tabs trennen, damit aiohttp nicht auf offene
        Handler wartet. Geräte verbinden sich nach dem Neustart von selbst wieder."""
        self.overlay.close_clients()
        sockets = list(self.live.clients)
        if sockets:
            await asyncio.wait([asyncio.ensure_future(ws.close(code=WSCloseCode.GOING_AWAY, message=b"shutdown"))
                                for ws in sockets], timeout=2)
        await self.bar.devices.close_all()

    # ---------------------------------------------------------------- Stand
    def status(self) -> dict[str, Any]:
        return {"version": __version__, "port": self.settings.port, "name": self.settings.name,
                **self.bar.details()}

    def modules_info(self) -> dict[str, Any]:
        return {"categories": CATEGORIES, "modules": self.modules.info()}

    def pending_restart(self) -> list[str]:
        """Gespeicherte Einstellungen, die erst nach einem Neustart gelten."""
        running, saved = self.settings.model_dump(), self.saved_settings.model_dump()
        return [key for key in RESTART_FIELDS if saved[key] != running[key]]

    def settings_info(self) -> dict[str, Any]:
        """Die Seite zeigt, was gespeichert ist; `restart` nennt, was davon noch nicht gilt."""
        s = self.saved_settings.model_dump()
        s["token"] = MASK
        return {"settings": s, "schema": Settings.model_json_schema(), "config_dir": str(self.config_dir),
                "restart_fields": list(RESTART_FIELDS), "restart": self.pending_restart()}

    # ---------------------------------------------------------------- Web-API
    def routes(self, router: web.UrlDispatcher) -> None:
        router.add_get("/", self.index)
        router.add_get("/api/live", self.live.handler)
        router.add_get("/api/status", self.api_status)
        router.add_get("/api/modules", self.api_get_modules)
        router.add_put("/api/modules/{id}", self.api_put_module)
        router.add_get("/api/settings", self.api_get_settings)
        router.add_put("/api/settings", self.api_put_settings)
        router.add_post("/api/settings/token", self.api_get_token)
        router.add_post("/api/restart", self.api_restart)
        self.setup.routes(router)
        router.add_get("/api/m/{id}/settings", self.api_get_module_settings)
        router.add_put("/api/m/{id}/settings", self.api_put_module_settings)
        for module in self.web_modules:
            module.routes(router)
        router.add_static("/static/", WEB_DIR)

    @property
    def overlay_port(self) -> int:
        """Die Overlay-Seite und die Meter-Oberfläche laufen auf dem Port nach dem der Web-UI."""
        return self.settings.port + 1

    def overlay_routes(self, app: web.Application) -> None:
        """Routen der Overlay-Seite (eigener Port): Overlay und die Karte des Radars."""
        self.overlay.add_routes(app)
        self.radar_module.overlay_routes(app.router)

    async def index(self, request: web.Request) -> web.FileResponse:
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    async def api_status(self, request: web.Request) -> web.Response:
        return web.json_response({**self.status(), "devices": self.bar.devices.info(), "state": self.state.values})

    async def api_get_modules(self, request: web.Request) -> web.Response:
        return web.json_response(self.modules_info())

    async def api_put_module(self, request: web.Request) -> web.Response:
        mid = request.match_info["id"]
        on = (await read_object(request)).get("enabled")
        if not isinstance(on, bool):
            raise ApiError(400, 'erwartet {"enabled": true|false}')
        try:
            changed = await self.modules.set(mid, on)
        except KeyError as e:
            raise ApiError(404, f"Modul {mid} gibt es nicht") from e
        return ok(changed=changed, **self.modules_info())

    def _module_settings(self, request: web.Request) -> tuple[WebModule, SettingsStore[Any]]:
        mid = request.match_info["id"]
        for module in self.web_modules:
            if module.info.id == mid and module.store:
                return module, module.store
        raise ApiError(404, f"Modul {mid} gibt es nicht oder es hat keine Einstellungen")

    @staticmethod
    def _settings_body(store: SettingsStore[Any]) -> dict[str, Any]:
        """Einstellungen (Geheimnisse maskiert) und ihr Schema, aus dem die Web-UI das Formular baut."""
        return {"settings": store.public(), "schema": store.schema()}

    async def api_get_module_settings(self, request: web.Request) -> web.Response:
        _, store = self._module_settings(request)
        return web.json_response(self._settings_body(store))

    async def api_put_module_settings(self, request: web.Request) -> web.Response:
        module, store = self._module_settings(request)
        await module.update_settings(await read_object(request))
        return ok(**self._settings_body(store))

    async def api_get_settings(self, request: web.Request) -> web.Response:
        return web.json_response(self.settings_info())

    async def api_put_settings(self, request: web.Request) -> web.Response:
        """Allgemeine Einstellungen (config.yaml). Port, Adresse und Token wirken erst nach einem Neustart."""
        merged = self.saved_settings.model_dump()
        for key, value in (await read_object(request)).items():
            if key == "token" and (not value or is_mask(value)):
                continue
            merged[key] = value
        await self._apply_settings(Settings.model_validate(merged))
        return ok(**self.settings_info())

    async def set_language(self, language: str) -> None:
        """Sprachwahl im A2Tools-Meter: dieselbe Einstellung wie in der Web-UI (System → Allgemein)."""
        await self._apply_settings(Settings.model_validate({**self.saved_settings.model_dump(), "language": language}))

    async def _apply_settings(self, settings: Settings) -> None:
        """Speichern und übernehmen, was sofort wirken kann; der Rest gilt nach einem Neustart."""
        save_settings(self.config_dir, settings)
        self.saved_settings = settings
        current, saved = self.settings.model_dump(), settings.model_dump()
        self.settings = settings.model_copy(update={k: current[k] for k in RESTART_FIELDS})
        self.bar.media.player = self.settings.player
        self._sync_radar()
        if saved["language"] != current["language"]:
            await self.bus.emit(LANGUAGE, self.settings.language)
        await self.live.send({"type": "settings", "settings": self.settings_info()})

    async def api_get_token(self, request: web.Request) -> web.Response:
        """Geräte-Token im Klartext (für die Firmware-Konfiguration), nur auf ausdrückliche Anfrage."""
        return web.json_response({"token": self.settings.token})

    async def api_restart(self, request: web.Request) -> web.Response:
        self.restart_requested = True
        asyncio.get_running_loop().call_later(RESTART_DELAY_S, os.kill, os.getpid(), 15)  # SIGTERM → sauber beenden
        return ok()


def build_app(deck: NexBoard) -> web.Application:
    app = web.Application(middlewares=[local_only, api_errors], client_max_size=256 * 1024)
    deck.routes(app.router)

    async def cleanup(_app: web.Application) -> None:
        await deck.bar.art.close()
        await deck.hub.close()

    async def revalidate_static(request: web.Request, response: web.StreamResponse) -> None:
        """Skripte und Styles der Web-UI immer nachfragen lassen (ETag): sonst zeigt der Browser nach einem
        Update noch eine Weile die alte Oberfläche."""
        if request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")

    app.on_response_prepare.append(revalidate_static)
    app.on_cleanup.append(cleanup)
    return app
