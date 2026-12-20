import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from bot import config


class GuildConfigTests(unittest.IsolatedAsyncioTestCase):
	def setUp(self):
		directory = self.enterContext(tempfile.TemporaryDirectory())
		self.path = Path(directory) / "1.json"
		self.enterContext(patch.object(config, "GUILDS", self.path.parent))
		self.enterContext(patch.object(config, "_CACHE", {}))
		self.guild = Mock()
		self.guild.get_channel.side_effect = lambda id: f"channel-{id}"
		self.guild.get_role.side_effect = lambda id: f"role-{id}"
		bot = Mock()
		bot.get_guild.side_effect = lambda id: self.guild if id == 1 else None
		self.enterContext(patch.object(config.Client, "BOT", bot))

	async def test_load_existing_config_from_interaction(self):
		self.path.write_text(json.dumps({
			"channels": {"SCORE": 42}, "roles": {"COMMON": [11, 12], "MEMBER": 13},
			"categories": {"CLIPS": 24}, "squadron": 71,
		}))
		interaction = Mock(spec=discord.Interaction)
		interaction.guild_id = 1
		guild = await config.GuildConfig.from_id(interaction)
		self.assertIs(guild, await config.GuildConfig.from_id(1))
		self.assertEqual(guild.get(config.Channels.SCORE), "channel-42")
		self.assertEqual(guild.get(config.Categories.CLIPS), "channel-24")
		self.assertEqual(guild.get(config.Roles.MEMBER), "role-13")
		self.assertEqual(guild.get(config.Roles.COMMON), ("role-11", "role-12"))
		self.assertEqual(guild.management.squadron_id, 71)
		interaction.guild_id = None
		self.assertIsNone(await config.GuildConfig.from_id(interaction, create=True))

	async def test_concurrent_create_and_update(self):
		configs = await asyncio.gather(*(config.GuildConfig.from_id(1, create=True) for _ in range(3)))
		guild = configs[0]
		self.assertTrue(all(entry is guild for entry in configs))
		await asyncio.gather(
			guild.set(config.Roles.COMMON, [SimpleNamespace(id=11), 12]),
			guild.set(config.Channels.SCORE, 42),
			guild.set(config.Categories.CLIPS, 17),
			guild.set(config.Channels.CLIPS, 18),
		)
		self.assertEqual(json.loads(self.path.read_text()), {
			"channels": {"SCORE": 42, "CLIPS": 18}, "roles": {"COMMON": [11, 12]}, "categories": {"CLIPS": 17},
		})
		self.assertEqual(guild.get(config.Channels.SCORE), "channel-42")
		self.assertEqual(guild.get(config.Roles.COMMON), ("role-11", "role-12"))
		config._CACHE.clear()
		reloaded = await config.GuildConfig.from_id(1)
		self.assertEqual(reloaded.get(config.Categories.CLIPS), "channel-17")
		self.assertEqual(reloaded.get(config.Channels.CLIPS), "channel-18")

	async def test_empty_file_is_repaired_and_invalid_json_is_preserved(self):
		self.path.touch()
		guild = await config.GuildConfig.from_id(1)
		self.assertEqual(json.loads(self.path.read_text()), {})
		await guild.set(config.Channels.SCORE, 42)
		self.assertEqual(json.loads(self.path.read_text()), {"channels": {"SCORE": 42}})

		config._CACHE.clear()
		self.path.write_text("{")
		with self.assertRaises(json.JSONDecodeError):
			await config.GuildConfig.from_id(1, create=True)
		with self.assertLogs(config._logger, "ERROR"):
			self.assertEqual([entry async for entry in config.GuildConfig.guilds()], [])
		self.assertEqual(self.path.read_text(), "{")

	async def test_failed_replace_keeps_disk_and_cache(self):
		self.path.write_text('{"custom": 9, "channels": {"SCORE": 41}}')
		guild = await config.GuildConfig.from_id(1)
		with patch.object(Path, "replace", side_effect=OSError("write failed")):
			with self.assertRaises(OSError):
				await guild.set(config.Channels.SCORE, 42)
		self.assertEqual(json.loads(self.path.read_text()), {"custom": 9, "channels": {"SCORE": 41}})
		self.assertEqual(guild.get(config.Channels.SCORE), "channel-41")
		self.assertEqual(list(self.path.parent.iterdir()), [self.path])

	async def test_guild_list_skips_non_guild_files_and_unavailable_guild(self):
		self.assertIsNone(await config.GuildConfig.from_id(1))
		guild = await config.GuildConfig.from_id(1, create=True)
		for name in ("example.json", ".gitignore", "2.json"):
			self.path.with_name(name).write_text("{}")
		self.assertEqual([item async for item in config.GuildConfig.guilds()], [guild])
		self.assertTrue(self.path.with_name("2.json").exists())

	async def test_get_and_query_pass_filters_to_http_client(self):
		requests = []

		@asynccontextmanager
		async def get(url, *, params):
			requests.append((url, params))
			response = Mock()
			response.json = AsyncMock(return_value={"data": []})
			yield response

		management = config.GuildConfig._Management(71)
		with patch.object(config.Network, "get", get):
			await management.get(username="A & B")
			await management.query(2, search="A & B", tz=0)
		url = config._MANAGEMENT_URL + "/api/v1/users"
		self.assertEqual(requests, [
			(url, {"search": "A & B", "page": 1}),
			(url, {"page": 2, "per_page": 50, "search": "A & B", "tz": 0}),
		])

	async def test_news_tag_update_keeps_existing_ids(self):
		guild = await config.GuildConfig.from_id(1, create=True)
		original = [discord.ForumTag(name="Event"), discord.ForumTag(name="Local")]
		channel = Mock(available_tags=original)
		updated = Mock()
		async def edit(*, available_tags, reason):
			updated.available_tags = available_tags
			return updated
		channel.edit = AsyncMock(side_effect=edit)
		with patch.object(guild, "get", return_value=channel):
			tags = await guild.create_missing_tags_wtnews()
		channel.edit.assert_awaited_once()
		self.assertIs(tags[0], original[0])
		self.assertIs(tags[1], original[1])
		self.assertEqual(sum(tag.name == "Event" for tag in tags), 1)
		self.assertIn("Update", [tag.name for tag in tags])

	async def test_sqb_skips_guilds_without_rank_or_score_channel(self):
		from bot.cogs.sqb import SQBCog
		from utils import thunderapi

		score = Mock(send=AsyncMock())
		stats = SimpleNamespace(rating=501, battles=4, ground_kills=3, air_kills=2, deaths=1)
		result = SimpleNamespace(tag="TAG", name="Squad", pos=10, stats=stats)
		async def guilds():
			for squadron, channel in [(1, None), (None, score), (2, score), (3, score), (4, score)]:
				yield SimpleNamespace(squadron=squadron, get=lambda _, ch=channel: ch)
		bot = Mock(wait_until_ready=AsyncMock())
		with (
			patch.object(config.GuildConfig, "guilds", guilds),
			patch.object(config.Client, "BOT", bot),
			patch.object(thunderapi.clan, "leaderboardPos", AsyncMock(side_effect=(TimeoutError(), None, result))) as rank,
		):
			await SQBCog.sqb_post.coro(Mock())
		self.assertEqual([args.args[0] for args in rank.await_args_list], [2, 3, 4])
		score.send.assert_awaited_once()

	async def test_news_skips_unconfigured_forum_and_uses_optional_ping(self):
		from bot.cogs.listeners import Listeners
		from utils import newsAPI

		forum = Mock(spec=discord.ForumChannel)
		forum.create_thread = AsyncMock()
		tag = discord.ForumTag(name="Event")
		news = newsAPI.News(SimpleNamespace(
			id=1, title="Event news", importance=newsAPI.NewsModel.ImportanceLevel.EVENT,
			tags={"Event"}, images=[], platforms=[], project="War Thunder", type="news",
			created=datetime.now(UTC), anons="News", link="https://warthunder.com", pinned=False,
		))
		async def guilds():
			yield SimpleNamespace(get=lambda _: None)
			yield SimpleNamespace(
				get=lambda key: forum if key == config.Channels.WTNEWS else None,
				create_missing_tags_wtnews=AsyncMock(return_value=[tag]),
			)
		with patch.object(config.GuildConfig, "guilds", guilds):
			await Listeners.on_newsapi_post(Mock(), news)
		self.assertEqual(forum.create_thread.await_args.kwargs["content"], "")
		self.assertEqual(forum.create_thread.await_args.kwargs["applied_tags"], [tag])

	async def test_listener_reads_news_after_ready_and_closes_socket_on_unload(self):
		from bot.cogs.listeners import Listeners
		from utils import thunderapi
		from utils import time as time_util

		ready = asyncio.Event()
		dispatched = asyncio.Event()
		waiting_for_article = asyncio.Event()
		payload = {
			"id": 42, "title": "BR changes", "anons": "New BRs", "link": "https://warthunder.com",
			"pinned": False, "images": [], "tags": ["Development"], "platforms": [],
			"project": "warthunder", "type": "forum", "created": "2026-12-08T10:00:00Z", "importance": 0,
		}
		async def receive():
			if not dispatched.is_set():
				return payload
			waiting_for_article.set()
			await asyncio.Future()
		bot = Mock(wait_until_ready=AsyncMock(side_effect=ready.wait))
		bot.dispatch.side_effect = lambda *_: dispatched.set()
		socket = Mock(receive_json=AsyncMock(side_effect=receive))
		@asynccontextmanager
		async def connect(path):
			self.assertEqual(path, "/v1/news_ws")
			yield socket
		session = Mock(ws_connect=Mock(side_effect=connect))
		closed = asyncio.Event()
		@asynccontextmanager
		async def client_session(url):
			try:
				yield session
			finally:
				closed.set()
		with (
			patch.object(config.Client, "BOT", bot),
			patch.object(thunderapi, "ClientSession", client_session),
			patch.object(time_util, "GenericTimeout"),
		):
			cog = Listeners()
			await cog.cog_load()
			try:
				await asyncio.sleep(0)
				session.ws_connect.assert_not_called()
				ready.set()
				await asyncio.wait_for(waiting_for_article.wait(), 1)
				event, article = bot.dispatch.call_args.args
				self.assertEqual((event, article.id, article.type), ("newsapi_post", 42, "forum"))
			finally:
				await cog.cog_unload()
		self.assertTrue(closed.is_set())
		self.assertIsNone(cog.news_task)
