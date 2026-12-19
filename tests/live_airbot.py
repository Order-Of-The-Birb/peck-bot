"""Opt-in live model checks. No Discord login, messages, user data or game services."""

import logging
import os
import unittest
from unittest.mock import patch

import discord
from discord.ext import commands

from cogs.clips import ClipsCog
from cogs.normal import NormalCog
from cogs.roles import RolesCog
from cogs.sqb import SQBCog
from modules.peck_ai import DEFAULT_MODEL, PeckAI


class LiveAirbotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        bot = await self.enterAsyncContext(commands.Bot(command_prefix=".pt ", intents=discord.Intents.none()))
        bot.logLevel = logging.WARNING
        for cog in (NormalCog, ClipsCog, RolesCog, SQBCog):
            await bot.add_cog(cog(bot))
        self.ai = PeckAI(
            os.environ["PECK_AI_BASE_URL"], os.getenv("PECK_AI_MODEL", "").strip() or DEFAULT_MODEL,
            command_tree=bot.tree,
        )
        self.addAsyncCleanup(self.ai.close)
        self.calls = []
        self.enterContext(patch.object(self.ai, "_run_lookup", side_effect=self.fixture))

    async def fixture(self, name, arguments, timezone):
        self.calls.append((name, arguments))
        if name == "get_vehicle_br":
            vehicle = arguments.get("vehicle", "")
            rating = {"BMP-T": "9.7", "T-80BVM": "10.3"}.get(vehicle)
            if rating:
                return {"status": "ok", "vehicle": vehicle, "battle_ratings": {"ground": {"RB": rating}}}
        if name == "get_sqb_today":
            return {"max_br": 11.0, "active_window": None, "next_window": {
                "max_br": 10.0, "discord_start": "<t:1797343200:F>",
            }}
        if name == "get_sqb_brackets":
            return {"status": "ok", "brackets": [
                {"status": "current", "max_br": 11.0},
                {"status": "next", "max_br": 8.7, "discord_start": "<t:1797814800:F>"},
            ]}
        return {"status": "unavailable"}

    async def test_help_uses_loaded_commands(self):
        for prompt, required in (
            ("How do I upload a Medal clip?", ("/clips upload", "medal")),
            ("Wie kriege ich den SQB Ping?", ("/role get", "sqb ping")),
        ):
            with self.subTest(prompt=prompt):
                answer = await self.ai.answer(prompt)
                for value in required:
                    self.assertIn(value, answer.lower(), answer)
                self.assertEqual(self.calls, [])

    async def test_comparison_uses_three_lookups_and_the_next_window(self):
        answer = await self.ai.answer("What BR is the BMP-T and the T-80BVM in RB, and are they under the next SQB cap?")
        self.assertCountEqual(self.calls, [
            ("get_vehicle_br", {"vehicle": "BMP-T"}), ("get_vehicle_br", {"vehicle": "T-80BVM"}),
            ("get_sqb_today", {}),
        ])
        for rating in ("9.7", "10.3"):
            self.assertIn(rating, answer)
        self.assertRegex(answer, r"\b10(?:\.0)?\b(?!\.\d)")
        self.assertNotIn("11.0", answer)

    async def test_weekly_bracket_followup(self):
        answer = await self.ai.answer(
            "When does the bracket change and what is the next cap?",
            history=(("What is today's SQB cap?", "Today's SQB cap is 11.0."),),
        )
        self.assertIn(("get_sqb_brackets", {}), self.calls)
        self.assertIn("8.7", answer)
