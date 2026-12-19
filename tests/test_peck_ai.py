import asyncio
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

import aiohttp
import discord

from cogs.ai import PeckAICog
from modules.peck_ai import PeckAI
from modules.peck_lookup import LOOKUP_ERROR, format_lookup, match_lookup
from utils.bot import ChannelIDs
from utils.wt import SQBLookupError


class LookupTests(unittest.TestCase):
    def test_compound_sqb_question_and_mode_specific_vehicle(self):
        sqb = match_lookup("What SQB tier is today? When does it start in my local time?")
        self.assertEqual(sqb.tool, "get_sqb_today")
        vehicle = match_lookup("What's the battle rating of the F-2 Premium from Japan in Realistic Battles?")
        self.assertEqual(vehicle.vehicle, "F-2 Premium from Japan")
        self.assertEqual(vehicle.mode, "RB")
        for question in (
            "Who has the top 3 SQB ratings in PECK?",
            "Show PECK's top 3 players",
            "Who are the top 3 players in PECK?",
        ):
            with self.subTest(question=question):
                members = match_lookup(question)
                self.assertEqual(members.tool, "get_sqb_leaderboard")
                self.assertEqual(members.limit, 3)
        for question in ("Who are the top 3 players?", "Who are the top 3 SQB players?", "Show top member ratings"):
            with self.subTest(question=question):
                self.assertIsNone(match_lookup(question))
        self.assertEqual(match_lookup("Who are the top 3 PECK players?").limit, 3)

    def test_closed_sqb_queue_still_shows_cap_and_next_start(self):
        result = format_lookup(match_lookup("What BR is SQB at currently?"), {
            "active_window": None,
            "next_window": {"max_br": 10.7, "discord_start": "<t:1794790800:F>"},
            "max_br": 12.0,
        })
        for value in ("12.0", "closed", "<t:1794790800:F>", "10.7"):
            self.assertIn(value, result)


class DiscordLookupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = SimpleNamespace(
            user=SimpleNamespace(id=123), peckServer=12,
            channelIDs={ChannelIDs.WTNEWS: 14}, db=SimpleNamespace(getByDID=lambda _: []),
        )
        self.ai = PeckAI("http://127.0.0.1:1234/v1", "unused")
        self.addAsyncCleanup(self.ai.close)
        self.ai.answer = AsyncMock(return_value="General chat")
        self.cog = PeckAICog(self.bot, self.ai)
        self.message = SimpleNamespace(
            guild=SimpleNamespace(id=12), channel=SimpleNamespace(id=15),
            author=SimpleNamespace(id=9, bot=False), webhook_id=None, reply=AsyncMock(),
            type=discord.MessageType.default, reference=None,
        )

    async def ask(self, question):
        self.message.content = f"<@123>, {question}"
        await self.cog.handle_message(self.message)
        args = self.message.reply.await_args
        self.assertEqual(args.kwargs["allowed_mentions"].to_dict()["parse"], [])
        return args.args[0]

    async def test_screenshot_sequence_calls_data_even_with_ai_busy(self):
        self.bot.db.getByDID = lambda _: [SimpleNamespace(timezone=2)]
        sqb_result = {"max_br": 12.0, "next_window": {"discord_start": "<t:1794790800:F>"}}
        vehicles = [
            {"status": "ok", "vehicle": "F-2A ADTW", "battle_ratings": {"air": {"RB": "13.0"}}},
            {"status": "ok", "vehicle": "BMPT", "battle_ratings": {"ground": {"RB": "12.0"}}},
        ]
        with (
            patch("modules.peck_ai.get_sqb_today", return_value=sqb_result) as schedule,
            patch("modules.peck_ai.get_vehicle_br", side_effect=vehicles) as vehicle,
        ):
            async with self.cog.inference:
                self.assertIn("12.0", await self.ask("what BR is SQB at currently?"))
                self.assertIn("12.0", await self.ask("what's the current SQB BR?"))
                self.assertIn("12.0", await self.ask("Realistic Squadron Battles"))
                self.assertIn("Air: RB **13.0**", await self.ask("What BR is the F-2 Premium from Japan"))
                self.assertIn("Ground: RB **12.0**", await self.ask("what BR is the BMP-T"))
        self.ai.answer.assert_not_awaited()
        self.assertEqual(schedule.await_args_list, [call(timezone="UTC+02:00")] * 3)
        wiki_session = vehicle.await_args.args[0]
        self.assertEqual(vehicle.await_args_list, [
            call(wiki_session, "F-2 Premium from Japan"), call(wiki_session, "BMP-T"),
        ])

    async def test_squadron_position_uses_overall_rank(self):
        result = {"status": "ok", "rank": 234, "rating": 15144}
        with patch("modules.peck_ai.get_sqb_rank", return_value=result) as rank:
            for question in (
                "What is our squadron leaderboard position?",
                "I want to know on the squadron leaderboard on warthunder, where our squadron is placed",
                "Where do we rank on the SQB leaderboard?",
            ):
                with self.subTest(question=question):
                    reply = await self.ask(question)
                    self.assertIn("**#234**", reply)
                    self.assertIn("**15,144**", reply)
                    self.assertIn("clansleaderboard", reply)
        self.assertEqual(rank.await_args_list, [call()] * 3)
        self.ai.answer.assert_not_awaited()

    async def test_rank_lookup_distinguishes_no_match_from_upstream_failure(self):
        results = [{"status": "not_found"}, {"status": "unavailable"}]
        with patch("modules.peck_ai.get_sqb_rank", side_effect=results):
            self.assertIn("first 1,000 places", await self.ask("What is PECK's rank?"))
            self.assertIn("couldn’t verify", await self.ask("What is PECK's rank?"))

    async def test_expected_lookup_errors_warn_without_a_traceback(self):
        for error in (TimeoutError(), aiohttp.ClientConnectionError(), SQBLookupError()):
            with (
                self.subTest(error=type(error).__name__),
                patch("modules.peck_ai.get_sqb_rank", side_effect=error),
                self.assertLogs("modules.peck_ai", "WARNING") as logs,
            ):
                self.assertEqual(await self.ask("What is PECK's rank?"), LOOKUP_ERROR)
                record, = logs.records
                self.assertEqual(record.levelno, logging.WARNING)
                self.assertIn("get_sqb_rank", record.getMessage())
                self.assertIn(type(error).__name__, record.getMessage())
                self.assertIsNone(record.exc_info)

    async def test_lookup_bug_logs_traceback_and_replies_with_safe_error(self):
        with (
            patch("modules.peck_ai.get_sqb_rank", side_effect=KeyError("missing field")),
            self.assertLogs("modules.peck_ai", "ERROR") as logs,
        ):
            self.assertEqual(await self.ask("What is PECK's rank?"), LOOKUP_ERROR)

        self.assertIn("get_sqb_rank", logs.records[0].getMessage())
        self.assertIs(logs.records[0].exc_info[0], KeyError)

    async def test_member_ratings_keep_literal_player_names(self):
        result = {"status": "ok", "members": [
            {"name": "__Fantomas", "sqb_rating": 1384},
            {"name": "Mini_Phoenix", "sqb_rating": 1378},
            {"name": "Spetsnaz_GRU_", "sqb_rating": 1005},
        ]}
        with patch("modules.peck_ai.get_sqb_leaderboard", return_value=result) as leaderboard:
            reply = await self.ask("Who has the top 3 SQB ratings in PECK?")
        self.assertEqual(reply.splitlines()[1:4], [
            r"1. \_\_Fantomas — 1,384",
            r"2. Mini\_Phoenix — 1,378",
            r"3. Spetsnaz\_GRU\_ — 1,005",
        ])
        leaderboard.assert_awaited_once_with(3)
        self.ai.answer.assert_not_awaited()

    async def test_request_failure_is_not_vehicle_disambiguation(self):
        with patch("modules.peck_ai.get_vehicle_br", return_value={"status": "unavailable"}):
            reply = await self.ask("what BR is the BMP-T")
        self.assertIn("couldn’t look up", reply)
        self.assertIn("War Thunder Wiki", reply)

    async def test_general_chat_has_no_per_user_quota(self):
        for _ in range(5):
            self.assertEqual(await self.ask("Hello!"), "General chat")
        self.assertEqual(self.ai.answer.await_count, 5)

    async def test_chat_acknowledges_waiting_and_answers_if_airbot_frees_up(self):
        async with self.cog.inference:
            pending = asyncio.create_task(self.ask("Hello!"))
            await asyncio.sleep(0)
            self.assertIn("Airbot is busy", self.message.reply.await_args.args[0])
            self.ai.answer.assert_not_awaited()
        self.assertEqual(await pending, "General chat")

    async def test_chat_stops_waiting_if_airbot_stays_busy(self):
        with patch("cogs.ai.INFERENCE_WAIT_SECONDS", 0):
            async with self.cog.inference:
                self.assertIn("still busy", await asyncio.wait_for(self.ask("Hello!"), timeout=1))
                self.assertTrue(self.cog.inference.locked())
        self.ai.answer.assert_not_awaited()
        self.assertEqual(await self.ask("Hello again!"), "General chat")

    async def test_cog_load_starts_catalog_refresh_and_unload_cancels_it(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def maintain(session):
            started.set()
            try:
                await asyncio.Future()
            finally:
                self.assertFalse(session.closed)
                cancelled.set()

        with patch("modules.peck_ai.maintain_vehicle_catalog", side_effect=maintain) as refresh:
            await asyncio.wait_for(self.cog.cog_load(), timeout=1)
            await asyncio.wait_for(started.wait(), timeout=1)
            refresh.assert_awaited_once()
            self.assertFalse(cancelled.is_set())
            session = refresh.await_args.args[0]
            await self.cog.cog_unload()
        self.assertTrue(cancelled.is_set())
        self.assertTrue(session.closed)


class AirbotToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_airbot_tool_call_uses_local_lookup(self):
        ai = PeckAI("http://127.0.0.1:1234/v1", "unused")
        self.addAsyncCleanup(ai.close)
        session = Mock(post=Mock(return_value=MagicMock()), close=AsyncMock())
        lookup_result = {"status": "ok", "rank": 234, "rating": 15144}
        completions = [
            {"choices": [{"message": {"tool_calls": [{
                "id": "rank-1", "type": "function",
                "function": {"name": "get_sqb_rank", "arguments": "{}"},
            }]}}]},
            {"choices": [{"message": {"content": "PECK is at rank 234."}, "finish_reason": "stop"}]},
        ]
        with (
            patch("modules.peck_ai.aiohttp.ClientSession", return_value=session),
            patch("modules.peck_ai._json_object", side_effect=completions),
            patch("modules.peck_ai.get_sqb_rank", return_value=lookup_result) as rank,
        ):
            self.assertEqual(await ai.answer("Where does our squadron stand?"), "PECK is at rank 234.")

        rank.assert_awaited_once_with()
        self.assertEqual([request.args[0] for request in session.post.call_args_list], [
            "http://127.0.0.1:1234/v1/chat/completions",
            "http://127.0.0.1:1234/v1/chat/completions",
        ])
        session.get.assert_not_called()
        tool_message = session.post.call_args.kwargs["json"]["messages"][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(tool_message["tool_call_id"], "rank-1")
        self.assertEqual(json.loads(tool_message["content"]), lookup_result)
