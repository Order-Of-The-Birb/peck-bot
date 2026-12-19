import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.ai import PeckAICog
from cogs.listeners import Listeners
from modules.peck_lookup import Lookup, LookupReply, format_lookup, match_lookup
from utils.bot import ChannelIDs


class DiscordReplyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot = SimpleNamespace(
            user=SimpleNamespace(id=123), botIDs=[123], peckServer=12,
            channelIDs={ChannelIDs.WTNEWS: 14}, db=SimpleNamespace(getByDID=lambda _: []),
            logLevel=logging.WARNING, get_cog=Mock(), get_context=AsyncMock(return_value=SimpleNamespace(valid=False)),
        )
        self.ai = SimpleNamespace(
            answer=AsyncMock(return_value="Peckbot answers"), answer_lookup=AsyncMock(return_value=LookupReply("BR")),
        )
        bot.get_cog.return_value = PeckAICog(bot, self.ai)
        self.listeners = Listeners(bot)
        self.reference = discord.MessageReference(message_id=20, channel_id=15, guild_id=12)
        self.parent = Mock(spec=discord.Message)
        self.parent.author = bot.user
        self.parent.content = format_lookup(Lookup("get_vehicle_br"), {
            "status": "ambiguous",
            "candidates": [{"vehicle": "F-2A"}, {"vehicle": "F-2A ADTW", "description": "Japan · Premium"}],
        })
        self.message = SimpleNamespace(
            guild=SimpleNamespace(id=12),
            channel=SimpleNamespace(id=15, fetch_message=AsyncMock(), send=AsyncMock()),
            author=SimpleNamespace(id=9, bot=False), webhook_id=None,
            type=discord.MessageType.reply, reference=self.reference, mentions=[],
            content="Can you clarify?", reply=AsyncMock(),
        )

    async def test_direct_reply_with_ping_off_goes_only_to_ai(self):
        self.reference.resolved = self.parent
        self.message.content = "Trevor, can you clarify?"
        await self.listeners.on_message(self.message)
        self.assertEqual(json.loads(self.ai.answer.await_args.args[0]),
                         {"previous_peck_reply": self.parent.content, "question": self.message.content})
        self.assertEqual(self.message.reply.await_args.args, ("Peckbot answers",))
        self.message.channel.fetch_message.assert_not_awaited()
        self.message.channel.send.assert_not_awaited()

    async def test_unresolved_reply_looks_up_the_original_once(self):
        self.message.content = "The second one."
        self.message.channel.fetch_message.return_value = self.parent
        await self.listeners.on_message(self.message)
        self.message.channel.fetch_message.assert_awaited_once_with(20)
        self.assertEqual(json.loads(self.ai.answer.await_args.args[0]), {
            "previous_peck_reply": "Which vehicle did you mean? Reply with a number.\n1. F-2A\n2. F-2A ADTW (Japan · Premium)",
            "question": "The second one.",
        })

    async def test_leading_mention_keeps_the_parent_and_limits_its_size(self):
        self.message.content = "  <@!123>, The premium one."
        self.parent.content = "X" * 2100
        self.reference.resolved = self.parent
        await self.listeners.on_message(self.message)
        self.assertEqual(json.loads(self.ai.answer.await_args.args[0]), {
            "question": "The premium one.", "previous_peck_reply": "X" * 2000,
        })
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_explicit_mention_to_someone_else_excludes_their_message(self):
        self.parent.author = SimpleNamespace(id=456)
        self.reference.resolved = self.parent
        self.message.content = "<@123> Hello"
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_awaited_once_with("Hello", default_timezone=None)
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_registered_command_in_a_reply_bypasses_ai_and_keywords(self):
        self.listeners.bot.get_context.return_value.valid = True
        for command in (".pt help", ".pt help upvote", ".pt help trevor"):
            with self.subTest(command=command):
                self.message.content = command
                await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.channel.fetch_message.assert_not_awaited()
        self.message.channel.send.assert_not_awaited()

    async def test_mention_in_a_direct_lookup_does_not_fetch_the_parent(self):
        self.message.content = "<@123> What BR is the F-16?"
        with patch("cogs.ai.match_lookup", wraps=match_lookup) as match:
            await self.listeners.on_message(self.message)
        match.assert_called_once_with("What BR is the F-16?")
        self.ai.answer_lookup.assert_awaited_once()
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_unmentioned_lookup_checks_the_uncached_parent_author(self):
        self.message.content = "What BR is the F-16?"
        self.message.channel.fetch_message.return_value = self.parent
        self.parent.author = SimpleNamespace(id=456)
        await self.listeners.on_message(self.message)
        self.message.channel.fetch_message.assert_awaited_once_with(20)
        self.ai.answer_lookup.assert_not_awaited()
        self.message.reply.assert_not_awaited()

        self.message.channel.fetch_message.reset_mock()
        self.parent.author = self.listeners.bot.user
        await self.listeners.on_message(self.message)
        self.message.channel.fetch_message.assert_awaited_once_with(20)
        self.ai.answer_lookup.assert_awaited_once_with(Lookup("get_vehicle_br", "F-16"), default_timezone=None)
        self.ai.answer.assert_not_awaited()

    async def test_reply_to_someone_else_does_not_trigger_ai(self):
        self.parent.author = SimpleNamespace(id=456)
        self.reference.resolved = self.parent
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.reply.assert_not_awaited()

    async def test_resolved_reply_in_another_channel_cannot_supply_context(self):
        self.reference.resolved = self.parent
        self.message.channel.id = 16
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.content = "<@123> Hi"
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_awaited_once_with("Hi", default_timezone=None)
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_forwarding_a_peckbot_message_does_not_trigger_ai(self):
        self.message.type = discord.MessageType.default
        self.reference.resolved = self.parent
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_deleted_reply_parent_does_not_trigger_ai_or_fetch(self):
        self.reference.resolved = discord.DeletedReferencedMessage(self.reference)
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_missing_parent_falls_through(self):
        self.message.channel.fetch_message.side_effect = discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found"), "Unknown Message"
        )
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.reply.assert_not_awaited()

    async def test_missing_parent_keeps_an_explicit_question(self):
        self.message.content = "<@123> Hello"
        self.message.channel.fetch_message.side_effect = discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found"), "Unknown Message"
        )
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_awaited_once_with("Hello", default_timezone=None)
