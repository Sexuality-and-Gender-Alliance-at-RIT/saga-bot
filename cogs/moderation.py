import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed


class RulesModal(discord.ui.Modal, title="Publish Server Rules"):
    embed_title = discord.ui.TextInput(
        label="Title",
        placeholder="Server Rules",
        default="Server Rules",
        max_length=256,
        required=True,
    )
    rules_body = discord.ui.TextInput(
        label="Rules",
        style=discord.TextStyle.paragraph,
        placeholder="1. Be respectful to all members.\n2. Follow Discord's Terms of Service.\n...",
        max_length=4000,
        required=True,
    )
    footer_text = discord.ui.TextInput(
        label="Footer Note (Optional)",
        placeholder="By participating in this server, you agree to follow these rules.",
        max_length=2048,
        required=False,
    )

    def __init__(
        self,
        target_channel: discord.TextChannel,
        existing_message: discord.Message | None = None,
    ) -> None:
        super().__init__()
        self.target_channel = target_channel
        self.existing_message = existing_message

        if existing_message and existing_message.embeds:
            old = existing_message.embeds[0]
            if old.title:
                self.embed_title.default = old.title[:256]
            if old.description:
                self.rules_body.default = old.description[:4000]
            if old.footer and old.footer.text:
                self.footer_text.default = old.footer.text[:2048]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        embed = make_embed(
            title=self.embed_title.value.strip(),
            description=self.rules_body.value.strip(),
        )
        if self.footer_text.value and self.footer_text.value.strip():
            embed.set_footer(text=self.footer_text.value.strip())

        try:
            if self.existing_message:
                sent_msg = await self.existing_message.edit(embed=embed)
                action = "updated"
            else:
                sent_msg = await self.target_channel.send(embed=embed)
                action = "published"
        except discord.Forbidden:
            err = make_embed(
                title="Permission Denied",
                description=f"I don't have permission to post or edit messages in {self.target_channel.mention}.",
            )
            await interaction.response.send_message(embed=err, ephemeral=True)
            return
        except discord.HTTPException as e:
            err = make_embed(
                title="Failed to Send Rules",
                description=f"Discord rejected the rules embed:\n```{e}```",
            )
            await interaction.response.send_message(embed=err, ephemeral=True)
            return

        confirm = make_embed(
            title="Rules Published",
            description=(
                f"Server rules have been {action} in {self.target_channel.mention}.\n"
                f"[Jump to Message]({sent_msg.jump_url})"
            ),
        )
        await interaction.response.send_message(embed=confirm, ephemeral=True)


class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            missing = ", ".join(
                perm.replace("_", " ").title() for perm in error.missing_permissions
            )
            embed = make_embed(
                title="Missing Permissions",
                description=f"You need **{missing}** permission to use this command.",
            )
        else:
            embed = make_embed(
                title="Command Error",
                description=f"Something went wrong:\n```{error}```",
            )

        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- Slash Command Group ---
    mod_group = app_commands.Group(
        name="mod",
        description="Server moderation and administration commands.",
        default_permissions=discord.Permissions(moderate_members=True),
    )

    @mod_group.command(
        name="rules",
        description="Send (or edit) a formatted rules embed in a rules channel.",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        channel="The channel where the rules should be posted.",
        edit_message_id="Optional message ID of an existing bot rules post to update.",
    )
    async def mod_rules(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        edit_message_id: str | None = None,
    ) -> None:
        if not interaction.guild:
            return

        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            embed = make_embed(
                title="Missing Channel Permissions",
                description=(
                    f"I need **View Channel**, **Send Messages**, and **Embed Links** "
                    f"in {channel.mention}."
                ),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        target_message: discord.Message | None = None
        if edit_message_id:
            try:
                msg_id = int(edit_message_id.strip())
                target_message = await channel.fetch_message(msg_id)
            except ValueError:
                embed = make_embed(
                    title="Invalid Message ID",
                    description="Provide a valid numeric Discord message ID.",
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return
            except discord.NotFound:
                embed = make_embed(
                    title="Message Not Found",
                    description=f"No message with ID `{edit_message_id}` was found in {channel.mention}.",
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return
            except discord.Forbidden:
                embed = make_embed(
                    title="Missing Permission",
                    description=f"I need **Read Message History** in {channel.mention} to fetch that message.",
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return

            if target_message.author.id != self.bot.user.id:
                embed = make_embed(
                    title="Cannot Edit Message",
                    description="I can only edit rules embeds that I originally posted.",
                )
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return

        await interaction.response.send_modal(RulesModal(channel, target_message))

    # Add additional @mod_group.command(...) methods below as you expand moderation tools


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Moderation(bot))