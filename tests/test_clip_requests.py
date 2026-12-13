import unittest
from functools import partial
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

    def forum_config(self, active, archived):
        async def archived_threads(*, limit):
            self.assertIsNone(limit)
            for thread in archived:
                yield thread

        forum = Mock(spec=ForumChannel, threads=active, archived_threads=archived_threads)
        forum.get_threads = partial(ForumChannel.get_threads, forum)
        config = Mock()
        config.get.side_effect = {Channels.CLIPS: forum}.get
        config.guild.get_member.return_value = None
        return config

    async def test_forum_uses_member_thread_and_saved_alias(self):
        pinned = SimpleNamespace(name="456", flags=SimpleNamespace(pinned=True))
        target = SimpleNamespace(
            id=22, name="123", flags=SimpleNamespace(pinned=False), starter_message=None,
            fetch_message=AsyncMock(return_value=SimpleNamespace(content="Known aliases:\n- Falcon")),
        )
        config = self.forum_config([pinned], [target])
        config.guild.get_member.return_value = SimpleNamespace(name="Pilot", display_name="Ace")
        for name in ("<@123>", "PILOT", "Ace"):
            self.assertIs(await find_clip_channel(config, f"{name} clips"), target)
        target.fetch_message.assert_not_awaited()
        self.assertIs(await find_clip_channel(config, "falcon clips"), target)
        target.fetch_message.assert_awaited_once_with(target.id)
        self.assertIsNone(await find_clip_channel(config, "other clips"))

    async def test_unreadable_starter_is_logged_and_alias_search_continues(self):
        target = SimpleNamespace(
            name="123", starter_message=SimpleNamespace(content="- Falcon"), fetch_message=AsyncMock(),
        )
        for status, error in ((403, discord.Forbidden), (404, discord.NotFound)):
            with self.subTest(status=status):
                response = SimpleNamespace(status=status, reason="Unavailable")
                unreadable = SimpleNamespace(
                    id=42, name="456", flags=SimpleNamespace(pinned=False), starter_message=None,
                    fetch_message=AsyncMock(side_effect=error(response, "Unavailable")),
                )
                config = self.forum_config([unreadable], [target])
                with self.assertLogs("utils.helper", "WARNING") as logs:
                    self.assertIs(await find_clip_channel(config, "falcon clips"), target)
                self.assertIn("42", logs.output[0])
                self.assertIn(str(status), logs.output[0])
                target.fetch_message.assert_not_awaited()
