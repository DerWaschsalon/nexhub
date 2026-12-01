"""Modul Beute: was Bosse fallen lassen, gezählt aus den Runs, und das Inventar der eigenen Charaktere mit
Marktpreisen (market.py)."""
from __future__ import annotations

from collections.abc import Coroutine
from typing import Any

from starlette.datastructures import State

from ...module import ApiModule, Runtime
from . import inventory, routes
from .items import ItemFetcher
from .market import MarketFetcher


def start(state: State, runtime: Runtime) -> list[Coroutine[Any, Any, None]]:
    return [ItemFetcher(runtime.sessionmaker, runtime.http).run(),
            MarketFetcher(runtime.sessionmaker, runtime.http).run()]


MODULE = ApiModule("loot", (routes.router, inventory.router), requires=("logs",), start=start)
