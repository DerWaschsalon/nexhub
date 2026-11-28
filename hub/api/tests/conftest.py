"""Testaufbau: echte Migrationen auf SQLite (oder Postgres über TEST_DATABASE_URL), Discord gefälscht."""
from __future__ import annotations

import os
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from nexhub_api.config import Settings
from nexhub_api.db import migrate
from nexhub_api.main import create_app
from nexhub_api.modules.bis.collector import BisCollector
from nexhub_api.modules.loot.items import ItemFetcher
from nexhub_api.modules.parses.extras import AbyssExtras
from nexhub_api.modules.parses.fetcher import ParseFetcher
from nexhub_api.modules.parses.hall import HallOfFame

from .fake_abyss import HOST as ABYSS_HOST
from .fake_abyss import FakeAbyss
from .fake_metabot import HOST as METABOT_HOST
from .fake_metabot import FakeMetaBot
from .fake_nc import HOSTS as NC_HOSTS
from .fake_nc import FakeNC

ADMIN = 111111111111111111
MEMBER = 222222222222222222
STRANGER = 333333333333333333
GUILD = 900000000000000000
ROLE = 910000000000000000
BASE = "http://localhost:8080"


class FakeDiscord:
    """Beantwortet die Discord-Aufrufe des Hubs; `user` bestimmt, wer sich gerade anmeldet."""

    def __init__(self) -> None:
        self.user = ADMIN
        self.roles: dict[int, list[int]] = {MEMBER: [ROLE], STRANGER: [123]}
        self.calls: list[str] = []
        self.token_status = 200
        # Steuer-API von TheWashBot (BOT_CONTROL_URL=http://bot:8790), siehe test_bot.py
        self.bot: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(404)
        # AION-2-Website, siehe fake_nc.py und test_characters.py
        self.nc = FakeNC()
        # Ranglisten und Würfeltabellen für die Zählung (census.py), siehe fake_abyss.py, fake_metabot.py
        self.abyss = FakeAbyss()
        self.metabot = FakeMetaBot()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in NC_HOSTS:
            return self.nc(request)
        if request.url.host == ABYSS_HOST:
            return self.abyss(request)
        if request.url.host == METABOT_HOST:
            return self.metabot(request)
        if request.url.host == "bot":
            return self.bot(request)
        path = request.url.path.removeprefix("/api/v10")
        self.calls.append(f"{request.method} {path}")
        if path == "/oauth2/token":
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            form = parse_qs(request.content.decode())
            assert form["code_verifier"][0]
            return httpx.Response(200, json={"access_token": "discord-token", "token_type": "Bearer"})
        if path == "/oauth2/token/revoke":
            return httpx.Response(200)
        assert request.headers["authorization"] == "Bearer discord-token"
        if path == "/users/@me":
            return httpx.Response(200, json={"id": str(self.user), "username": f"u{self.user}",
                                             "global_name": "Testname", "avatar": "abc123"})
        if path == f"/users/@me/guilds/{GUILD}/member":
            if self.user not in self.roles:
                return httpx.Response(404, json={"message": "Unknown Guild"})
            return httpx.Response(200, json={"roles": [str(r) for r in self.roles[self.user]]})
        return httpx.Response(404)


@pytest.fixture(autouse=True)
def no_background_collector(monkeypatch):
    """Der Sammler der BiS-Listen und der Abruf der Parses laufen im Test nicht neben dem Hub her; test_bis.py
    und test_parses.py rufen ihre Takte selbst auf. Sonst schreiben zwei gleichzeitig in dieselbe Datenbank."""
    async def idle(self) -> None:
        return None
    monkeypatch.setattr(BisCollector, "run", idle)
    monkeypatch.setattr(ParseFetcher, "run", idle)
    monkeypatch.setattr(HallOfFame, "run", idle)
    monkeypatch.setattr(AbyssExtras, "run", idle)
    monkeypatch.setattr(ItemFetcher, "run", idle)


@pytest.fixture
def database_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{tmp_path}/hub.db"
    migrate(url)
    yield url
    if url.startswith("postgresql"):
        import asyncio

        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        async def _clean() -> None:
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                await conn.execute(text("DROP TABLE IF EXISTS comparisons, character_days, characters, run_characters, "
                                        "runs, device_pairings, devices, sessions, users, alembic_version"))
            await engine.dispose()
        asyncio.run(_clean())


@pytest.fixture
def fake() -> FakeDiscord:
    return FakeDiscord()


@pytest.fixture
def make_client(database_url, fake, tmp_path):
    def _make(**overrides) -> TestClient:
        values = dict(database_url=database_url, hub_base_url=BASE, hub_secret_key="test-geheimnis",
                      discord_client_id="cid", discord_client_secret="csecret",
                      hub_admin_ids=f"{ADMIN}", hub_guild_id=str(GUILD), hub_member_role_id=str(ROLE),
                      # explizit, sonst greifen HUB_WEB_DIR/HUB_DATA_DIR aus der Umgebung (im Image gesetzt)
                      hub_web_dir=None, hub_data_dir=str(tmp_path / "data"),
                      # Charakterdaten nur in den Tests, die es einschalten (test_characters.py)
                      hub_aion2_enabled=False, hub_aion2_pause=0)
        settings = Settings(**{**values, **overrides})
        app = create_app(settings, http=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
        return TestClient(app, base_url=BASE, follow_redirects=False)
    return _make


@pytest.fixture
def client(make_client):
    with make_client() as c:
        yield c


def start_login(client: TestClient, next: str | None = None) -> dict[str, str]:
    r = client.get("/api/auth/login", params={"next": next} if next else {})
    assert r.status_code == 302
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def log_in(client: TestClient, next: str | None = None) -> httpx.Response:
    q = start_login(client, next)
    return client.get("/api/auth/callback", params={"code": "c0de", "state": q["state"]})


@pytest.fixture
def as_user(make_client, fake):
    """Neuer Browser, angemeldet als `discord_id` (ADMIN, MEMBER, …)."""
    clients = []

    def _login(discord_id: int) -> TestClient:
        c = make_client()
        c.__enter__()
        clients.append(c)
        fake.user = discord_id
        log_in(c)
        return c
    yield _login
    for c in clients:
        c.__exit__(None, None, None)
