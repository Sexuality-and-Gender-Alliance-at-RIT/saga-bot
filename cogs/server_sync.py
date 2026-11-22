import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed

STATE_FILE = Path(__file__).parent.parent / "data" / "sync_state.json"


class ServerSync(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Key: str(source_guild_id) -> config dict
        self.active_syncs: dict[str, dict] = {}
        # Key: source_guild_id -> asyncio.Task
        self.backfill_tasks: dict[int, asyncio.Task] = {}
        # Tracks channels finished with historical backfill: set of source_channel_id
        self.live_ready_channels: set[int] = set()
        # Tracks last forwarded message ID per source_channel_id to prevent duplicates
        self.last_message_ids: dict[int, int] = {}

        self._load_state()

    def _load_state(self) -> None:
        if STATE_FILE.exists():
            try:
                data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                self.active_syncs = data.get("active_syncs", {})
                self.last_message_ids = {
                    int(k): int(v) for k, v in data.get("last_message_ids", {}).items()
                }
            except Exception as e:
                print(f"[ServerSync] Failed to load state: {e}")

    def _save_state(self) -> None:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active_syncs": self.active_syncs,
            "last_message_ids": {str(k): v for k, v in self.last_message_ids.items()},
        }
        STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        # Resume any active syncs that were running before a bot restart
        for src_id_str, cfg in list(self.active_syncs.items()):
            src_id = int(src_id_str)
            if src_id not in self.backfill_tasks:
                start_dt = datetime.fromisoformat(cfg["start_date"])
                task = asyncio.create_task(
                    self._run_backfill(src_id, int(cfg["target_guild_id"]), start_dt)
                )
                self.backfill_tasks[src_id] = task

    def cog_unload(self) -> None:
        for task in self.backfill_tasks.values():
            task.cancel()

    def _format_mirrored_message(self, message: discord.Message) -> discord.Embed:
        description = message.content[:4096] if message.content else None
        embed = make_embed(
            description=description,
            timestamp=message.created_at,
        )
        embed.set_author(
            name=f"{message.author.display_name} (@{message.author.name})",
            icon_url=message.author.display_avatar.url,
        )
        embed.set_footer(text=f"#{message.channel.name} • Original ID: {message.id}")

        if message.attachments:
            image_attached = False
            extra_files = []
            for att in message.attachments:
                is_image = att.content_type and att.content_type.startswith("image/")
                if is_image and not image_attached:
                    embed.set_image(url=att.url)
                    image_attached = True
                else:
                    extra_files.append(f"[{att.filename}]({att.url})")

            if extra_files:
                embed.add_field(
                    name="Attachments",
                    value="\n".join(extra_files)[:1024],
                    inline=False,
                )

        if not embed.description and not embed.image and not embed.fields:
            if message.stickers:
                names = ", ".join(s.name for s in message.stickers)
                embed.description = f"*[Sent sticker: {names}]*"
            else:
                embed.description = "*[Non-text message]*"

        return embed

    async def _run_backfill(
        self, source_guild_id: int, target_guild_id: int, start_dt: datetime
    ) -> None:
        await self.bot.wait_until_ready()
        source_guild = self.bot.get_guild(source_guild_id)
        target_guild = self.bot.get_guild(target_guild_id)

        if not source_guild or not target_guild:
            return

        # Map target text channels by exact name
        target_channels_by_name = {
            ch.name: ch for ch in target_guild.text_channels
        }

        for src_channel in source_guild.text_channels:
            # Stop immediately if sync was cancelled
            if str(source_guild_id) not in self.active_syncs:
                return

            dst_channel = target_channels_by_name.get(src_channel.name)
            if not dst_channel:
                continue

            # Determine cutoff: either the last synced message ID or the start date
            last_id = self.last_message_ids.get(src_channel.id)
            after_cursor = discord.Object(id=last_id) if last_id else start_dt

            try:
                async for msg in src_channel.history(
                    limit=None, after=after_cursor, oldest_first=True
                ):
                    if str(source_guild_id) not in self.active_syncs:
                        return
                    if msg.author.id == self.bot.user.id:
                        continue

                    embed = self._format_mirrored_message(msg)
                    await dst_channel.send(embed=embed)

                    self.last_message_ids[src_channel.id] = msg.id
                    # Small pacing delay to keep rate limits smooth
                    await asyncio.sleep(0.35)

                # Mark channel ready for real-time listener once history catches up
                self.live_ready_channels.add(src_channel.id)
                self._save_state()

            except discord.Forbidden:
                print(
                    f"[ServerSync] Missing permissions for #{src_channel.name} "
                    f"({source_guild.name} -> {target_guild.name})"
                )
            except asyncio.CancelledError:
                return
            except Exception as e:
                print(f"[ServerSync] Error syncing #{src_channel.name}: {e}")

        # Mark backfill phase complete in saved config
        if str(source_guild_id) in self.active_syncs:
            self.active_syncs[str(source_guild_id)]["backfill_done"] = True
            self._save_state()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not message.guild or message.author.id == self.bot.user.id:
            return

        cfg = self.active_syncs.get(str(message.guild.id))
        if not cfg:
            return

        # Only forward live if this channel has completed its historical catch-up
        if message.channel.id not in self.live_ready_channels:
            return

        last_id = self.last_message_ids.get(message.channel.id, 0)
        if message.id <= last_id:
            return

        target_guild = self.bot.get_guild(int(cfg["target_guild_id"]))
        if not target_guild:
            return

        dst_channel = discord.utils.get(
            target_guild.text_channels, name=message.channel.name
        )
        if not dst_channel:
            return

        try:
            embed = self._format_mirrored_message(message)
            await dst_channel.send(embed=embed)
            self.last_message_ids[message.channel.id] = message.id
            self._save_state()
        except discord.Forbidden:
            pass

    # --- Slash Commands ---
    sync_group = app_commands.Group(
        name="sync",
        description="Transfer messages and keep matching channels synced with another server.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @sync_group.command(
        name="start",
        description="Transfer messages from a date until now, then keep matching channels live-synced.",
    )
    @app_commands.describe(
        target_server_id="The Server ID of the destination server.",
        start_date="Start date in UTC (YYYY-MM-DD or YYYY-MM-DD HH:MM).",
    )
    async def sync_start(
        self,
        interaction: discord.Interaction,
        target_server_id: str,
        start_date: str,
    ) -> None:
        if not interaction.guild:
            embed = make_embed(
                title="Server Only",
                description="This command must be run inside the source server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        # Validate target server ID
        try:
            target_id = int(target_server_id.strip())
        except ValueError:
            embed = make_embed(
                title="Invalid Server ID",
                description="Please provide a valid numeric Discord Server ID.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if target_id == interaction.guild.id:
            embed = make_embed(
                title="Invalid Destination",
                description="The destination server must be different from the current server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        target_guild = self.bot.get_guild(target_id)
        if not target_guild:
            embed = make_embed(
                title="Destination Server Not Found",
                description=(
                    f"I am not in server `{target_id}`, or the ID is incorrect. "
                    "Invite me to the destination server first."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        # Parse start date (UTC)
        parsed_dt: datetime | None = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed_dt = datetime.strptime(start_date.strip(), fmt).replace(
                    tzinfo=timezone.utc
                )
                break
            except ValueError:
                continue

        if not parsed_dt:
            embed = make_embed(
                title="Invalid Date Format",
                description="Use `YYYY-MM-DD` (e.g., `2026-01-15`) or `YYYY-MM-DD HH:MM` in UTC.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        # Cancel any existing sync task on this source server
        src_id = interaction.guild.id
        if src_id in self.backfill_tasks:
            self.backfill_tasks[src_id].cancel()

        for ch in interaction.guild.text_channels:
            self.live_ready_channels.discard(ch.id)
            self.last_message_ids.pop(ch.id, None)

        # Find matching channel names
        target_names = {ch.name for ch in target_guild.text_channels}
        matched = [
            f"#{ch.name}"
            for ch in interaction.guild.text_channels
            if ch.name in target_names
        ]

        if not matched:
            embed = make_embed(
                title="No Matching Channels",
                description=(
                    f"No text channels in **{interaction.guild.name}** share an exact name "
                    f"with channels in **{target_guild.name}**."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        # Register sync state
        self.active_syncs[str(src_id)] = {
            "source_guild_name": interaction.guild.name,
            "target_guild_id": str(target_id),
            "target_guild_name": target_guild.name,
            "start_date": parsed_dt.isoformat(),
            "backfill_done": False,
        }
        self._save_state()

        # Start background backfill + live sync transition
        task = asyncio.create_task(self._run_backfill(src_id, target_id, parsed_dt))
        self.backfill_tasks[src_id] = task

        channel_preview = ", ".join(matched[:15])
        if len(matched) > 15:
            channel_preview += f" *(+{len(matched) - 15} more)*"

        embed = make_embed(
            title="Server Sync Started",
            description=(
                f"**Source:** {interaction.guild.name}\n"
                f"**Destination:** {target_guild.name} (`{target_id}`)\n"
                f"**From (UTC):** `{parsed_dt.strftime('%Y-%m-%d %H:%M UTC')}`\n"
                f"**Matched Channels ({len(matched)}):** {channel_preview}\n\n"
                "Historical messages are transferring now. Once caught up, new messages "
                "will continue syncing live until you run `/sync stop`."
            ),
        )
        await interaction.response.send_message(embed=embed)

    @sync_group.command(
        name="stop",
        description="Stop transferring and live-syncing messages from this server.",
    )
    async def sync_stop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        src_id = interaction.guild.id
        cfg = self.active_syncs.pop(str(src_id), None)

        if src_id in self.backfill_tasks:
            self.backfill_tasks.pop(src_id).cancel()

        for ch in interaction.guild.text_channels:
            self.live_ready_channels.discard(ch.id)
            self.last_message_ids.pop(ch.id, None)

        self._save_state()

        if cfg:
            embed = make_embed(
                title="Server Sync Stopped",
                description=(
                    f"Stopped syncing messages from **{interaction.guild.name}** "
                    f"to **{cfg['target_guild_name']}**."
                ),
            )
        else:
            embed = make_embed(
                title="No Active Sync",
                description="There is currently no active transfer or live sync running for this server.",
            )
        await interaction.response.send_message(embed=embed)

    @sync_group.command(
        name="status",
        description="Check the status of active server transfers and live syncs.",
    )
    async def sync_status(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        cfg = self.active_syncs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Sync Status",
                description="No active sync configured for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        phase = (
            "Live Syncing (History Complete)"
            if cfg.get("backfill_done")
            else "Transferring Historical Messages..."
        )
        embed = make_embed(
            title="Sync Status",
            description=(
                f"**Destination:** {cfg['target_guild_name']} (`{cfg['target_guild_id']}`)\n"
                f"**Start Date:** `{cfg['start_date']}`\n"
                f"**Current Phase:** {phase}\n"
                f"**Channels Live-Ready:** {len(self.live_ready_channels)}"
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ServerSync(bot))