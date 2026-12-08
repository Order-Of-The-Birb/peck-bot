import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from bot.config import Categories, Channels
from bot.extensions import ForumChannel
from utils.helper import find_clip_channel


class ClipRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_category_uses_channel_name_or_alias(self):
        channel = SimpleNamespace(name="123", topic="Pilot\n")
        config = Mock()
        category = Mock(spec=discord.CategoryChannel, text_channels=[channel])
        config.get.side_effect = {Categories.CLIPS: category}.get
        for name in ("123", "pilot"):
            self.assertIs(await find_clip_channel(config, f"{name} clips"), channel)
        self.assertIsNone(await find_clip_channel(config, "other clips"))

    async def test_forum_uses_member_thread_and_saved_alias(self):
        forum = Mock(spec=ForumChannel)
        config = Mock()
        config.get.side_effect = {Channels.CLIPS: forum}.get
        config.guild.get_member.return_value = SimpleNamespace(name="Pilot", display_name="Ace")
        target = SimpleNamespace(
            id=22, name="123", flags=SimpleNamespace(pinned=False), starter_message=None,
            fetch_message=AsyncMock(return_value=SimpleNamespace(content="Known aliases:\n- Falcon")),
        )

        async def threads():
            yield SimpleNamespace(name="Voting Booth", flags=SimpleNamespace(pinned=True))
            yield target

        forum.get_threads = threads
        for name in ("<@123>", "PILOT", "Ace"):
            self.assertIs(await find_clip_channel(config, f"{name} clips"), target)
        target.fetch_message.assert_not_awaited()
        self.assertIs(await find_clip_channel(config, "falcon clips"), target)
        target.fetch_message.assert_awaited_once_with(target.id)
        self.assertIsNone(await find_clip_channel(config, "other clips"))
