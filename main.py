import asyncio
import os
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from utils import make_embed

load_dotenv()

COGS_DIR = Path(__file__).parent / "cogs"


class ModularBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.members = True

        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self) -> None:
        COGS_DIR.mkdir(exist_ok=True)
        for file in sorted(COGS_DIR.glob("*.py")):
            if not file.name.startswith("_"):
                ext_name = f"cogs.{file.stem}"
                await self.load_extension(ext_name)
                print(f"[Module Loaded] {ext_name}")

        await self.tree.sync()
        print("[Slash Commands Synced]")

    async def on_ready(self) -> None:
        print(f"Logged in as {self.user} (ID: {self.user.id})")


bot = ModularBot()


@bot.tree.command(name="ping", description="Check the bot's latency.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(bot.latency * 1000)
    embed = make_embed(
        title="Pong!",
        description=f"WebSocket latency: **{latency_ms}ms**",
    )
    await interaction.response.send_message(embed=embed)


# --- Runtime Module Management Commands ---
module_group = app_commands.Group(
    name="module",
    description="Dynamically load, unload, or reload bot modules.",
    default_permissions=discord.Permissions(administrator=True),
)


@module_group.command(name="list", description="List all available and loaded modules.")
async def module_list(interaction: discord.Interaction) -> None:
    available = [f.stem for f in sorted(COGS_DIR.glob("*.py")) if not f.name.startswith("_")]
    loaded = [ext.removeprefix("cogs.") for ext in bot.extensions]

    lines = []
    for mod in available:
        status = "Loaded" if mod in loaded else "Unloaded"
        lines.append(f"• `{mod}` — **{status}**")

    embed = make_embed(
        title="Bot Modules",
        description="\n".join(lines) if lines else "No modules found in `cogs/`.",
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@module_group.command(name="load", description="Load a module from the cogs folder.")
@app_commands.describe(name="Module filename without .py (e.g., server_sync)")
async def module_load(interaction: discord.Interaction, name: str) -> None:
    try:
        await bot.load_extension(f"cogs.{name}")
        await bot.tree.sync()
        embed = make_embed(title="Module Loaded", description=f"Successfully loaded `{name}`.")
    except Exception as e:
        embed = make_embed(title="Load Failed", description=f"Could not load `{name}`:\n```{e}```")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@module_group.command(name="unload", description="Unload an active module.")
@app_commands.describe(name="Module filename without .py (e.g., server_sync)")
async def module_unload(interaction: discord.Interaction, name: str) -> None:
    try:
        await bot.unload_extension(f"cogs.{name}")
        await bot.tree.sync()
        embed = make_embed(title="Module Unloaded", description=f"Successfully unloaded `{name}`.")
    except Exception as e:
        embed = make_embed(title="Unload Failed", description=f"Could not unload `{name}`:\n```{e}```")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@module_group.command(name="reload", description="Reload a module to apply code changes.")
@app_commands.describe(name="Module filename without .py (e.g., server_sync)")
async def module_reload(interaction: discord.Interaction, name: str) -> None:
    try:
        await bot.reload_extension(f"cogs.{name}")
        await bot.tree.sync()
        embed = make_embed(title="Module Reloaded", description=f"Successfully reloaded `{name}`.")
    except Exception as e:
        embed = make_embed(title="Reload Failed", description=f"Could not reload `{name}`:\n```{e}```")
    await interaction.response.send_message(embed=embed, ephemeral=True)


bot.tree.add_command(module_group)


async def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is missing from your .env file.")
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())