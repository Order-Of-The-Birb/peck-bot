import logging
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from cogs.ai import PeckAICog
from cogs.listeners import Listeners
from utils.bot import ChannelIDs


class DiscordReplyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot = SimpleNamespace(
            user=SimpleNamespace(id=123), botIDs=[123], peckServer=12,
            channelIDs={ChannelIDs.WTNEWS: 14}, db=SimpleNamespace(getByDID=lambda _: []),
            logLevel=logging.WARNING, get_cog=Mock(),
        )
        self.ai = SimpleNamespace(answer=AsyncMock(return_value="Peckbot answers"))
        bot.get_cog.return_value = PeckAICog(bot, self.ai)
        self.listeners = Listeners(bot)
        self.reference = discord.MessageReference(message_id=20, channel_id=15, guild_id=12)
        self.parent = Mock(spec=discord.Message)
        self.parent.author = bot.user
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
        self.ai.answer.assert_awaited_once_with(self.message.content, default_timezone=None)
        self.assertEqual(self.message.reply.await_args.args, ("Peckbot answers",))
        self.message.channel.fetch_message.assert_not_awaited()
        self.message.channel.send.assert_not_awaited()

    async def test_unresolved_reply_looks_up_the_original_once(self):
        self.message.channel.fetch_message.return_value = self.parent
        await self.listeners.on_message(self.message)
        self.message.channel.fetch_message.assert_awaited_once_with(20)
        self.ai.answer.assert_awaited_once_with(self.message.content, default_timezone=None)

    async def test_explicit_mention_still_works_and_does_not_resolve_the_reply(self):
        self.message.content = "  <@123>, Can you clarify?"
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_awaited_once_with("Can you clarify?", default_timezone=None)
        self.message.channel.fetch_message.assert_not_awaited()

    async def test_reply_to_someone_else_does_not_trigger_ai(self):
        self.parent.author = SimpleNamespace(id=456)
        self.reference.resolved = self.parent
        await self.listeners.on_message(self.message)
        self.ai.answer.assert_not_awaited()
        self.message.reply.assert_not_awaited()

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
