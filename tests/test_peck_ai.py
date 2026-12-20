import asyncio
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

import aiohttp
import discord

from cogs.ai import HISTORY_TTL, PeckAICog
from modules.peck_ai import DEFAULT_MODEL, PeckAI, PeckAIError
from modules.peck_lookup import LOOKUP_ERROR, format_lookup, match_lookup
from utils.bot import ChannelIDs
from utils.wt import SQBLookupError


class LookupTests(unittest.TestCase):
    def test_references_and_comparisons_are_not_vehicle_names(self):
        for prompt in (
            "What BR is it in RB?", "What BR is the second one?", "What BR is the F-2 vs the F-16?",
            "What BR is the BMP-T and the T-80BVM in RB, and are they under the next SQB cap?",
            "What's the BR of the F-2 compared to the F-16?", "What BR is this?",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(match_lookup(prompt))
        self.assertEqual(match_lookup("What BR is the IT-1?").vehicle, "IT-1")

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

    async def converse(self, question, parent=None, author=9):
        self.message.author.id = author
        self.message.type = discord.MessageType.reply if parent else discord.MessageType.default
        self.message.content = question if parent else f"<@123> {question}"
        self.message.reference = SimpleNamespace(channel_id=15, message_id=parent.id, resolved=parent) if parent else None
        sent = Mock(spec=discord.Message)
        sent.author, sent.id = self.bot.user, 100 + self.message.reply.await_count

        async def reply(content, **kwargs):
            self.assertEqual(kwargs["allowed_mentions"].to_dict()["parse"], [])
            self.assertFalse(kwargs["mention_author"])
            sent.content = content
            return sent

        self.message.reply.side_effect = reply
        self.assertTrue(await self.cog.handle_message(self.message))
        return sent

    async def test_numbered_selection_and_mode_change_stay_available_when_busy(self):
        ambiguous = {"status": "ambiguous", "candidates": [
            {"vehicle": "F-2A", "vehicle_id": "jet_1"},
            {"vehicle": "F-2A ADTW", "vehicle_id": "jet_2", "premium": True},
        ]}
        resolved = {"status": "ok", "vehicle": "F-2A ADTW", "vehicle_id": "jet_2",
                    "battle_ratings": {"air": {"RB": "13.0", "SB": "12.0"}}}
        with patch("modules.peck_ai.get_vehicle_br", return_value=ambiguous) as wiki:
            async with self.cog.inference:
                options = await self.converse("What BR is the F-2 in RB?")
                self.assertIn("2. F-2A ADTW", options.content)
                wiki.return_value = resolved
                for prompt in ("2", "#2", "the second one", "what BR is the 2nd one?", "the premium one"):
                    with self.subTest(prompt=prompt):
                        selected = await self.converse(prompt, options)
                        self.assertEqual(wiki.await_args.args[1], "jet_2")
                        self.assertIn("RB **13.0**", selected.content)
                        self.assertNotIn("SB", selected.content)
                switched = await self.converse("What BR is it in SB?", selected)
                self.assertEqual(wiki.await_args.args[1], "jet_2")
                self.assertIn("SB **12.0**", switched.content)
                self.assertNotIn("RB", switched.content)
                await self.converse("the first one in AB", options)
                self.assertEqual(wiki.await_args.args[1], "jet_1")
        self.ai.answer.assert_not_awaited()

        await self.converse("SB?", selected)
        self.ai.answer.assert_awaited_once()
        await self.converse("How does that compare to the SQB cap?", switched)
        history = self.ai.answer.await_args.kwargs["history"]
        self.assertIn("vehicle_id=jet_2", history[-1][1])
        self.assertIn("mode=SB", history[-1][1])
        self.assertNotIn("12.0", history[-1][1])

    async def test_ambiguous_choices_keep_ids_for_model_followups_only(self):
        ambiguous = {"status": "ambiguous", "candidates": [
            {"vehicle": "Jet A", "vehicle_id": "jet_1", "premium": True},
            {"vehicle": "Jet B", "vehicle_id": "jet_2", "premium": True},
        ]}
        with patch("modules.peck_ai.get_vehicle_br", return_value=ambiguous):
            options = await self.converse("What BR is the Jet?")
            self.assertNotIn("jet_1", options.content)
            await self.converse("the premium one", options)
        history = self.ai.answer.await_args.kwargs["history"]
        self.assertIn("1. vehicle_id=jet_1, 2. vehicle_id=jet_2", history[-1][1])

    async def test_only_the_selected_branch_and_last_three_pairs_reach_airbot(self):
        with patch("modules.peck_ai.get_vehicle_br", return_value={"status": "not_found"}):
            first = await self.converse("What BR is A1?")
            second = await self.converse("What BR is A2?", first)
        third = await self.converse("Compare them", second)
        self.ai.answer.assert_awaited_once_with("Compare them", default_timezone=None, history=(
            ("What BR is A1?", first.content), ("What BR is A2?", second.content),
        ))
        fourth = await self.converse("Explain", third)
        await self.converse("Summarize", fourth)
        self.assertEqual(self.ai.answer.await_args.kwargs["history"], (
            ("What BR is A2?", second.content), ("Compare them", "General chat"), ("Explain", "General chat"),
        ))
        await self.converse("<@123> Different topic", first)
        self.assertEqual(self.ai.answer.await_args.kwargs["history"], (("What BR is A1?", first.content),))
        await self.converse("New question")
        self.ai.answer.assert_awaited_with("New question", default_timezone=None)

    async def test_other_authors_edits_expiration_and_eviction_keep_only_the_public_quote(self):
        with patch("cogs.ai.monotonic", return_value=100.0) as clock:
            original = await self.converse("private question")
            await self.converse("why", original, author=10)
            self.assertEqual(json.loads(self.ai.answer.await_args.args[0]), {
                "previous_peck_reply": "General chat", "question": "why",
            })
            self.assertNotIn("history", self.ai.answer.await_args.kwargs)
            original.content = "Edited answer"
            await self.converse("again", original)
            self.assertNotIn("history", self.ai.answer.await_args.kwargs)
            original.content = "General chat"
            clock.return_value += HISTORY_TTL
            await self.converse("after expiry", original)
            self.assertNotIn("history", self.ai.answer.await_args.kwargs)
            self.assertEqual(len(self.cog._turns), 1)
            with patch("cogs.ai.MAX_SAVED_REPLIES", 1):
                older = await self.converse("first")
                await self.converse("second")
                await self.converse("about the first", older)
                self.assertNotIn("history", self.ai.answer.await_args.kwargs)
                self.assertEqual(len(self.cog._turns), 1)
            await self.cog.cog_unload()
            self.assertFalse(self.cog._turns)

    async def test_typing_errors_are_cosmetic_and_failures_leave_no_history(self):
        self.message.channel = MagicMock(spec=discord.TextChannel)
        self.message.channel.id = 15
        self.message.channel.typing.return_value.__aenter__.side_effect = OSError("typing failed")
        self.ai.answer.side_effect = [PeckAIError("offline"), "A" * 2200]
        with self.assertLogs("cogs.ai", "WARNING"):
            failed = await self.converse("Hi")
        self.assertNotIn(failed.id, self.cog._turns)
        self.assertFalse(self.cog.inference.locked())
        sent = await self.converse("Hi again")
        self.assertEqual(self.message.channel.typing.call_count, 2)
        self.assertEqual(len(sent.content), 2000)
        self.assertEqual(self.cog._turns[sent.id].reply, sent.content)

    async def test_attachment_only_request_does_not_invoke_the_model(self):
        self.message.attachments = [object()]
        self.assertIn("only read text", await self.ask(""))
        self.ai.answer.assert_not_awaited()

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
    def setUp(self):
        self.ai = PeckAI("http://127.0.0.1:1234/v1", DEFAULT_MODEL)
        self.addAsyncCleanup(self.ai.close)

    @staticmethod
    def tool(identifier, name="get_sqb_rank", args="{}"):
        return {"id": identifier, "type": "function", "function": {"name": name, "arguments": args}}

    @staticmethod
    def batch(*calls):
        return {"finish_reason": "tool_calls", "message": {"tool_calls": list(calls)}}

    async def test_model_options_history_and_no_reasoning_in_discord(self):
        session = Mock(post=Mock(return_value=MagicMock()), close=AsyncMock())
        completion = {"model": DEFAULT_MODEL, "choices": [{"finish_reason": "stop", "message": {
            "reasoning_content": "hidden", "content": "<think>hidden\ntext</think>Here you go.",
        }}]}
        with (
            patch("modules.peck_ai.aiohttp.ClientSession", return_value=session),
            patch("modules.peck_ai._json_object", return_value=completion),
            self.assertLogs("modules.peck_ai", "INFO") as logs,
        ):
            answer = await self.ai.answer("a private question", history=(("Earlier question", "Earlier answer"),))
            self.assertEqual(answer, "Here you go.")
            payload = session.post.call_args.kwargs["json"]
            self.assertEqual(payload["model"], "qwen4-35b-a3b")
            self.assertEqual(payload["reasoning_effort"], "off")
            self.assertNotIn("chat_template_kwargs", payload)
            self.assertEqual([message["role"] for message in payload["messages"]], ["system", "user"])
            self.assertEqual(json.loads(payload["messages"][-1]["content"]), {
                "previous_turns": [{"question": "Earlier question", "peck_reply": "Earlier answer"}],
                "question": "a private question",
            })
            gemma = PeckAI("http://127.0.0.1:1234/v1", "gemma-4-heretic")
            self.addAsyncCleanup(gemma.close)
            await gemma.answer("Hello")
            payload = session.post.call_args.kwargs["json"]
            self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
            self.assertNotIn("reasoning_effort", payload)
        self.assertIn(DEFAULT_MODEL, logs.output[0])
        self.assertEqual(logs.records[-1].levelno, logging.WARNING)
        self.assertNotIn("private question", str(logs.output))

    async def test_discord_timestamps_must_come_from_a_fresh_tool_call(self):
        stamp = "<t:1797814800:F>"
        final = {"message": {"content": f"Next week starts {stamp}"}}
        batch = self.batch(self.tool("week", "get_sqb_brackets"))
        with (
            patch.object(self.ai, "_complete", side_effect=[final, batch, final]),
            patch("modules.peck_ai.get_sqb_brackets", return_value={"brackets": [{"discord_start": stamp}]}),
        ):
            with self.assertRaises(PeckAIError):
                await self.ai.answer("When?", history=(("Last question", stamp),))
            self.assertIn(stamp, await self.ai.answer("When?"))

    async def test_timestamp_style_can_change_but_epoch_cannot(self):
        for stamp in ("<t:123:R>", "<t:123>", "<t:123:F> <t:124:F>"):
            batch = self.batch(self.tool("week", "get_sqb_brackets"))
            with (
                self.subTest(stamp=stamp),
                patch.object(self.ai, "_complete", side_effect=[batch, {"message": {"content": stamp}}]),
                patch("modules.peck_ai.get_sqb_brackets", return_value={"discord_start": "<t:123:F>"}),
            ):
                if "124" in stamp:
                    with self.assertRaises(PeckAIError):
                        await self.ai.answer("When?")
                else:
                    self.assertEqual(await self.ai.answer("When?"), stamp)

    async def test_connect_retry_reuses_lookups_and_does_not_replay_a_sent_request(self):
        batch = self.batch(self.tool("rank"))
        final = {"message": {"content": "Rank 42"}}
        with (
            patch.object(self.ai, "_complete", side_effect=[
                batch, aiohttp.ConnectionTimeoutError(), final, aiohttp.ServerTimeoutError(),
                aiohttp.ConnectionTimeoutError(), aiohttp.ConnectionTimeoutError(),
            ]) as complete,
            patch("modules.peck_ai.get_sqb_rank", return_value={"status": "ok", "rank": 42}) as rank,
            self.assertLogs("modules.peck_ai", "WARNING"),
        ):
            self.assertEqual(await self.ai.answer("Rank?"), "Rank 42")
            rank.assert_awaited_once()
            with self.assertRaises(PeckAIError):
                await self.ai.answer("No replay")
            self.assertEqual(complete.await_count, 4)
            with self.assertRaises(PeckAIError):
                await self.ai.answer("Offline")
            self.assertEqual(complete.await_count, 6)

    async def test_parallel_comparison_keeps_ids_and_deduplicates_per_question(self):
        calls = self.batch(
            self.tool("a", "get_vehicle_br", '{"vehicle":"A1"}'),
            self.tool("b", "get_vehicle_br", '{"vehicle":"B1"}'),
            self.tool("c", "get_sqb_today"),
            self.tool("d", "get_vehicle_br", '{"vehicle": "A1"}'),
        )
        repeat = self.batch(self.tool("again", "get_sqb_today"))
        final = {"message": {"content": "Answer"}, "finish_reason": "stop"}
        started = asyncio.Event()
        seen = []

        async def run(name, arguments, tz):
            seen.append((name, arguments, tz))
            if len(seen) == 3:
                started.set()
            await asyncio.wait_for(started.wait(), timeout=1)
            return {"status": "ok", **arguments}

        with (
            patch.object(self.ai, "_complete", side_effect=[calls, repeat, final, calls, final]) as complete,
            patch.object(self.ai, "_run_lookup", side_effect=run),
        ):
            self.assertEqual(await self.ai.answer("Compare them", default_timezone=2), "Answer")
            self.assertEqual(len(seen), 3)
            self.assertIn(("get_sqb_today", {}, 2), seen)
            messages, allow_tools = complete.await_args.args
            self.assertFalse(allow_tools)
            replies = [message for message in messages if message["role"] == "tool"]
            self.assertEqual([item["tool_call_id"] for item in replies], ["a", "b", "c", "d", "again"])
            self.assertEqual(replies[0]["content"], replies[3]["content"])
            self.assertEqual(replies[2]["content"], replies[4]["content"])
            await self.ai.answer("Compare again")
            self.assertEqual(len(seen), 6)

    async def test_rejects_incomplete_or_malformed_batches_before_any_lookup(self):
        for answer in (
            {**self.batch(self.tool("a")), "finish_reason": "length"},
            self.batch(self.tool("a"), self.tool("a")),
            self.batch(*(self.tool(str(i)) for i in range(5))),
            {"message": {"content": "<think>unfinished"}},
            {"message": {"content": "<tool_call>internal</tool_call>"}},
            {"message": {"content": "not finished"}, "finish_reason": "length"},
        ):
            with (
                self.subTest(answer=answer),
                patch.object(self.ai, "_complete", return_value=answer),
                patch.object(self.ai, "_run_lookup") as lookup,
                self.assertRaises(PeckAIError),
            ):
                await self.ai.answer("question")
            lookup.assert_not_awaited()

    async def test_invalid_tool_arguments_reject_entire_batch_with_specific_error(self):
        for args in ("broken", "[]"):
            answer = self.batch(self.tool("a"), self.tool("b", args=args))
            with (
                self.subTest(args=args),
                patch.object(self.ai, "_complete", return_value=answer),
                patch.object(self.ai, "_run_lookup") as lookup,
                self.assertRaisesRegex(PeckAIError, "invalid tool arguments"),
            ):
                await self.ai.answer("question")
            lookup.assert_not_awaited()

    async def test_duplicate_id_in_later_round_rejects_entire_batch(self):
        first = self.batch(self.tool("a"))
        second = self.batch(self.tool("b", "get_sqb_today"), self.tool("a"))
        with (
            patch.object(self.ai, "_complete", side_effect=[first, second]),
            patch.object(self.ai, "_run_lookup", return_value={"status": "ok"}) as lookup,
            self.assertRaisesRegex(PeckAIError, "duplicated"),
        ):
            await self.ai.answer("Compare")
        lookup.assert_awaited_once()

    async def test_mixed_failure_still_passes_successful_facts_to_model(self):
        batch = self.batch(self.tool("rank"), self.tool("time", "get_sqb_today"))
        final = {"message": {"content": "Rank unavailable. Cap is 10.0."}}
        with (
            patch.object(self.ai, "_complete", side_effect=[batch, final]) as complete,
            patch("modules.peck_ai.get_sqb_rank", side_effect=TimeoutError),
            patch("modules.peck_ai.get_sqb_today", return_value={"max_br": 10.0}),
            self.assertLogs("modules.peck_ai", "WARNING"),
        ):
            self.assertIn("10.0", await self.ai.answer("Our rank and cap?"))
        messages = complete.await_args.args[0]
        self.assertEqual(json.loads(messages[-2]["content"])["status"], "lookup_failed")
        self.assertEqual(json.loads(messages[-1]["content"])["max_br"], 10.0)

    async def test_tool_limit_applies_to_whole_question_and_cannot_be_overridden(self):
        def batch(start, end):
            return self.batch(*(self.tool(str(i), "get_vehicle_br", json.dumps({"vehicle": f"A{i}"}))
                                for i in range(start, end)))

        with (
            patch.object(self.ai, "_complete", side_effect=[batch(1, 5), batch(5, 7), batch(7, 8)]) as complete,
            patch("modules.peck_ai.get_vehicle_br", return_value={"status": "not_found"}) as wiki,
            self.assertRaises(PeckAIError),
        ):
            await self.ai.answer("Compare everything")
        self.assertEqual(wiki.await_count, 6)
        self.assertFalse(complete.await_args.args[1])

    async def test_multi_role_vehicle_groups_air_and_ground_without_mutating_the_wiki_data(self):
        result = {"status": "ok", "vehicle": "F-2A ADTW", "battle_ratings": {
            "air": {"RB": "13.0", "SB": "13.0"}, "ground": {"RB": "12.0", "SB": "12.0"},
        }}
        batch = self.batch(self.tool("jet", "get_vehicle_br", '{"vehicle":"F-2A ADTW"}'))
        with (
            patch.object(self.ai, "_complete", side_effect=[batch, {"message": {"content": "Answer"}}]) as complete,
            patch("modules.peck_ai.get_vehicle_br", return_value=result),
        ):
            await self.ai.answer("Compare this vehicle to the cap.")
        data = json.loads(complete.await_args.args[0][-1]["content"])
        self.assertEqual(data["ratings_by_mode"]["SB"], "Air 13.0 · Ground 12.0")
        self.assertNotIn("AB", data["ratings_by_mode"])
        self.assertIn("battle_ratings", result)

    async def test_command_help_grants_no_execution_and_brackets_accept_no_arguments(self):
        with patch("modules.peck_ai.get_sqb_brackets") as brackets:
            self.assertEqual(await self.ai._run_lookup("get_sqb_brackets", {"date": "tomorrow"}, None),
                             {"status": "invalid_arguments"})
            brackets.assert_not_awaited()
        self.assertEqual(await self.ai._run_lookup("role get", {"role": "sqb ping"}, None),
                         {"status": "unknown_tool"})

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
