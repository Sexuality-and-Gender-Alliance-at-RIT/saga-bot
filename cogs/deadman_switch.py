from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
import discord
from discord import app_commands
from discord.ext import commands, tasks
from utils import make_embed

DATA_FILE = Path(__file__).parent.parent / "data" / "deadman_switch.json"
DEFAULT_INACTIVITY_DAYS = 180  # ~6 months
SAVE_THROTTLE_SECONDS = 300    # Flush passive activity updates to disk every 5 min


class DeadMansSwitch(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Key: str(guild_id) -> switch config dict
        self.configs: dict[str, dict] = {}
        self._last_disk_save: float = 0.0
        self._dirty: bool = False
        self._load_state()

    def _load_state(self) -> None:
        if DATA_FILE.exists():
            try:
                self.configs = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"[DeadMansSwitch] Failed to load state: {e}")

    def _save_state(self, force: bool = True) -> None:
        now = time.monotonic()
        if not force and (now - self._last_disk_save) < SAVE_THROTTLE_SECONDS:
            self._dirty = True
            return

        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        DATA_FILE.write_text(json.dumps(self.configs, indent=2), encoding="utf-8")
        self._last_disk_save = now
        self._dirty = False

    async def cog_load(self) -> None:
        self.check_switches.start()

    def cog_unload(self) -> None:
        self.check_switches.cancel()
        if self._dirty:
            self._save_state(force=True)

    def _is_deleted_user_obj(self, user: discord.abc.User) -> bool:
        """Detect Discord's anonymized deleted-account naming pattern."""
        return (
            user.name.lower().startswith("deleted_user_")
            or user.display_name == "Deleted User"
        )

    def _can_manage_switch(
        self, interaction: discord.Interaction, existing_cfg: dict | None = None
    ) -> bool:
        """Only the monitored user or the actual Discord Server Owner may alter/disable an active switch."""
        if not interaction.guild:
            return False
        if interaction.user.id == interaction.guild.owner_id:
            return True
        if existing_cfg:
            return interaction.user.id == int(existing_cfg["monitored_user_id"])
        return getattr(interaction.user.guild_permissions, "administrator", False)

    def _record_activity(self, guild_id: int, reason: str) -> None:
        cfg = self.configs.get(str(guild_id))
        if not cfg or cfg.get("triggered"):
            return

        cfg["last_active"] = datetime.now(timezone.utc).isoformat()
        cfg["last_activity_reason"] = reason
        cfg["warned_14d"] = False
        cfg["warned_3d"] = False
        self._save_state(force=False)

    # --- Activity Heartbeat Listeners ---
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        cfg = self.configs.get(str(message.guild.id))
        if cfg and message.author.id == int(cfg["monitored_user_id"]):
            self._record_activity(message.guild.id, "Sent a message")

    @commands.Cog.listener()
    async def on_raw_reaction_add(
        self, payload: discord.RawReactionActionEvent
    ) -> None:
        if not payload.guild_id:
            return
        cfg = self.configs.get(str(payload.guild_id))
        if cfg and payload.user_id == int(cfg["monitored_user_id"]):
            self._record_activity(payload.guild_id, "Added a reaction")

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if after.channel is None:
            return
        cfg = self.configs.get(str(member.guild.id))
        if cfg and member.id == int(cfg["monitored_user_id"]):
            self._record_activity(member.guild.id, "Voice channel activity")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        cfg = self.configs.get(str(interaction.guild.id))
        if cfg and interaction.user.id == int(cfg["monitored_user_id"]):
            self._record_activity(interaction.guild.id, "Used a bot command")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        """Immediately check if the monitored user deleted their account upon leaving."""
        cfg = self.configs.get(str(member.guild.id))
        if cfg and not cfg.get("triggered") and member.id == int(cfg["monitored_user_id"]):
            await self._evaluate_guild(member.guild.id)

    @commands.Cog.listener()
    async def on_user_update(
        self, before: discord.User, after: discord.User
    ) -> None:
        if not self._is_deleted_user_obj(after):
            return
        for guild_id_str, cfg in list(self.configs.items()):
            if not cfg.get("triggered") and after.id == int(cfg["monitored_user_id"]):
                await self._evaluate_guild(int(guild_id_str))

    # --- Trigger & Background Monitoring ---
    async def _trigger_switch(self, guild: discord.Guild, reason: str) -> bool:
        cfg = self.configs.get(str(guild.id))
        if not cfg or cfg.get("triggered"):
            return False

        channel = guild.get_channel(int(cfg["channel_id"]))
        role = guild.get_role(int(cfg["role_id"]))

        if not isinstance(channel, discord.TextChannel):
            print(
                f"[DeadMansSwitch] Recovery channel {cfg['channel_id']} not found in {guild.name}."
            )
            return False

        if not role:
            print(
                f"[DeadMansSwitch] Recovery role {cfg['role_id']} not found in {guild.name}."
            )
            return False

        try:
            await channel.set_permissions(
                role,
                view_channel=True,
                read_message_history=True,
                reason=f"Dead man's switch triggered: {reason[:200]}",
            )
        except discord.Forbidden:
            print(
                f"[DeadMansSwitch] Missing permissions to unlock #{channel.name} "
                f"for @{role.name} in {guild.name}."
            )
            return False
        except Exception as e:
            print(f"[DeadMansSwitch] Error unlocking #{channel.name}: {e}")
            return False

        now = datetime.now(timezone.utc)
        cfg["triggered"] = True
        cfg["triggered_at"] = now.isoformat()
        cfg["trigger_reason"] = reason
        self._save_state(force=True)

        monitored_id = int(cfg["monitored_user_id"])
        last_active_dt = datetime.fromisoformat(cfg["last_active"])
        last_active_ts = int(last_active_dt.timestamp())

        embed = make_embed(
            title="Dead Man's Switch Triggered",
            description=(
                f"Access to {channel.mention} has been granted to {role.mention}.\n\n"
                f"**Monitored Account:** <@{monitored_id}> (`{monitored_id}`)\n"
                f"**Trigger Reason:** {reason}\n"
                f"**Last Recorded Activity:** <t:{last_active_ts}:F> (<t:{last_active_ts}:R>)\n\n"
                "Please review the recovery instructions above to secure the server."
            ),
            timestamp=now,
        )
        try:
            await channel.send(
                content=role.mention,
                embed=embed,
                allowed_mentions=discord.AllowedMentions(roles=True),
            )
        except discord.Forbidden:
            pass

        return True

    async def _send_warning_dm(
        self,
        guild: discord.Guild,
        user_id: int,
        days_remaining: int,
        channel_id: int,
        role_id: int,
    ) -> None:
        user = guild.get_member(user_id) or self.bot.get_user(user_id)
        if not user:
            try:
                user = await self.bot.fetch_user(user_id)
            except Exception:
                return

        embed = make_embed(
            title="Dead Man's Switch Reminder",
            description=(
                f"You have been inactive in **{guild.name}** and your dead man's switch will "
                f"trigger in approximately **{days_remaining} day(s)**.\n\n"
                f"When triggered, <@&{role_id}> will be granted access to <#{channel_id}>.\n"
                "Send any message in the server or run `/deadman checkin` to reset the 6-month timer."
            ),
        )
        try:
            await user.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    async def _evaluate_guild(self, guild_id: int) -> None:
        cfg = self.configs.get(str(guild_id))
        if not cfg or cfg.get("triggered"):
            return

        guild = self.bot.get_guild(guild_id)
        if not guild:
            return

        monitored_id = int(cfg["monitored_user_id"])
        inactivity_days = int(cfg.get("inactivity_days", DEFAULT_INACTIVITY_DAYS))

        # 1. Check if the monitored account was deleted
        member = guild.get_member(monitored_id)
        if member:
            if self._is_deleted_user_obj(member):
                await self._trigger_switch(guild, "Monitored account was deleted.")
                return
        else:
            try:
                fetched = await self.bot.fetch_user(monitored_id)
                if self._is_deleted_user_obj(fetched):
                    await self._trigger_switch(guild, "Monitored account was deleted.")
                    return
            except discord.NotFound:
                await self._trigger_switch(
                    guild, "Monitored account no longer exists (deleted)."
                )
                return
            except discord.HTTPException:
                pass

        # 2. Check inactivity duration
        now = datetime.now(timezone.utc)
        last_active = datetime.fromisoformat(cfg["last_active"])
        deadline = last_active + timedelta(days=inactivity_days)

        if now >= deadline:
            await self._trigger_switch(
                guild, f"No activity detected for {inactivity_days} days."
            )
            return

        # 3. Send courtesy DM warnings at 14 days and 3 days remaining
        remaining = deadline - now
        if inactivity_days >= 30:
            if remaining <= timedelta(days=3) and not cfg.get("warned_3d"):
                cfg["warned_3d"] = True
                self._save_state(force=True)
                await self._send_warning_dm(
                    guild,
                    monitored_id,
                    max(1, remaining.days),
                    int(cfg["channel_id"]),
                    int(cfg["role_id"]),
                )
            elif remaining <= timedelta(days=14) and not cfg.get("warned_14d"):
                cfg["warned_14d"] = True
                self._save_state(force=True)
                await self._send_warning_dm(
                    guild,
                    monitored_id,
                    remaining.days,
                    int(cfg["channel_id"]),
                    int(cfg["role_id"]),
                )

    @tasks.loop(minutes=30)
    async def check_switches(self) -> None:
        if self._dirty:
            self._save_state(force=True)
        for guild_id_str in list(self.configs.keys()):
            await self._evaluate_guild(int(guild_id_str))

    @check_switches.before_loop
    async def before_check_switches(self) -> None:
        await self.bot.wait_until_ready()
        for guild_id_str in list(self.configs.keys()):
            await self._evaluate_guild(int(guild_id_str))

    # --- Slash Commands ---
    deadman_group = app_commands.Group(
        name="deadman",
        description="Configure and monitor the server recovery dead man's switch.",
        default_permissions=discord.Permissions(administrator=True),
    )

    @deadman_group.command(
        name="setup",
        description="Set up the dead man's switch to unlock a channel for a role after inactivity or account deletion.",
    )
    @app_commands.describe(
        channel="Private channel containing the recovery credentials.",
        role="Role that will be granted access to the channel when triggered.",
        inactivity_days="Days of inactivity before triggering (default: 180 days / 6 months).",
        user="Account to monitor (defaults to you).",
    )
    async def deadman_setup(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        role: discord.Role,
        inactivity_days: app_commands.Range[int, 1, 730] = DEFAULT_INACTIVITY_DAYS,
        user: discord.Member | None = None,
    ) -> None:
        if not interaction.guild:
            return

        existing_cfg = self.configs.get(str(interaction.guild.id))
        if not self._can_manage_switch(interaction, existing_cfg):
            embed = make_embed(
                title="Access Denied",
                description="Only the currently monitored user or the Server Owner can configure or modify this switch.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        target_user = user or interaction.user
        if target_user.bot:
            embed = make_embed(
                title="Invalid Target",
                description="You cannot monitor a bot account.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if role.is_default():
            embed = make_embed(
                title="Invalid Role",
                description="Choose a specific officer/recovery role rather than `@everyone`.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.manage_permissions and perms.send_messages):
            embed = make_embed(
                title="Missing Channel Permissions",
                description=(
                    f"I need **View Channel**, **Manage Permissions**, and **Send Messages** inside {channel.mention}.\n"
                    "Add me directly to that private channel's permissions and run `/deadman setup` again."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        now = datetime.now(timezone.utc)
        deadline_ts = int((now + timedelta(days=inactivity_days)).timestamp())

        self.configs[str(interaction.guild.id)] = {
            "monitored_user_id": target_user.id,
            "channel_id": channel.id,
            "role_id": role.id,
            "inactivity_days": inactivity_days,
            "last_active": now.isoformat(),
            "last_activity_reason": "Switch configured",
            "warned_14d": False,
            "warned_3d": False,
            "triggered": False,
            "triggered_at": None,
            "trigger_reason": None,
        }
        self._save_state(force=True)

        embed = make_embed(
            title="Dead Man's Switch Armed",
            description=(
                f"**Monitored Account:** {target_user.mention} (`{target_user.id}`)\n"
                f"**Recovery Channel:** {channel.mention}\n"
                f"**Recovery Role:** {role.mention}\n"
                f"**Inactivity Window:** `{inactivity_days}` days (~6 months)\n"
                f"**Current Trigger Deadline:** <t:{deadline_ts}:F> (<t:{deadline_ts}:R>)\n\n"
                "Any message, reaction, voice join, command, or `/deadman checkin` from the monitored account resets the timer. "
                "If the account is deleted, the channel unlocks immediately."
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @deadman_group.command(
        name="emergency",
        description="Immediately trigger the dead man's switch early to unlock the recovery channel.",
    )
    @app_commands.describe(
        reason="Optional explanation for why the switch is being activated early."
    )
    async def deadman_emergency(
        self,
        interaction: discord.Interaction,
        reason: app_commands.Range[str, 1, 500] | None = None,
    ) -> None:
        if not interaction.guild:
            return

        cfg = self.configs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Not Configured",
                description="No dead man's switch is currently configured for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not self._can_manage_switch(interaction, cfg):
            embed = make_embed(
                title="Access Denied",
                description="Only the monitored user or the Server Owner can trigger this switch early.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if cfg.get("triggered"):
            embed = make_embed(
                title="Already Triggered",
                description=(
                    f"This switch has already triggered and unlocked <#{cfg['channel_id']}> "
                    f"for <@&{cfg['role_id']}>."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        monitored_id = int(cfg["monitored_user_id"])
        if interaction.user.id == monitored_id:
            trigger_reason = "Emergency early activation by monitored user."
        else:
            trigger_reason = f"Emergency early activation by Server Owner ({interaction.user.mention})."

        cleaned_reason = reason.strip() if reason and reason.strip() else None
        if cleaned_reason:
            trigger_reason += f"\n> **Note:** {cleaned_reason}"

        triggered = await self._trigger_switch(interaction.guild, trigger_reason)
        if not triggered:
            embed = make_embed(
                title="Emergency Trigger Failed",
                description=(
                    "I could not unlock the recovery channel. Run `/deadman test` to verify "
                    "that the channel, role, and permissions are still valid."
                ),
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        note_preview = f"\n**Note Included:** {cleaned_reason}" if cleaned_reason else ""
        embed = make_embed(
            title="Emergency Activation Complete",
            description=(
                f"The dead man's switch has been triggered early.\n"
                f"**Unlocked Channel:** <#{cfg['channel_id']}>\n"
                f"**Notified Role:** <@&{cfg['role_id']}>{note_preview}"
            ),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @deadman_group.command(
        name="checkin",
        description="Reset the dead man's switch inactivity timer right now.",
    )
    async def deadman_checkin(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        cfg = self.configs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Not Configured",
                description="No dead man's switch is currently configured for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if interaction.user.id != int(cfg["monitored_user_id"]):
            embed = make_embed(
                title="Monitored User Only",
                description=f"Only <@{cfg['monitored_user_id']}> can check in to reset this timer.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if cfg.get("triggered"):
            embed = make_embed(
                title="Already Triggered",
                description=(
                    "This switch has already triggered. Re-lock the channel if needed and run "
                    "`/deadman setup` to re-arm it."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        self._record_activity(interaction.guild.id, "Manual /deadman checkin")
        self._save_state(force=True)

        inactivity_days = int(cfg.get("inactivity_days", DEFAULT_INACTIVITY_DAYS))
        deadline_ts = int(
            (datetime.now(timezone.utc) + timedelta(days=inactivity_days)).timestamp()
        )
        embed = make_embed(
            title="Check-In Recorded",
            description=(
                f"Timer reset for **{inactivity_days} days**.\n"
                f"**Next Trigger Deadline:** <t:{deadline_ts}:F> (<t:{deadline_ts}:R>)"
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @deadman_group.command(
        name="status",
        description="View the current status and countdown of the dead man's switch.",
    )
    async def deadman_status(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        cfg = self.configs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Dead Man's Switch Status",
                description="No dead man's switch is configured for this server. Use `/deadman setup` to arm one.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        last_active_dt = datetime.fromisoformat(cfg["last_active"])
        inactivity_days = int(cfg.get("inactivity_days", DEFAULT_INACTIVITY_DAYS))
        deadline_dt = last_active_dt + timedelta(days=inactivity_days)

        if cfg.get("triggered"):
            trig_ts = int(datetime.fromisoformat(cfg["triggered_at"]).timestamp())
            status_line = f"**TRIGGERED** (<t:{trig_ts}:R>) — {cfg.get('trigger_reason')}"
        else:
            status_line = f"**Armed** — Triggers <t:{int(deadline_dt.timestamp())}:R>"

        embed = make_embed(
            title="Dead Man's Switch Status",
            description=(
                f"**State:** {status_line}\n"
                f"**Monitored Account:** <@{cfg['monitored_user_id']}> (`{cfg['monitored_user_id']}`)\n"
                f"**Recovery Channel:** <#{cfg['channel_id']}>\n"
                f"**Recovery Role:** <@&{cfg['role_id']}>\n"
                f"**Last Activity:** <t:{int(last_active_dt.timestamp())}:F> ({cfg.get('last_activity_reason', 'Unknown')})\n"
                f"**Trigger Deadline:** <t:{int(deadline_dt.timestamp())}:F>"
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @deadman_group.command(
        name="test",
        description="Verify that the bot still has permissions to unlock the recovery channel without triggering it.",
    )
    async def deadman_test(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        cfg = self.configs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Not Configured",
                description="No dead man's switch is currently configured for this server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        channel = interaction.guild.get_channel(int(cfg["channel_id"]))
        role = interaction.guild.get_role(int(cfg["role_id"]))

        issues: list[str] = []
        if not isinstance(channel, discord.TextChannel):
            issues.append("• The configured recovery channel no longer exists.")
        else:
            perms = channel.permissions_for(interaction.guild.me)
            if not perms.view_channel:
                issues.append(f"• I cannot view {channel.mention}.")
            if not perms.manage_permissions:
                issues.append(f"• I lack **Manage Permissions** in {channel.mention}.")
            if not perms.send_messages:
                issues.append(f"• I lack **Send Messages** in {channel.mention}.")

        if not role:
            issues.append("• The configured recovery role no longer exists.")

        if issues:
            embed = make_embed(
                title="Self-Test Failed",
                description="The switch would fail to unlock the channel right now:\n" + "\n".join(issues),
            )
        else:
            embed = make_embed(
                title="Self-Test Passed",
                description=(
                    f"Everything is healthy. If triggered, I can grant {role.mention} "
                    f"access to {channel.mention} and notify them."
                ),
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @deadman_group.command(
        name="disable",
        description="Disarm and remove the dead man's switch configuration.",
    )
    async def deadman_disable(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return

        cfg = self.configs.get(str(interaction.guild.id))
        if not cfg:
            embed = make_embed(
                title="Not Configured",
                description="There is no active dead man's switch to disable.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not self._can_manage_switch(interaction, cfg):
            embed = make_embed(
                title="Access Denied",
                description="Only the monitored user or the Server Owner can disable this switch.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        self.configs.pop(str(interaction.guild.id), None)
        self._save_state(force=True)

        embed = make_embed(
            title="Dead Man's Switch Disabled",
            description="The dead man's switch has been disarmed and removed.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DeadMansSwitch(bot))