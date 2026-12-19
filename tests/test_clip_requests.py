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
        channel = SimpleNamespace(name="123", topic="Pilot\nLip\n")
        config = Mock()
        category = Mock(spec=discord.CategoryChannel, text_channels=[channel])
        config.get.side_effect = {Categories.CLIPS: category}.get
        for name in ("123", "pilot", "LIP"):
            self.assertIs(await find_clip_channel(config, f"{name} clips"), channel)
        for name in ("other", "1234", "copilot"):
            self.assertIsNone(await find_clip_channel(config, f"{name} clips"))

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

    async def test_forum_alias_must_match_a_whole_name(self):
        target = SimpleNamespace(
            name="123", flags=SimpleNamespace(pinned=False),
            starter_message=SimpleNamespace(content="- Lip\n- Pilot\n- Red Fox\n- Clips"),
        )
        config = self.forum_config([target], [])
        for request in ("clips for <@&123>", "nobody clips", "copilot clips", "red foxes clips"):
            self.assertIsNone(await find_clip_channel(config, request))
        for request in ("Lip clips", "clips for Pilot!", "Red Fox clips"):
            self.assertIs(await find_clip_channel(config, request), target)

    async def test_explicit_mention_takes_priority_over_another_members_name(self):
        flags = SimpleNamespace(pinned=False)
        first = SimpleNamespace(name="123", flags=flags)
        second = SimpleNamespace(name="456", flags=flags)
        config = self.forum_config([first, second], [])
        config.guild.get_member.return_value = SimpleNamespace(name="Pilot", display_name="Pilot")
        self.assertIs(await find_clip_channel(config, "Pilot, show <@!456> clips"), second)
        self.assertIsNone(await find_clip_channel(config, "<@123> <@456> clips"))

    async def test_archive_failure_keeps_active_aliases_available(self):
        target = SimpleNamespace(
            name="123", flags=SimpleNamespace(pinned=False), starter_message=SimpleNamespace(content="- Falcon"),
        )
        config = self.forum_config([target], [])
        forum = config.get(Channels.CLIPS)
        forum.id = 456
        response = SimpleNamespace(status=403, reason="Forbidden")
        forum.archived_threads = Mock(side_effect=discord.Forbidden(response, "Cannot list archives"))
        with self.assertLogs("utils.helper", "WARNING") as logs:
            self.assertIs(await find_clip_channel(config, "falcon clips"), target)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("456", logs.output[0])
        self.assertIn("403", logs.output[0])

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
