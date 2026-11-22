# RIT SAGA Discord Bot

A modular Discord bot built with **Python** and **`discord.py` (v2.3+)**.

---

## Features & Modules

### Core (`main.py` & `utils.py`)
* **`/ping`** — Check the bot's WebSocket latency.
* **`/module list`** — View all available modules in `cogs/` and their load status *(Admin only)*.
* **`/module load <name>`** — Load a module dynamically without restarting *(Admin only)*.
* **`/module unload <name>`** — Unload an active module *(Admin only)*.
* **`/module reload <name>`** — Reload a module after editing its code *(Admin only)*.

### 1. Cross-Server Sync (`cogs/server_sync.py`)
Mirrors historical messages from a specified UTC date up to the present across matching channel names on a second server, then transitions into real-time syncing.
* Uses channel webhooks to copy the original author's **display name** and **avatar**.
* Re-uploads images, videos, files, and stickers
* Persists progress in `data/sync_state.json`
* **Commands**:
  * `/sync start <target_server_id> <start_date>` — Backfill from `YYYY-MM-DD` or `YYYY-MM-DD HH:MM` (UTC) and keep matching channels synced.
  * `/sync status` — Check backfill/sync progress and active channel counts.
  * `/sync stop` — Stop transferring and syncing messages.

### 2. Custom Color Roles (`cogs/color_roles.py`)
Lets members self-assign custom color roles (`color: <Name>` or `color: #HEX`) using hex codes or common color names.
* Automatically resolves recognizable color names for hex codes (e.g., `#d17bff` → `color: Helio`) and falls back to `color: #rrggbb` otherwise.
* Automatically removes a member's previous color role when switching and deletes unused roles from the server.
* **Commands**:
  * `/color set <color>` — Equip a color role from a hex code (`#d17bff`), common name (`red`, `sky blue`), or existing server color.
  * `/color list` — List all existing `color:` roles in the server with hex codes and member counts.
  * `/color preview <color>` — Preview the resolved role name and hex code without applying it.
  * `/color remove` — Remove your current color role.

### 3. Custom Pronoun Roles (`cogs/pronoun_roles.py`)
Lets members create and stack custom `Subject/Object/Possessive` pronoun roles (e.g., `She/Her/Hers`, `They/Them/Theirs`).
* Automatically deletes pronoun roles when no members are using them.
* **Commands**:
  * `/pronoun set <subject> <object> <possessive>` — Add a pronoun role.
  * `/pronoun remove [pronouns]` — Remove a specific pronoun role or clear all of your pronoun roles.
  * `/pronoun list` — View all existing pronoun roles in the server.

### 4. Dead Man's Switch (`cogs/deadman_switch.py`)
Monitors a designated account's server activity and automatically grants a recovery role access to a private recovery channel if the account is inactive for 6 months (180 days) or is deleted.
* Resets the countdown automatically on messages, reactions, voice channel joins, slash commands, or manual check-ins.
* Sends courtesy DM reminders at **14 days** and **3 days** before triggering.
* Immediately unlocks the channel if the monitored account is deleted.
* **Commands**:
  * `/deadman setup <channel> <role> [inactivity_days] [user]` — Arm the switch (defaults to `180` days and monitors the command runner).
  * `/deadman checkin` — Manually reset the inactivity timer.
  * `/deadman status` — View the monitored account, last activity timestamp, and trigger deadline.
  * `/deadman test` — Verify channel permissions without triggering the switch.
  * `/deadman disable` — Disarm and remove the switch configuration.

### 5. Moderation (`cogs/moderation.py`)
Extensible moderation commands under the `/mod` command group.
* **Commands**:
  * `/mod rules <channel> [edit_message_id]` — Publish or edit a rules embed in a rules channel *(Requires Manage Server)*.

---

## Setup & Installation

### 1. Discord Developer Portal Configuration
1. Create an application and bot in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Under **Bot → Privileged Gateway Intents**, enable:
   * **Message Content Intent** *(required for `server_sync`)*
   * **Server Members Intent** *(required for role member tracking in `color_roles` and `pronoun_roles`)*
3. Under **OAuth2 → URL Generator**, select the **`bot`** and **`applications.commands`** scopes with the following permissions:
   * `View Channels`
   * `Send Messages`
   * `Embed Links`
   * `Read Message History`
   * `Manage Roles`
   * `Manage Webhooks`
   * `Manage Permissions`

### 2. Local Installation
```bash
git clone <your-repo-url>
cd rit-discord-bot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Add your DISCORD_TOKEN to .env
```

### 3. Running in the Background (`tmux`)
```bash
tmux new -s discord-bot
python main.py
```
Press **`Ctrl+B`**, then **`D`** to detach from `tmux` while keeping the bot running. Reattach later with `tmux attach -t discord-bot`.

---

## Server Setup Checklist

* **Role Hierarchy:** In **Server Settings → Roles**, drag the bot's role **above** all generated `color:` and pronoun roles so it can assign, position, and clean them up.
* **Dead Man's Switch Channel Access:** Explicitly add the bot to your private recovery channel's permissions with **View Channel**, **Manage Permissions**, and **Send Messages**, then verify with `/deadman test`.
* **Cross-Server Sync:** Invite the bot to both the source and destination servers before running `/sync start`.

---

## Adding a New Module

Create a new file in `cogs/` (e.g., `cogs/example.py`) using `make_embed` from `utils.py`:

```python
import discord
from discord import app_commands
from discord.ext import commands
from utils import make_embed


class Example(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="hello", description="Example modular command.")
    async def hello(self, interaction: discord.Interaction) -> None:
        embed = make_embed(title="Hello!", description="Loaded from a custom module.")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Example(bot))
```

Load it immediately in Discord with `/module load example`.