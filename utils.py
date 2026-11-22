from datetime import datetime
import discord

ACCENT_COLOR = discord.Color(0xD17BFF)


def make_embed(
    title: str | None = None,
    description: str | None = None,
    timestamp: datetime | None = None,
) -> discord.Embed:
    """Create a standard bot embed with the #d17bff accent color."""
    return discord.Embed(
        title=title,
        description=description,
        color=ACCENT_COLOR,
        timestamp=timestamp,
    )