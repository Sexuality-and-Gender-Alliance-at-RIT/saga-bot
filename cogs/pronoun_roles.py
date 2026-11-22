import json
from pathlib import Path
import re
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed

DATA_FILE = Path(__file__).parent.parent / "data" / "pronoun_roles.json"
PART_PATTERN = re.compile(r"^[A-Za-z][A-Za-z'-]{0,19}$")
PRONOUN_ROLE_PATTERN = re.compile(
    r"^[A-Z][A-Za-z'-]{0,19}/[A-Z][A-Za-z'-]{0,19}/[A-Z][A-Za-z'-]{0,19}$"
)


class PronounRoles(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Key: str(guild_id) -> set of tracked pronoun role IDs
        self.tracked_roles: dict[str, set[int]] = {}
        self._load_state()

    def _load_state(self) -> None:
        if DATA_FILE.exists():
            try:
                raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
                self.tracked_roles = {
                    guild_id: {int(rid) for rid in role_ids}
                    for guild_id, role_ids in raw.items()
                }
            except Exception as e:
                print(f"[PronounRoles] Failed to load state: {e}")

    def _save_state(self) -> None:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            guild_id: sorted(role_ids)
            for guild_id, role_ids in self.tracked_roles.items()
            if role_ids
        }
        DATA_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _track_role(self, guild_id: int, role_id: int) -> None:
        self.tracked_roles.setdefault(str(guild_id), set()).add(role_id)
        self._save_state()

    def _untrack_role(self, guild_id: int, role_id: int) -> None:
        guild_roles = self.tracked_roles.get(str(guild_id))
        if guild_roles and role_id in guild_roles:
            guild_roles.discard(role_id)
            self._save_state()

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        self._untrack_role(role.guild.id, role.id)

    def _format_pronoun_role(
        self, subject: str, obj: str, possessive: str
    ) -> str | None:
        """Validate and format parts into 'Subject/Object/Possessive' (e.g. 'She/Her/Hers')."""
        formatted_parts: list[str] = []
        for raw in (subject, obj, possessive):
            cleaned = raw.strip()
            if not PART_PATTERN.match(cleaned):
                return None
            formatted_parts.append(cleaned[0].upper() + cleaned[1:].lower())
        return "/".join(formatted_parts)

    def _is_pronoun_role(self, guild: discord.Guild, role: discord.Role) -> bool:
        if role.is_default() or role.managed:
            return False
        if role.id in self.tracked_roles.get(str(guild.id), set()):
            return True
        return bool(PRONOUN_ROLE_PATTERN.match(role.name))

    async def _get_or_create_pronoun_role(
        self,
        guild: discord.Guild,
        role_name: str,
        requester: discord.Member,
    ) -> tuple[discord.Role | None, str | None]:
        """Find or create the pronoun role. Returns (role, error_message)."""
        existing = discord.utils.find(
            lambda r: r.name.lower() == role_name.lower() and not r.managed,
            guild.roles,
        )
        if existing:
            if existing >= guild.me.top_role:
                return (
                    None,
                    f"The role **{existing.name}** is above my highest role, so I cannot assign it.",
                )
            self._track_role(guild.id, existing.id)
            return existing, None

        # Create with default (transparent) color so it never overrides a member's color role
        new_role = await guild.create_role(
            name=role_name,
            color=discord.Color.default(),
            reason=f"Pronoun role requested by {requester}",
        )
        self._track_role(guild.id, new_role.id)
        return new_role, None

    async def _remove_pronoun_roles(
        self,
        member: discord.Member,
        roles_to_remove: list[discord.Role],
    ) -> list[str]:
        """Remove specified pronoun roles from a member and delete any left with 0 members."""
        if not roles_to_remove:
            return []

        removed_names = [r.name for r in roles_to_remove]
        await member.remove_roles(*roles_to_remove, reason="Updating member pronoun roles")

        for role in roles_to_remove:
            remaining_members = [m for m in role.members if m.id != member.id]
            if not remaining_members:
                try:
                    await role.delete(reason="Unused pronoun role cleanup")
                    self._untrack_role(member.guild.id, role.id)
                except (discord.Forbidden, discord.HTTPException):
                    pass

        return removed_names

    # --- Slash Commands ---
    pronoun_group = app_commands.Group(
        name="pronoun",
        description="Set, add, list, or remove custom pronoun roles.",
    )

    @pronoun_group.command(
        name="set",
        description="Set your pronoun role (replaces any existing pronoun roles you have).",
    )
    @app_commands.rename(object_pronoun="object")
    @app_commands.describe(
        subject="Subject pronoun (e.g. She, He, They)",
        object_pronoun="Object pronoun (e.g. Her, Him, Them)",
        possessive="Possessive pronoun (e.g. Hers, His, Theirs)",
    )
    async def pronoun_set(
        self,
        interaction: discord.Interaction,
        subject: str,
        object_pronoun: str,
        possessive: str,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            embed = make_embed(
                title="Server Only",
                description="Pronoun roles can only be assigned inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not interaction.guild.me.guild_permissions.manage_roles:
            embed = make_embed(
                title="Missing Permission",
                description="I need the **Manage Roles** permission to create and assign pronoun roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        role_name = self._format_pronoun_role(subject, object_pronoun, possessive)
        if not role_name:
            embed = make_embed(
                title="Invalid Pronouns",
                description=(
                    "Each pronoun must be 1–20 letters (apostrophes and hyphens allowed, no spaces or slashes).\n"
                    "Example: `/pronoun set subject: She object: Her possessive: Hers`"
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        await interaction.response.defer()

        try:
            target_role, err = await self._get_or_create_pronoun_role(
                interaction.guild, role_name, interaction.user
            )
            if err or not target_role:
                embed = make_embed(title="Role Hierarchy Error", description=err)
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            old_pronoun_roles = [
                r
                for r in interaction.user.roles
                if self._is_pronoun_role(interaction.guild, r)
                and r.id != target_role.id
            ]
            await self._remove_pronoun_roles(interaction.user, old_pronoun_roles)

            if target_role not in interaction.user.roles:
                await interaction.user.add_roles(
                    target_role, reason="Member pronoun role"
                )
        except discord.Forbidden:
            embed = make_embed(
                title="Permission Denied",
                description="I was blocked from creating or assigning that role. Check my role position and **Manage Roles** permission.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = make_embed(
            title="Pronoun Role Set",
            description=f"**Role:** {target_role.mention} (`{target_role.name}`)",
        )
        await interaction.followup.send(embed=embed)

    @pronoun_group.command(
        name="add",
        description="Add a pronoun role without removing your existing pronoun roles.",
    )
    @app_commands.rename(object_pronoun="object")
    @app_commands.describe(
        subject="Subject pronoun (e.g. She, He, They)",
        object_pronoun="Object pronoun (e.g. Her, Him, Them)",
        possessive="Possessive pronoun (e.g. Hers, His, Theirs)",
    )
    async def pronoun_add(
        self,
        interaction: discord.Interaction,
        subject: str,
        object_pronoun: str,
        possessive: str,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            embed = make_embed(
                title="Server Only",
                description="Pronoun roles can only be assigned inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not interaction.guild.me.guild_permissions.manage_roles:
            embed = make_embed(
                title="Missing Permission",
                description="I need the **Manage Roles** permission to create and assign pronoun roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        role_name = self._format_pronoun_role(subject, object_pronoun, possessive)
        if not role_name:
            embed = make_embed(
                title="Invalid Pronouns",
                description=(
                    "Each pronoun must be 1–20 letters (apostrophes and hyphens allowed, no spaces or slashes).\n"
                    "Example: `/pronoun add subject: They object: Them possessive: Theirs`"
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        await interaction.response.defer()

        try:
            target_role, err = await self._get_or_create_pronoun_role(
                interaction.guild, role_name, interaction.user
            )
            if err or not target_role:
                embed = make_embed(title="Role Hierarchy Error", description=err)
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            if target_role in interaction.user.roles:
                embed = make_embed(
                    title="Already Assigned",
                    description=f"You already have the {target_role.mention} (`{target_role.name}`) role.",
                )
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            await interaction.user.add_roles(
                target_role, reason="Additional member pronoun role"
            )
        except discord.Forbidden:
            embed = make_embed(
                title="Permission Denied",
                description="I was blocked from creating or assigning that role. Check my role position and **Manage Roles** permission.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = make_embed(
            title="Pronoun Role Added",
            description=f"**Added:** {target_role.mention} (`{target_role.name}`)",
        )
        await interaction.followup.send(embed=embed)

    @pronoun_group.command(
        name="remove",
        description="Remove one or all of your current pronoun roles.",
    )
    @app_commands.describe(
        pronouns="Specific pronoun role to remove (leave blank to remove all of yours)."
    )
    async def pronoun_remove(
        self,
        interaction: discord.Interaction,
        pronouns: str | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            embed = make_embed(
                title="Server Only",
                description="This command can only be used inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not interaction.guild.me.guild_permissions.manage_roles:
            embed = make_embed(
                title="Missing Permission",
                description="I need the **Manage Roles** permission to remove pronoun roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        user_pronoun_roles = [
            r
            for r in interaction.user.roles
            if self._is_pronoun_role(interaction.guild, r)
        ]

        if not user_pronoun_roles:
            embed = make_embed(
                title="No Pronoun Roles",
                description="You don't currently have any pronoun roles assigned.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if pronouns:
            cleaned = pronouns.strip().lower()
            matches = [r for r in user_pronoun_roles if r.name.lower() == cleaned]
            if not matches:
                current = ", ".join(f"`{r.name}`" for r in user_pronoun_roles)
                embed = make_embed(
                    title="Pronoun Role Not Found",
                    description=f"You don't have `{pronouns}`. Your current pronoun roles: {current}",
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return
            to_remove = matches
        else:
            to_remove = user_pronoun_roles

        try:
            removed = await self._remove_pronoun_roles(interaction.user, to_remove)
        except discord.Forbidden:
            embed = make_embed(
                title="Permission Denied",
                description="I was blocked from removing that role. Check my role position and **Manage Roles** permission.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        embed = make_embed(
            title="Pronoun Role Removed",
            description=f"Removed **{', '.join(removed)}** from your profile.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @pronoun_remove.autocomplete("pronouns")
    async def pronoun_remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return []
        query = current.lower()
        return [
            app_commands.Choice(name=role.name, value=role.name)
            for role in interaction.user.roles
            if self._is_pronoun_role(interaction.guild, role)
            and query in role.name.lower()
        ][:25]

    @pronoun_group.command(
        name="list",
        description="See a list of all existing pronoun roles in this server.",
    )
    async def pronoun_list(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            embed = make_embed(
                title="Server Only",
                description="This command can only be used inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        pronoun_roles = sorted(
            [
                role
                for role in interaction.guild.roles
                if self._is_pronoun_role(interaction.guild, role)
            ],
            key=lambda r: r.name.lower(),
        )

        if not pronoun_roles:
            embed = make_embed(
                title="Server Pronoun Roles",
                description=(
                    "No pronoun roles have been created yet.\n"
                    "Use `/pronoun set` (e.g. `subject: She object: Her possessive: Hers`) to create the first one."
                ),
            )
            await interaction.response.send_message(embed=embed)
            return

        lines: list[str] = []
        total_len = 0
        shown = 0
        for role in pronoun_roles:
            member_count = len(role.members)
            member_label = "member" if member_count == 1 else "members"
            line = f"• {role.mention} (`{role.name}`) — {member_count} {member_label}"

            if total_len + len(line) + 1 > 3800:
                remaining = len(pronoun_roles) - shown
                lines.append(f"*...and {remaining} more pronoun roles.*")
                break

            lines.append(line)
            total_len += len(line) + 1
            shown += 1

        embed = make_embed(
            title=f"Existing Pronoun Roles ({len(pronoun_roles)})",
            description="\n".join(lines),
        )
        embed.set_footer(
            text="Use /pronoun set or /pronoun add to equip one, or /pronoun remove to clear yours."
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PronounRoles(bot))