import asyncio
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed

STATE_FILE = Path(__file__).parent.parent / "data" / "sync_state.json"
WEBHOOK_NAME = "ServerSync Mirror"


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
        # Cache destination webhooks by target_channel_id
        self.webhook_cache: dict[int, discord.Webhook] = {}
        # Track our own webhook IDs to prevent mirror loops
        self.own_webhook_ids: set[int] = set()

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

    def _sanitize_webhook_username(self, author: discord.abc.User) -> str:
        """Format author name to satisfy Discord's webhook username rules (1-80 chars, no 'discord'/'clyde')."""
        name = author.display_name or author.name or "User"
        for forbidden in ("discord", "clyde"):
            idx = name.lower().find(forbidden)
            while idx != -1:
                name = name[: idx + 1] + "\u200b" + name[idx + 1 :]
                idx = name.lower().find(forbidden, idx + 2)
        return name[:80] or "User"

    async def _get_or_create_webhook(
        self, channel: discord.TextChannel
    ) -> discord.Webhook | None:
        cached = self.webhook_cache.get(channel.id)
        if cached:
            return cached

        try:
            webhooks = await channel.webhooks()
            for wh in webhooks:
                if wh.user and wh.user.id == self.bot.user.id and wh.token:
                    self.webhook_cache[channel.id] = wh
                    self.own_webhook_ids.add(wh.id)
                    return wh

            wh = await channel.create_webhook(name=WEBHOOK_NAME)
            self.webhook_cache[channel.id] = wh
            self.own_webhook_ids.add(wh.id)
            return wh
        except discord.Forbidden:
            print(
                f"[ServerSync] Missing 'Manage Webhooks' permission in "
                f"#{channel.name} ({channel.guild.name})."
            )
            return None
        except Exception as e:
            print(f"[ServerSync] Failed to get/create webhook for #{channel.name}: {e}")
            return None

    async def _build_message_parts(
        self, message: discord.Message, target_guild: discord.Guild
    ) -> tuple[str, list[discord.File], list[discord.Embed]]:
        """Extract plain text, files/images/stickers, and original rich embeds."""
        text_parts: list[str] = []
        files: list[discord.File] = []
        rich_embeds: list[discord.Embed] = []

        # 1. Text content (including system messages such as pins/joins)
        if message.content:
            text_parts.append(message.content)
        elif message.type not in (
            discord.MessageType.default,
            discord.MessageType.reply,
        ):
            if message.system_content:
                text_parts.append(message.system_content)

        # Gather attachments, embeds, and stickers from the message and any forwarded snapshots
        all_attachments = list(message.attachments)
        all_embeds = list(message.embeds)
        all_stickers = list(message.stickers)

        for snapshot in getattr(message, "message_snapshots", []):
            if snapshot.content:
                text_parts.append(snapshot.content)
            all_attachments.extend(snapshot.attachments)
            all_embeds.extend(snapshot.embeds)
            all_stickers.extend(snapshot.stickers)

        # 2. Re-upload attachments (images, videos, audio, documents) directly as files
        max_bytes = target_guild.filesize_limit
        for att in all_attachments:
            if len(files) < 10 and att.size <= max_bytes:
                try:
                    file_obj = await att.to_file(spoiler=att.is_spoiler())
                    files.append(file_obj)
                    continue
                except Exception:
                    pass
            # Fallback to direct URL if oversized for target server or download failed
            text_parts.append(att.url)

        # 3. Copy stickers as image files where possible
        for sticker in all_stickers:
            if (
                len(files) < 10
                and sticker.format != discord.StickerFormatType.lottie
            ):
                try:
                    raw = await sticker.read()
                    ext = (
                        "gif"
                        if sticker.format == discord.StickerFormatType.gif
                        else "png"
                    )
                    files.append(
                        discord.File(io.BytesIO(raw), filename=f"{sticker.name}.{ext}")
                    )
                    continue
                except Exception:
                    pass
            text_parts.append(f"*[Sticker: {sticker.name}]*")

        # 4. Preserve embeds ONLY if they were actual rich embeds originally
        # (Auto-generated link/GIF unfurls will unfurl naturally from URLs in content)
        if not message.flags.suppress_embeds:
            for embed in all_embeds:
                if embed.type == "rich" and len(rich_embeds) < 10:
                    rich_embeds.append(discord.Embed.from_dict(embed.to_dict()))

        combined_text = "\n".join(part for part in text_parts if part).strip()

        # Ensure webhook never fails with an empty payload
        if not combined_text and not files and not rich_embeds:
            combined_text = "*[Unsupported message content]*"

        return combined_text, files, rich_embeds

    async def _send_mirrored_message(
        self, message: discord.Message, dst_channel: discord.TextChannel
    ) -> bool:
        webhook = await self._get_or_create_webhook(dst_channel)
        if not webhook:
            return False

        username = self._sanitize_webhook_username(message.author)
        avatar_url = message.author.display_avatar.url
        content, files, embeds = await self._build_message_parts(
            message, dst_channel.guild
        )

        # Split messages exceeding 2000 chars (e.g., Nitro messages) into chunks
        chunks = (
            [content[i : i + 2000] for i in range(0, len(content), 2000)]
            if content
            else [None]
        )

        try:
            for idx, chunk in enumerate(chunks):
                chunk_files = files if idx == 0 else []
                chunk_embeds = embeds if idx == 0 else []

                for attempt in range(2):
                    try:
                        await webhook.send(
                            content=chunk,
                            username=username,
                            avatar_url=avatar_url,
                            files=chunk_files,
                            embeds=chunk_embeds,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                        break
                    except discord.NotFound:
                        # Webhook was deleted externally; recreate once and retry
                        self.webhook_cache.pop(dst_channel.id, None)
                        self.own_webhook_ids.discard(webhook.id)
                        for f in chunk_files:
                            f.fp.seek(0)
                        webhook = await self._get_or_create_webhook(dst_channel)
                        if not webhook or attempt == 1:
                            return False
            return True
        except discord.Forbidden:
            print(
                f"[ServerSync] Missing permissions to send via webhook in #{dst_channel.name}."
            )
            return False
        except Exception as e:
            print(f"[ServerSync] Failed to mirror message {message.id}: {e}")
            return False
        finally:
            for f in files:
                f.close()

    async def _run_backfill(
        self, source_guild_id: int, target_guild_id: int, start_dt: datetime
    ) -> None:
        await self.bot.wait_until_ready()
        source_guild = self.bot.get_guild(source_guild_id)
        target_guild = self.bot.get_guild(target_guild_id)

        if not source_guild or not target_guild:
            return

        target_channels_by_name = {
            ch.name: ch for ch in target_guild.text_channels
        }

        for src_channel in source_guild.text_channels:
            if str(source_guild_id) not in self.active_syncs:
                return

            dst_channel = target_channels_by_name.get(src_channel.name)
            if not dst_channel:
                continue

            last_id = self.last_message_ids.get(src_channel.id)
            after_cursor = discord.Object(id=last_id) if last_id else start_dt

            try:
                async for msg in src_channel.history(
                    limit=None, after=after_cursor, oldest_first=True
                ):
                    if str(source_guild_id) not in self.active_syncs:
                        return
                    if (
                        msg.author.id == self.bot.user.id
                        or msg.webhook_id in self.own_webhook_ids
                    ):
                        continue

                    await self._send_mirrored_message(msg, dst_channel)
                    self.last_message_ids[src_channel.id] = msg.id
                    # Pacing delay to stay safely within webhook rate limits
                    await asyncio.sleep(0.45)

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

        if str(source_guild_id) in self.active_syncs:
            self.active_syncs[str(source_guild_id)]["backfill_done"] = True
            self._save_state()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (
            not message.guild
            or message.author.id == self.bot.user.id
            or message.webhook_id in self.own_webhook_ids
        ):
            return

        cfg = self.active_syncs.get(str(message.guild.id))
        if not cfg:
            return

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

        sent = await self._send_mirrored_message(message, dst_channel)
        if sent:
            self.last_message_ids[message.channel.id] = message.id
            self._save_state()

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

        if not target_guild.me.guild_permissions.manage_webhooks:
            embed = make_embed(
                title="Missing Webhook Permission",
                description=(
                    f"I need the **Manage Webhooks** permission in **{target_guild.name}** "
                    "to mirror usernames, avatars, and media."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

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

        src_id = interaction.guild.id
        if src_id in self.backfill_tasks:
            self.backfill_tasks[src_id].cancel()

        for ch in interaction.guild.text_channels:
            self.live_ready_channels.discard(ch.id)
            self.last_message_ids.pop(ch.id, None)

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

        self.active_syncs[str(src_id)] = {
            "source_guild_name": interaction.guild.name,
            "target_guild_id": str(target_id),
            "target_guild_name": target_guild.name,
            "start_date": parsed_dt.isoformat(),
            "backfill_done": False,
        }
        self._save_state()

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
                "Historical messages are transferring via webhooks now. Once caught up, "
                "new messages will continue syncing live until you run `/sync stop`."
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