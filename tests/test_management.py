import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import ClientConnectionError, ClientResponseError

from bot import config
from bot.cogs.listeners import Listeners
from bot.cogs.normal import NormalCog
from bot.cogs.normal.modals import ReportModal
from bot.cogs.roles import RolesCog


class ManagementTests(unittest.IsolatedAsyncioTestCase):
	def setUp(self):
		self.management = SimpleNamespace(get=AsyncMock(), query=AsyncMock())
		self.guild = Mock(management=self.management)
		self.enterContext(patch.object(config.GuildConfig, "from_id", return_value=self.guild))
		self.member = SimpleNamespace(id=7, guild=SimpleNamespace(id=9), add_roles=AsyncMock())
		self.normal = NormalCog()

	def interaction(self):
		return SimpleNamespace(
			user=self.member, guild_id=9, extras={"config": self.guild},
			response=AsyncMock(), edit_original_response=AsyncMock(), followup=AsyncMock(),
		)

	async def test_request_distinguishes_outage_from_empty_search(self):
		error = ClientResponseError(SimpleNamespace(real_url="https://example.invalid"), (), status=503)
		self.management.get.side_effect = [error, ()]
		failed, empty = self.interaction(), self.interaction()
		with self.assertLogs(self.normal.logger, "ERROR") as records:
			await self.normal.request_wt.callback(self.normal, failed, self.member)
		self.assertEqual(len(records.records), 1)
		failed.response.defer.assert_awaited_once()
		failed.edit_original_response.assert_awaited_once_with(content=config.MANAGEMENT_UNAVAILABLE)
		await self.normal.request_wt.callback(self.normal, empty, self.member)
		empty.edit_original_response.assert_awaited_once_with(content="User not found")

	async def test_role_outage_cannot_assign_role(self):
		roles, interaction = RolesCog(), self.interaction()
		self.management.get.side_effect = ClientConnectionError()
		with self.assertLogs(roles.logger, "ERROR"):
			await roles.get_role.callback(roles, interaction, 2)
		interaction.edit_original_response.assert_awaited_once_with(content=config.MANAGEMENT_UNAVAILABLE)
		self.member.add_roles.assert_not_awaited()

	async def test_role_lookup_compares_a_known_join_timestamp_to_the_eligibility_date(self):
		roles, interaction = RolesCog(), self.interaction()
		self.member.get_role = Mock(return_value=None)
		self.management.get.return_value = (SimpleNamespace(joined_at=datetime.now(UTC)),)
		await roles.get_role.callback(roles, interaction, 2)
		self.assertIn("for a year yet", interaction.edit_original_response.await_args.kwargs["content"])
		self.member.add_roles.assert_not_awaited()

	async def test_member_departure_skips_missing_config_and_logs_outage(self):
		listeners = Listeners()
		channel = Mock(send=AsyncMock())
		self.guild.get.return_value = channel
		self.guild.management = None
		await listeners.on_member_remove(self.member)
		self.guild.management = self.management
		self.management.get.side_effect = TimeoutError()
		with self.assertLogs(listeners.logger, "ERROR"):
			await listeners.on_member_remove(self.member)
		self.management.get.assert_awaited_once_with(discord_id=self.member.id)
		channel.send.assert_not_awaited()

	async def test_report_requires_management_and_handles_empty_or_failed_first_page(self):
		missing, failed, empty = self.interaction(), self.interaction(), self.interaction()
		self.guild.management = None
		await self.normal.report.callback(self.normal, missing)
		self.assertIn("Configure squadron management", missing.edit_original_response.await_args.kwargs["content"])
		self.guild.management = self.management
		self.management.query.side_effect = [TimeoutError(), ()]
		with self.assertLogs(self.normal.logger, "ERROR"):
			await self.normal.report.callback(self.normal, failed)
		failed.edit_original_response.assert_awaited_once_with(content=config.MANAGEMENT_UNAVAILABLE)
		await self.normal.report.callback(self.normal, empty)
		empty.edit_original_response.assert_awaited_once_with(content="No squadron members found.")

	async def test_report_page_failure_leaves_controls_and_page_ready_for_retry(self):
		members = [SimpleNamespace(username=f"Pilot{i}", gaijin_id=i) for i in range(26)]
		self.management.query.side_effect = [members[:25], ClientConnectionError(), members[25:]]
		initial, failed, retry = self.interaction(), self.interaction(), self.interaction()
		await self.normal.report.callback(self.normal, initial)
		view = initial.edit_original_response.await_args.kwargs["view"]
		with self.assertLogs("bot.cogs.normal.modals", "ERROR"):
			await view.pgup(failed)
		failed.response.defer.assert_awaited_once()
		failed.followup.send.assert_awaited_once_with(config.MANAGEMENT_UNAVAILABLE, ephemeral=True)
		failed.edit_original_response.assert_not_awaited()
		self.assertTrue(view.find_item(2).disabled)
		self.assertFalse(view.find_item(3).disabled)
		await view.pgup(retry)
		self.assertEqual([call.args[0] for call in self.management.query.await_args_list], [1, 2, 2])
		retry.edit_original_response.assert_awaited_once_with(view=view)
		self.assertEqual(view.find_item(1).options[0].value, "25")

	async def test_report_modal_handles_replay_outage(self):
		modal, interaction = ReportModal(), self.interaction()
		modal.user = Mock(component=SimpleNamespace(value="Pilot"))
		modal.replayURL = Mock(component=SimpleNamespace(value="https://warthunder.com/en/tournament/replay/abc123"))
		self.management.get.return_value = (Mock(username="Pilot", status="active"),)
		with (
			patch("utils.thunderapi.replay.results", side_effect=ClientConnectionError()) as replay,
			self.assertLogs("bot.cogs.normal.modals", "ERROR"),
		):
			await modal.on_submit(interaction)
		replay.assert_awaited_once_with("abc123")
		interaction.edit_original_response.assert_awaited_once_with(
			content="Could not get the replay data. Please try again later."
		)
		self.guild.get.assert_not_called()

	async def test_report_modal_stops_before_checking_replay_on_outage(self):
		modal, interaction = ReportModal(), self.interaction()
		modal.user = Mock(component=SimpleNamespace(value="Pilot"))
		self.management.get.side_effect = ValueError("invalid account data")
		with self.assertLogs("bot.cogs.normal.modals", "ERROR"):
			await modal.on_submit(interaction)
		self.management.get.assert_awaited_once_with(username="Pilot")
		interaction.edit_original_response.assert_awaited_once_with(content=config.MANAGEMENT_UNAVAILABLE)
		self.guild.get.assert_not_called()
