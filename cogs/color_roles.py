import re
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed

ROLE_PREFIX = "color: "
HEX_PATTERN = re.compile(r"^(?:#|0x)?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Curated hex -> recognizable name overrides
CUSTOM_HEX_NAMES: dict[str, str] = {
    "#d17bff": "Helio",
}

# Standard CSS3/X11 named colors + popular aliases (lowercase -> #rrggbb)
NAMED_COLORS: dict[str, str] = {
    "alice blue": "#f0f8ff",
    "amber": "#ffbf00",
    "amethyst": "#9966cc",
    "antique white": "#faebd7",
    "aqua": "#00ffff",
    "aquamarine": "#7fffd4",
    "azure": "#f0ffff",
    "beige": "#f5f5dc",
    "bisque": "#ffe4c4",
    "black": "#000000",
    "blanched almond": "#ffebcd",
    "blue": "#0000ff",
    "blue violet": "#8a2be2",
    "blurple": "#5865f2",
    "bronze": "#cd7f32",
    "brown": "#a52a2a",
    "burgundy": "#800020",
    "burlywood": "#deb887",
    "cadet blue": "#5f9ea0",
    "cerulean": "#007ba7",
    "champagne": "#f7e7ce",
    "charcoal": "#36454f",
    "chartreuse": "#7fff00",
    "chocolate": "#d2691e",
    "cobalt": "#0047ab",
    "copper": "#b87333",
    "coral": "#ff7f50",
    "cornflower blue": "#6495ed",
    "cornsilk": "#fff8dc",
    "cream": "#fffdd0",
    "crimson": "#dc143c",
    "cyan": "#00ffff",
    "dark blue": "#00008b",
    "dark cyan": "#008b8b",
    "dark goldenrod": "#b8860b",
    "dark gray": "#a9a9a9",
    "dark green": "#006400",
    "dark grey": "#a9a9a9",
    "dark khaki": "#bdb76b",
    "dark magenta": "#8b008b",
    "dark olive green": "#556b2f",
    "dark orange": "#ff8c00",
    "dark orchid": "#9932cc",
    "dark red": "#8b0000",
    "dark salmon": "#e9967a",
    "dark sea green": "#8fbc8f",
    "dark slate blue": "#483d8b",
    "dark slate gray": "#2f4f4f",
    "dark slate grey": "#2f4f4f",
    "dark turquoise": "#00ced1",
    "dark violet": "#9400d3",
    "deep pink": "#ff1493",
    "deep sky blue": "#00bfff",
    "dim gray": "#696969",
    "dim grey": "#696969",
    "dodger blue": "#1e90ff",
    "emerald": "#50c878",
    "firebrick": "#b22222",
    "floral white": "#fffaf0",
    "forest green": "#228b22",
    "fuchsia": "#ff00ff",
    "gainsboro": "#dcdcdc",
    "ghost white": "#f8f8ff",
    "gold": "#ffd700",
    "goldenrod": "#daa520",
    "gray": "#808080",
    "green": "#008000",
    "green yellow": "#adff2f",
    "grey": "#808080",
    "helio": "#d17bff",
    "heliotrope": "#df73ff",
    "honeydew": "#f0fff0",
    "hot pink": "#ff69b4",
    "indian red": "#cd5c5c",
    "indigo": "#4b0082",
    "ivory": "#fffff0",
    "jade": "#00a86b",
    "khaki": "#f0e68c",
    "lavender": "#e6e6fa",
    "lavender blush": "#fff0f5",
    "lawn green": "#7cfc00",
    "lemon chiffon": "#fffacd",
    "light blue": "#add8e6",
    "light coral": "#f08080",
    "light cyan": "#e0ffff",
    "light goldenrod yellow": "#fafad2",
    "light gray": "#d3d3d3",
    "light green": "#90ee90",
    "light grey": "#d3d3d3",
    "light pink": "#ffb6c1",
    "light salmon": "#ffa07a",
    "light sea green": "#20b2aa",
    "light sky blue": "#87cefa",
    "light slate gray": "#778899",
    "light slate grey": "#778899",
    "light steel blue": "#b0c4de",
    "light yellow": "#ffffe0",
    "lilac": "#c8a2c8",
    "lime": "#00ff00",
    "lime green": "#32cd32",
    "linen": "#faf0e6",
    "magenta": "#ff00ff",
    "maroon": "#800000",
    "mauve": "#e0b0ff",
    "medium aquamarine": "#66cdaa",
    "medium blue": "#0000cd",
    "medium orchid": "#ba55d3",
    "medium purple": "#9370db",
    "medium sea green": "#3cb371",
    "medium slate blue": "#7b68ee",
    "medium spring green": "#00fa9a",
    "medium turquoise": "#48d1cc",
    "medium violet red": "#c71585",
    "midnight blue": "#191970",
    "mint": "#98ff98",
    "mint cream": "#f5fffa",
    "misty rose": "#ffe4e1",
    "moccasin": "#ffe4b5",
    "mustard": "#ffdb58",
    "navajo white": "#ffdead",
    "navy": "#000080",
    "ochre": "#cc7722",
    "old lace": "#fdf5e6",
    "olive": "#808000",
    "olive drab": "#6b8e23",
    "orange": "#ffa500",
    "orange red": "#ff4500",
    "orchid": "#da70d6",
    "pale goldenrod": "#eee8aa",
    "pale green": "#98fb98",
    "pale turquoise": "#afeeee",
    "pale violet red": "#db7093",
    "papaya whip": "#ffefd5",
    "pastel blue": "#aec6cf",
    "pastel green": "#77dd77",
    "pastel pink": "#ffd1dc",
    "pastel purple": "#b39eb5",
    "pastel yellow": "#fdfd96",
    "peach": "#ffe5b4",
    "peach puff": "#ffdab9",
    "periwinkle": "#ccccff",
    "peru": "#cd853f",
    "pink": "#ffc0cb",
    "platinum": "#e5e4e2",
    "plum": "#dda0dd",
    "powder blue": "#b0e0e6",
    "purple": "#800080",
    "rebecca purple": "#663399",
    "red": "#ff0000",
    "rose": "#ff007f",
    "rosy brown": "#bc8f8f",
    "royal blue": "#4169e1",
    "ruby": "#e0115f",
    "saddle brown": "#8b4513",
    "sage": "#bcb88a",
    "salmon": "#fa8072",
    "sand": "#c2b280",
    "sandy brown": "#f4a460",
    "sapphire": "#0f52ba",
    "scarlet": "#ff2400",
    "sea green": "#2e8b57",
    "seashell": "#fff5ee",
    "sienna": "#a0522d",
    "silver": "#c0c0c0",
    "sky blue": "#87ceeb",
    "slate blue": "#6a5acd",
    "slate gray": "#708090",
    "slate grey": "#708090",
    "snow": "#fffafa",
    "spring green": "#00ff7f",
    "steel blue": "#4682b4",
    "tan": "#d2b48c",
    "taupe": "#483c32",
    "teal": "#008080",
    "thistle": "#d8bfd8",
    "tomato": "#ff6347",
    "turquoise": "#40e0d0",
    "violet": "#ee82ee",
    "wheat": "#f5deb3",
    "white": "#ffffff",
    "white smoke": "#f5f5f5",
    "yellow": "#ffff00",
    "yellow green": "#9acd32",
}

# Reverse lookup for exact hex -> Title Case name
HEX_TO_NAME: dict[str, str] = {
    **{hex_val: name.title() for name, hex_val in NAMED_COLORS.items()},
    **CUSTOM_HEX_NAMES,
}


class ColorRoles(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None

    async def cog_load(self) -> None:
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=4.0)
        )

    async def cog_unload(self) -> None:
        if self.session and not self.session.closed:
            await self.session.close()

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        embed = make_embed(
            title="Color Command Error",
            description=f"Something went wrong:\n```{error}```",
        )
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    def _strip_role_prefix(self, raw_input: str) -> str:
        """Normalize spacing and strip an optional leading 'color:' prefix."""
        cleaned = " ".join(raw_input.strip().split())
        if cleaned.lower().startswith("color:"):
            cleaned = cleaned[6:].strip()
        return cleaned

    def _to_discord_color(self, hex_code: str) -> discord.Color:
        """Convert #rrggbb to discord.Color (nudging #000000 to #010101 so Discord renders black)."""
        value = int(hex_code.lstrip("#"), 16)
        if value == 0x000000:
            value = 0x010101
        return discord.Color(value)

    async def _lookup_hex_name(self, hex_code: str) -> str | None:
        """Return a recognizable name for a #rrggbb hex code, or None if none is found."""
        normalized = hex_code.lower()
        if normalized in HEX_TO_NAME:
            return HEX_TO_NAME[normalized]

        if not self.session or self.session.closed:
            return None

        clean_hex = normalized.lstrip("#")

        # 1. Check ColorNames.org for exact human-recognized hex names
        try:
            async with self.session.get(
                f"https://colornames.org/search/json/?hex={clean_hex}"
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    name = data.get("name")
                    if isinstance(name, str) and name.strip():
                        return name.strip()
        except Exception:
            pass

        # 2. Check The Color API for exact or very close recognizable color names
        try:
            async with self.session.get(
                f"https://www.thecolorapi.com/id?hex={clean_hex}"
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    name_info = data.get("name", {})
                    value = name_info.get("value")
                    exact = name_info.get("exact_match_name", False)
                    distance = name_info.get("distance", 999)
                    if isinstance(value, str) and value.strip() and (exact or distance <= 18):
                        return value.strip()
        except Exception:
            pass

        return None

    async def _resolve_color_request(
        self, raw_input: str
    ) -> tuple[str, str] | None:
        """
        Resolve a user color input into (role_name, normalized_hex).
        Returns None if the input is neither a valid hex code nor a recognized common color.
        """
        cleaned = self._strip_role_prefix(raw_input)
        if not cleaned:
            return None

        # 1. Common color name (e.g. "red", "blue", "sky blue")
        lowered = cleaned.lower()
        if lowered in NAMED_COLORS:
            hex_code = NAMED_COLORS[lowered]
            role_name = f"{ROLE_PREFIX}{cleaned.title()}"
            return role_name, hex_code

        # 2. Hex code (e.g. "#d17bff", "d17bff", "#f0a")
        match = HEX_PATTERN.match(cleaned)
        if match:
            digits = match.group(1).lower()
            if len(digits) == 3:
                digits = "".join(ch * 2 for ch in digits)
            hex_code = f"#{digits}"

            recognized_name = await self._lookup_hex_name(hex_code)
            if recognized_name:
                role_name = f"{ROLE_PREFIX}{recognized_name}"
            else:
                role_name = f"{ROLE_PREFIX}{hex_code}"
            return role_name, hex_code

        return None

    async def _cleanup_previous_color_roles(
        self, member: discord.Member, keep_role_id: int | None = None
    ) -> list[str]:
        """Remove any existing 'color: ' roles from a member and delete orphaned ones."""
        removed_names: list[str] = []
        old_color_roles = [
            role
            for role in member.roles
            if role.name.lower().startswith(ROLE_PREFIX) and role.id != keep_role_id
        ]

        if not old_color_roles:
            return removed_names

        await member.remove_roles(*old_color_roles, reason="Updating member color role")
        for role in old_color_roles:
            removed_names.append(role.name)
            remaining_members = [m for m in role.members if m.id != member.id]
            if not remaining_members:
                try:
                    await role.delete(reason="Unused color role cleanup")
                except (discord.Forbidden, discord.HTTPException):
                    pass

        return removed_names

    # --- Slash Commands ---
    color_group = app_commands.Group(
        name="color",
        description="Assign, list, preview, or remove a custom color role.",
    )

    @color_group.command(
        name="list",
        description="See a list of all existing color roles in this server.",
    )
    async def color_list(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            embed = make_embed(
                title="Server Only",
                description="This command can only be used inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        color_roles = sorted(
            [
                role
                for role in interaction.guild.roles
                if role.name.lower().startswith(ROLE_PREFIX)
            ],
            key=lambda r: r.name.lower(),
        )

        if not color_roles:
            embed = make_embed(
                title="Server Color Roles",
                description=(
                    "No color roles have been created yet.\n"
                    "Use `/color set` with a hex code (like `#d17bff`) or color name (like `red`) to create the first one."
                ),
            )
            await interaction.response.send_message(embed=embed)
            return

        lines: list[str] = []
        total_len = 0
        shown = 0
        for role in color_roles:
            hex_str = f"#{role.color.value:06X}"
            member_count = len(role.members)
            member_label = "member" if member_count == 1 else "members"
            line = f"• {role.mention} — `{hex_str}` ({member_count} {member_label})"

            if total_len + len(line) + 1 > 3800:
                remaining = len(color_roles) - shown
                lines.append(f"*...and {remaining} more color roles.*")
                break

            lines.append(line)
            total_len += len(line) + 1
            shown += 1

        embed = make_embed(
            title=f"Existing Color Roles ({len(color_roles)})",
            description="\n".join(lines),
        )
        embed.set_footer(text="Use /color set <name or hex> to add one, or /color remove to clear one.")
        await interaction.response.send_message(embed=embed)

    @color_group.command(
        name="set",
        description="Get a color role using a hex code (e.g. #d17bff) or color name (e.g. red).",
    )
    @app_commands.describe(
        color="A hex code (like #d17bff), a color name (like red), or an existing color role name."
    )
    async def color_set(
        self, interaction: discord.Interaction, color: str
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            embed = make_embed(
                title="Server Only",
                description="Color roles can only be assigned inside a server.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not interaction.guild.me.guild_permissions.manage_roles:
            embed = make_embed(
                title="Missing Permission",
                description="I need the **Manage Roles** permission to create and assign color roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        await interaction.response.defer()

        # First check if the user typed the name of an already-existing server color role
        cleaned_input = self._strip_role_prefix(color)
        existing_match = discord.utils.find(
            lambda r: r.name.lower() == f"{ROLE_PREFIX}{cleaned_input.lower()}",
            interaction.guild.roles,
        )

        if existing_match:
            target_role = existing_match
            hex_code = f"#{target_role.color.value:06X}"
            discord_color = target_role.color
        else:
            resolved = await self._resolve_color_request(color)
            if not resolved:
                embed = make_embed(
                    title="Invalid Color",
                    description=(
                        f"Could not recognize `{color}`.\n"
                        "Enter a valid hex code (such as `#d17bff`), a common color name (such as `red` or `blue`), "
                        "or an existing color from `/color list`."
                    ),
                )
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            role_name, hex_code = resolved
            discord_color = self._to_discord_color(hex_code)
            target_role = discord.utils.find(
                lambda r: r.name.lower() == role_name.lower(),
                interaction.guild.roles,
            )

        try:
            if target_role:
                if target_role >= interaction.guild.me.top_role:
                    embed = make_embed(
                        title="Role Hierarchy Error",
                        description=f"The role **{target_role.name}** is above my highest role, so I cannot assign it.",
                    )
                    await interaction.followup.send(embed=embed, ephemeral=True)
                    return
                if not existing_match and target_role.color != discord_color:
                    await target_role.edit(color=discord_color, reason="Syncing color role hex")
            else:
                target_role = await interaction.guild.create_role(
                    name=role_name,
                    color=discord_color,
                    reason=f"Requested by {interaction.user}",
                )
                desired_pos = max(1, interaction.guild.me.top_role.position - 1)
                if desired_pos > 1:
                    try:
                        await target_role.edit(position=desired_pos)
                    except Exception:
                        pass

            await self._cleanup_previous_color_roles(
                interaction.user, keep_role_id=target_role.id
            )
            if target_role not in interaction.user.roles:
                await interaction.user.add_roles(target_role, reason="Member color role")

        except discord.Forbidden:
            embed = make_embed(
                title="Permission Denied",
                description="I was blocked from creating or assigning that role. Check my role position and **Manage Roles** permission.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = make_embed(
            title="Color Role Updated",
            description=(
                f"**Role:** {target_role.mention} (`{target_role.name}`)\n"
                f"**Hex:** `{hex_code.upper()}`"
            ),
        )
        await interaction.followup.send(embed=embed)

    @color_group.command(
        name="remove",
        description="Remove yourself from your current color role.",
    )
    async def color_remove(self, interaction: discord.Interaction) -> None:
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
                description="I need the **Manage Roles** permission to remove color roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        removed = await self._cleanup_previous_color_roles(interaction.user)
        if removed:
            embed = make_embed(
                title="Color Role Removed",
                description=f"Removed **{', '.join(removed)}** from your profile.",
            )
        else:
            embed = make_embed(
                title="No Color Role",
                description="You don't currently have a `color:` role assigned.",
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @color_group.command(
        name="preview",
        description="Check what role name and hex code a color resolves to without applying it.",
    )
    @app_commands.describe(
        color="A hex code (like #d17bff) or a common color name (like red or blue)."
    )
    async def color_preview(
        self, interaction: discord.Interaction, color: str
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        resolved = await self._resolve_color_request(color)
        if not resolved:
            embed = make_embed(
                title="Invalid Color",
                description=f"`{color}` is not a recognized color name or valid hex code.",
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        role_name, hex_code = resolved
        embed = make_embed(
            title="Color Preview",
            description=(
                f"**Role Name:** `{role_name}`\n"
                f"**Hex Code:** `{hex_code.upper()}`"
            ),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ColorRoles(bot))