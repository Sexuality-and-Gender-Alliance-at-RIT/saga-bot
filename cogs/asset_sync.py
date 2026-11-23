import asyncio
import io
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed


class AssetSync(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Key: source_guild_id -> asyncio.Task
        self.active_tasks: dict[int, asyncio.Task] = {}
        # Key: source_guild_id -> progress/status dictionary
        self.progress: dict[int, dict] = {}

    def cog_unload(self) -> None:
        for task in self.active_tasks.values():
            task.cancel()

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        embed = make_embed(
            title="Asset Sync Error",
            description=f"Something went wrong:\n```{error}```",
        )
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    def _has_expression_permission(self, guild: discord.Guild) -> bool:
        perms = guild.me.guild_permissions
        return bool(
            getattr(perms, "manage_emojis_and_stickers", False)
            or getattr(perms, "create_expressions", False)
        )

    async def _run_transfer(
        self,
        source_guild_id: int,
        target_guild_id: int,
        notify_channel_id: int,
        include_emojis: bool,
        include_stickers: bool,
    ) -> None:
        await self.bot.wait_until_ready()
        source_guild = self.bot.get_guild(source_guild_id)
        target_guild = self.bot.get_guild(target_guild_id)

        if not source_guild or not target_guild:
            self.active_tasks.pop(source_guild_id, None)
            self.progress.pop(source_guild_id, None)
            return

        state = self.progress[source_guild_id]
        cancelled = False

        try:
            # 1. Copy Emojis
            if include_emojis:
                state["phase"] = "Copying Emojis..."
                src_emojis = await source_guild.fetch_emojis()
                dst_emojis = await target_guild.fetch_emojis()

                existing_emoji_names = {e.name.lower() for e in dst_emojis}
                static_used = sum(1 for e in dst_emojis if not e.animated)
                animated_used = sum(1 for e in dst_emojis if e.animated)
                emoji_cap = target_guild.emoji_limit

                state["emojis_total"] = len(src_emojis)

                for emoji in src_emojis:
                    if emoji.name.lower() in existing_emoji_names:
                        state["emojis_skipped_dup"] += 1
                        continue

                    if emoji.animated and animated_used >= emoji_cap:
                        state["emojis_skipped_limit"] += 1
                        continue
                    if not emoji.animated and static_used >= emoji_cap:
                        state["emojis_skipped_limit"] += 1
                        continue

                    try:
                        image_bytes = await emoji.read()
                        await target_guild.create_custom_emoji(
                            name=emoji.name,
                            image=image_bytes,
                            reason=f"Copied from {source_guild.name}",
                        )
                        existing_emoji_names.add(emoji.name.lower())
                        if emoji.animated:
                            animated_used += 1
                        else:
                            static_used += 1
                        state["emojis_copied"] += 1
                        # Pace uploads to stay within Discord's emoji creation rate limits
                        await asyncio.sleep(1.5)
                    except discord.HTTPException as e:
                        if e.code == 30008:  # Maximum number of emojis reached
                            state["emojis_skipped_limit"] += 1
                        else:
                            state["emojis_failed"] += 1
                            await asyncio.sleep(2.0)
                    except Exception:
                        state["emojis_failed"] += 1

            # 2. Copy Stickers
            if include_stickers:
                state["phase"] = "Copying Stickers..."
                src_stickers = await source_guild.fetch_stickers()
                dst_stickers = await target_guild.fetch_stickers()

                existing_sticker_names = {s.name.lower() for s in dst_stickers}
                stickers_used = len(dst_stickers)
                sticker_cap = target_guild.sticker_limit

                state["stickers_total"] = len(src_stickers)

                for sticker in src_stickers:
                    if sticker.name.lower() in existing_sticker_names:
                        state["stickers_skipped_dup"] += 1
                        continue

                    # Discord's bot API does not allow uploading Lottie JSON stickers
                    if sticker.format == discord.StickerFormatType.lottie:
                        state["stickers_skipped_lottie"] += 1
                        continue

                    if stickers_used >= sticker_cap:
                        state["stickers_skipped_limit"] += 1
                        continue

                    try:
                        raw_bytes = await sticker.read()
                        ext = (
                            "gif"
                            if sticker.format == discord.StickerFormatType.gif
                            else "png"
                        )
                        file_obj = discord.File(
                            io.BytesIO(raw_bytes),
                            filename=f"{sticker.name}.{ext}",
                        )
                        related_emoji = sticker.emoji or "⭐"
                        description = (sticker.description or sticker.name)[:100]

                        await target_guild.create_sticker(
                            name=sticker.name,
                            description=description,
                            emoji=related_emoji,
                            file=file_obj,
                            reason=f"Copied from {source_guild.name}",
                        )
                        existing_sticker_names.add(sticker.name.lower())
                        stickers_used += 1
                        state["stickers_copied"] += 1
                        await asyncio.sleep(1.5)
                    except discord.HTTPException as e:
                        if e.code == 30039:  # Maximum number of stickers reached
                            state["stickers_skipped_limit"] += 1
                        else:
                            state["stickers_failed"] += 1
                            await asyncio.sleep(2.0)
                    except Exception:
                        state["stickers_failed"] += 1

        except asyncio.CancelledError:
            cancelled = True
        finally:
            self.active_tasks.pop(source_guild_id, None)

        if cancelled:
            return

        # Build completion summary embed
        lines: list[str] = [
            f"**Source:** {source_guild.name}",
            f"**Destination:** {target_guild.name} (`{target_guild.id}`)",
        ]

        if include_emojis:
            emoji_notes = []
            if state["emojis_skipped_dup"]:
                emoji_notes.append(f"{state['emojis_skipped_dup']} already existed")
            if state["emojis_skipped_limit"]:
                emoji_notes.append(f"{state['emojis_skipped_limit']} hit server slot limit")
            if state["emojis_failed"]:
                emoji_notes.append(f"{state['emojis_failed']} failed")
            note_str = f" *({', '.join(emoji_notes)})*" if emoji_notes else ""
            lines.append(
                f"\n**Emojis Copied:** **{state['emojis_copied']}** / {state['emojis_total']}{note_str}"
            )

        if include_stickers:
            sticker_notes = []
            if state["stickers_skipped_dup"]:
                sticker_notes.append(f"{state['stickers_skipped_dup']} already existed")
            if state["stickers_skipped_lottie"]:
                sticker_notes.append(f"{state['stickers_skipped_lottie']} Lottie unsupported by API")
            if state["stickers_skipped_limit"]:
                sticker_notes.append(f"{state['stickers_skipped_limit']} hit server slot limit")
            if state["stickers_failed"]:
                sticker_notes.append(f"{state['stickers_failed']} failed")
            note_str = f" *({', '.join(sticker_notes)})*" if sticker_notes else ""
            lines.append(
                f"**Stickers Copied:** **{state['stickers_copied']}** / {state['stickers_total']}{note_str}"
            )

        notify_channel = source_guild.get_channel(notify_channel_id)
        if isinstance(notify_channel, discord.TextChannel):
            embed = make_embed(
                title="Emoji & Sticker Copy Complete",
                description="\n".join(lines),
            )
            try:
                await notify_channel.send(embed=embed)
            except discord.Forbidden:
                pass

        self.progress.pop(source_guild_id, None)

    # --- Slash Commands ---
    assets_group = app_commands.Group(
        name="assets",
        description="Copy custom emojis and stickers to another server.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @assets_group.command(
        name="copy",
        description="Copy all emojis and stickers from this server to another server.",
    )
    @app_commands.describe(
        target_server_id="The Server ID of the destination server.",
        include_emojis="Whether to copy custom emojis (default: True).",
        include_stickers="Whether to copy custom stickers (default: True).",
    )
    async def assets_copy(
        self,
        interaction: discord.Interaction,
        target_server_id: str,
        include_emojis: bool = True,
        include_stickers: bool = True,
    ) -> None:
        if not interaction.guild:
            embed = make_embed(
                title="Server Only",
                description="This command must be run inside the source server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not include_emojis and not include_stickers:
            embed = make_embed(
                title="Nothing Selected",
                description="Enable at least one of `include_emojis` or `include_stickers`.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if interaction.guild.id in self.active_tasks:
            embed = make_embed(
                title="Transfer Already Running",
                description="An emoji/sticker transfer is already in progress for this server. Use `/assets status` or `/assets stop`.",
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

        if not self._has_expression_permission(target_guild):
            embed = make_embed(
                title="Missing Destination Permission",
                description=(
                    f"I need the **Create Expressions** / **Manage Emojis and Stickers** "
                    f"permission in **{target_guild.name}** to upload emojis and stickers."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        src_id = interaction.guild.id
        self.progress[src_id] = {
            "target_guild_id": str(target_id),
            "target_guild_name": target_guild.name,
            "phase": "Starting...",
            "include_emojis": include_emojis,
            "include_stickers": include_stickers,
            "emojis_total": len(interaction.guild.emojis) if include_emojis else 0,
            "emojis_copied": 0,
            "emojis_skipped_dup": 0,
            "emojis_skipped_limit": 0,
            "emojis_failed": 0,
            "stickers_total": len(interaction.guild.stickers) if include_stickers else 0,
            "stickers_copied": 0,
            "stickers_skipped_dup": 0,
            "stickers_skipped_lottie": 0,
            "stickers_skipped_limit": 0,
            "stickers_failed": 0,
        }

        task = asyncio.create_task(
            self._run_transfer(
                src_id,
                target_id,
                interaction.channel_id,
                include_emojis,
                include_stickers,
            )
        )
        self.active_tasks[src_id] = task

        items_summary = []
        if include_emojis:
            items_summary.append(f"**{len(interaction.guild.emojis)}** emojis")
        if include_stickers:
            items_summary.append(f"**{len(interaction.guild.stickers)}** stickers")

        embed = make_embed(
            title="Emoji & Sticker Copy Started",
            description=(
                f"**Source:** {interaction.guild.name}\n"
                f"**Destination:** {target_guild.name} (`{target_id}`)\n"
                f"**Queued:** {' and '.join(items_summary)}\n\n"
                "Copying assets in the background while respecting Discord upload rate limits. "
                "Existing names will be skipped automatically, and a summary will be posted here when finished."
            ),
        )
        await interaction.response.send_message(embed=embed)

    @assets_group.command(
        name="status",
        description="Check the progress of an ongoing emoji and sticker copy.",
    )
    async def assets_status(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        state = self.progress.get(interaction.guild.id)
        if not state or interaction.guild.id not in self.active_tasks:
            embed = make_embed(
                title="Asset Sync Status",
                description="No emoji or sticker transfer is currently running for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        lines = [
            f"**Destination:** {state['target_guild_name']} (`{state['target_guild_id']}`)",
            f"**Current Phase:** {state['phase']}",
        ]
        if state["include_emojis"]:
            lines.append(
                f"**Emojis Copied:** {state['emojis_copied']} / {state['emojis_total']} "
                f"(Skipped: {state['emojis_skipped_dup'] + state['emojis_skipped_limit']})"
            )
        if state["include_stickers"]:
            lines.append(
                f"**Stickers Copied:** {state['stickers_copied']} / {state['stickers_total']} "
                f"(Skipped: {state['stickers_skipped_dup'] + state['stickers_skipped_lottie'] + state['stickers_skipped_limit']})"
            )

        embed = make_embed(
            title="Asset Sync Status",
            description="\n".join(lines),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @assets_group.command(
        name="stop",
        description="Cancel an in-progress emoji and sticker copy.",
    )
    async def assets_stop(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        src_id = interaction.guild.id
        task = self.active_tasks.pop(src_id, None)
        state = self.progress.pop(src_id, None)

        if not task:
            embed = make_embed(
                title="No Active Transfer",
                description="There is currently no emoji or sticker transfer running for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        task.cancel()
        embed = make_embed(
            title="Emoji & Sticker Copy Stopped",
            description=(
                f"Cancelled transfer to **{state['target_guild_name']}**.\n"
                f"Copied **{state['emojis_copied']}** emoji(s) and **{state['stickers_copied']}** sticker(s) before stopping."
            ),
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AssetSync(bot))