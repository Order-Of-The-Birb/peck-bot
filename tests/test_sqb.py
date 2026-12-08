import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bot.cogs.sqb import SQBCog
from utils import thunderapi
from utils.models.thunderapi.generic import Replay


def replay_player(tag=None):
	stats = dict.fromkeys(Replay.ResultsModel.UserModel.StatsModel.model_fields, 0)
	stats["teamKills"] = 1
	return {
		"nickname": "Pilot", "autosquad": False, "stats": stats, "clanTag": tag,
		"lineup": {"vehicles": {"tank": {"rank": 1, "battlerating": 1.0}}},
	}


class ThunderAPITests(unittest.IsolatedAsyncioTestCase):
	async def test_replay_contracts(self):
		match = {"version": 1, "map": "map", "mapType": "battle", "mapSettings": "settings",
			"difficulty": "Realistic", "battleType": "squadron"}
		results = {"team1": {"123": replay_player("PECK")}, "team2": {}, "spectators": {}}
		doc = {"status": "OK", "matchId": "42", "match": match, "results": results}
		with patch.object(thunderapi, "_get_json", side_effect=[doc, {**match, "playerCount": 16}, results]) as get:
			replay = await thunderapi.replay.get("2a")
			self.assertEqual(replay.results.team1["123"].nickname, "Pilot")
			self.assertIsNone(replay.match.playerCount)
			self.assertIsNone(replay.results.team1["123"].lineup.maxBr)
			self.assertEqual((await thunderapi.replay.meta("2a")).playerCount, 16)
			await thunderapi.replay.results("2a")
		self.assertEqual([c.args[0] for c in get.await_args_list], [
			"/v1/replay/000000000000002A", "/v1/replay/000000000000002A/match", "/v1/replay/000000000000002A/teams",
		])

	async def test_query_parameters_and_localization(self):
		with patch.object(thunderapi, "_get_json", side_effect=[{}, [], [], [], {"short": "BMP", "long": "BMP-1"}]) as get:
			await thunderapi.user.terse(1, 2)
			await thunderapi.clan.search("A & B", page=2)
			await thunderapi.clan.clanLeaderboard(limit=3, page=4)
			await thunderapi.market.src("A&B")
			self.assertEqual((await thunderapi.units.get_loc("bmp")).short, "BMP")
		self.assertEqual([c.kwargs["params"] for c in get.await_args_list[:4]], [
			[("id", 1), ("id", 2)], {"clanName": "A & B", "clanTag": "A & B", "page": 2},
			{"limit": 3, "page": 4}, {"name": "A&B"},
		])


class SQBTests(unittest.IsolatedAsyncioTestCase):
	def setUp(self):
		self.cog = SQBCog()
		self.recipient = SimpleNamespace(id=456, name="Pilot", send=AsyncMock())
		self.account = SimpleNamespace(username="Pilot", discord_id=456)
		self.config = Mock(squadron=42)
		self.config.get.return_value = None
		self.config.management.get = AsyncMock(return_value=(self.account,))
		self.config.management.query = AsyncMock(return_value=(self.account,))
		self.interaction = SimpleNamespace(
			user=SimpleNamespace(id=1), guild_id=9, guild=Mock(), is_expired=Mock(return_value=False), extras={"config": self.config},
			response=AsyncMock(), edit_original_response=AsyncMock(),
		)
		self.interaction.guild.get_member.return_value = self.recipient
		now = datetime.now(UTC)
		self.bracket = SimpleNamespace(start=now - timedelta(hours=1), end=now + timedelta(minutes=10),
			bracket=SimpleNamespace(br=7.0))

	async def slash(self, username=None, member=None):
		await self.cog.sqbrecruit.callback(self.cog, self.interaction, username, member)

	async def test_recruit_by_name_and_hold_after_decline(self):
		self.config.management.get.return_value = (SimpleNamespace(username="PilotOne"), self.account)
		with patch.object(thunderapi.clan, "current_bracket", return_value=self.bracket), \
				patch("bot.cogs.sqb.Client.genericButtons") as buttons:
			await self.slash(username="Pilot")
			self.recipient.send.assert_awaited_once()
			self.assertGreater(buttons.call_args.kwargs["timeout"], 590)
			await buttons.call_args.kwargs["denyFunc"](AsyncMock())
			await self.slash(member=self.recipient)
			await self.cog.recruit(self.interaction, self.recipient)
			self.assertEqual(self.recipient.send.await_count, 1)
			self.cog.asked_users[9][456] -= timedelta(minutes=31)
			await self.cog.recruit(self.interaction, self.recipient)
			self.assertEqual(self.recipient.send.await_count, 2)
			self.assertGreater(buttons.call_args.kwargs["timeout"], 0)
			self.assertLessEqual(buttons.call_args.kwargs["timeout"], 600)

	async def test_recruit_requires_one_account_for_a_name(self):
		self.config.management.get.return_value = (self.account, SimpleNamespace(username="PilotTwo"))
		await self.slash(username="Pil")
		self.assertIn("Several accounts", self.interaction.edit_original_response.await_args.kwargs["content"])
		self.config.management.get.return_value = ()
		await self.slash(username="Missing")
		self.assertIn("Could not find", self.interaction.edit_original_response.await_args.kwargs["content"])
		self.recipient.send.assert_not_awaited()

	async def test_analyze_recognizes_either_team(self):
		for team in ("team1", "team2"):
			results = {"team1": {"1": replay_player()}, "team2": {"2": replay_player()}}
			player_id, player = next(iter(results[team].items()))
			player["clanTag"] = "PECK" if team == "team1" else "┾PECK┿"
			clan = SimpleNamespace(tag="PECK", members=[SimpleNamespace(uid=int(player_id))])
			with self.subTest(team=team), \
					patch.object(thunderapi.clan, "get", return_value=clan), \
					patch.object(thunderapi.replay, "results", return_value=Replay.ResultsModel.model_validate(results)):
				await self.cog.analyze_replay.callback(self.cog, self.interaction, "2a")
				reply = self.interaction.edit_original_response.await_args.kwargs["content"]
				self.assertIn("Team kills on our team — 1", reply)
				self.assertIn("Distinct vehicles in enemy lineups — 1", reply)
