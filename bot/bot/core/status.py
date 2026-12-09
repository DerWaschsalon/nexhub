"""Status des Bots in Discord („Hört gerade …“), einer für alle Server."""

from __future__ import annotations

import discord

IDLE_STATUS = "/play"
STATUS_MAX = 128  # Grenze von Discord


def listening(text: str) -> discord.Activity:
    return discord.Activity(type=discord.ActivityType.listening, name=text[:STATUS_MAX])
