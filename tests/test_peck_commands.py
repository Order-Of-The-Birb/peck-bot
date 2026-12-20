import json
import logging
import unittest
from unittest.mock import Mock

import discord
from discord import app_commands
from discord.ext import commands

from cogs.clips import ClipsCog
from cogs.normal import NormalCog
from cogs.roles import RolesCog
from cogs.sqb import SQBCog
from modules.peck_commands import get_peck_commands


class CommandHelpTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_live_member_commands_and_public_option_labels(self):
        async with commands.Bot(command_prefix=".pt ", intents=discord.Intents.none()) as bot:
            bot.logLevel = logging.WARNING
            for cog in (NormalCog, ClipsCog, RolesCog, SQBCog):
                await bot.add_cog(cog(bot))

            result = get_peck_commands(bot.tree)
            self.assertEqual(result["status"], "ok")
            catalog = {item["name"]: item for item in json.loads(json.dumps(result))["commands"]}
            self.assertEqual(catalog["/role get"]["required_options"], {"role": ["sqb ping", "old timer"]})
            self.assertEqual(catalog["/role remove"]["required_options"], {"role": ["sqb ping"]})
            self.assertEqual(catalog["/download medal"]["required_options"], {"share_url": "string"})
            self.assertIn("Medal", catalog["/clips upload"]["description"])
            self.assertIn("War Thunder username", catalog["/apply"]["description"])
            self.assertEqual(catalog["/sqb brackets"], {
                "name": "/sqb brackets", "description": SQBCog.sqb_brackets.description,
            })
            for name in ("/role", "/sqb plan", "/sqb recruit", "/clips add_alias", "/clips remove_alias"):
                self.assertNotIn(name, catalog)

            bot.tree.remove_command("clips")
            self.assertNotIn("/clips upload", json.dumps(get_peck_commands(bot.tree)))

    async def test_missing_or_restricted_commands_do_not_advertise_help(self):
        tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        self.assertEqual(get_peck_commands(None), {"status": "unavailable"})
        self.assertEqual(get_peck_commands(tree), {"status": "unavailable"})
        check = Mock(side_effect=AssertionError("Checks must never run"))

        @tree.command(name="apply")
        @app_commands.check(check)
        async def checked(interaction: discord.Interaction):
            self.fail("Command must never run")

        @tree.command(name="info")
        @app_commands.default_permissions(manage_guild=True)
        async def restricted(interaction: discord.Interaction):
            self.fail("Command must never run")

        @tree.command(name="other")
        async def unlisted(interaction: discord.Interaction):
            self.fail("Command must never run")

        @tree.command(name="ge_to_gjn")
        @app_commands.choices(value=[app_commands.Choice(name=f"{i}" * 90, value=i) for i in range(6)])
        async def oversized(interaction: discord.Interaction, value: int):
            self.fail("Command must never run")

        group = app_commands.Group(
            name="role", description="Restricted roles", default_permissions=discord.Permissions(administrator=True),
        )
        tree.add_command(group)

        @group.command(name="get")
        async def restricted_group(interaction: discord.Interaction):
            self.fail("Command must never run")

        self.assertEqual(get_peck_commands(tree), {"status": "unavailable"})
        check.assert_not_called()
