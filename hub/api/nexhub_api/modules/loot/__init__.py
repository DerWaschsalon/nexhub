"""Modul Beute: was Bosse fallen lassen, gezählt aus den Runs."""
from __future__ import annotations

from collections.abc import Coroutine
from typing import Any

from starlette.datastructures import State

from ...module import ApiModule, Runtime
from . import routes
from .items import ItemFetcher


def start(state: State, runtime: Runtime) -> list[Coroutine[Any, Any, None]]:
    return [ItemFetcher(runtime.sessionmaker, runtime.http).run()]


MODULE = ApiModule("loot", (routes.router,), requires=("logs",), start=start)
