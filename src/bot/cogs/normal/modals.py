import logging
import re

import discord
from aiohttp import ClientError

import bot.config as Config
import bot.extensions as ext
import utils.thunderapi as ThunderAPI

_logger = logging.getLogger(__name__)

class ReportModal(discord.ui.Modal, title = "Report user"):
	user = discord.ui.Label(
		text = "War Thunder Username",
		component = discord.ui.TextInput(
			min_length = 2,
			max_length = 16,
			required = True,
			style = discord.TextStyle.short,
			custom_id = "report_username",
			placeholder = "username"
		),
		description = "The War Thunder username of the player. If they are on console adding the @psn or @live tags is optional"
	)
	type = discord.ui.Label(
		text = "Category",
		component = discord.ui.Select(
			min_values = 1,
			max_values = 1,
			options = [
				discord.SelectOption(label = "Cheating", value = "cheating", description = "Aimbot, ESP/Wallhacks, Botted gameplay, etc."),
				discord.SelectOption(label = "Toxicity", value = "chat"),
				discord.SelectOption(label = "Annoying", value = "annoying", description = "If your only problem is this user being annoying"),
				discord.SelectOption(label = "Sabotage", value = "sabotage", description = "Teamkilling, stealing air slots, etc.")
			],
			required = True,
			custom_id = "report_category",
			id = 69
		),
		description = "The category the user's infraction would fall under"
	)
	message = discord.ui.Label(
		text = "Message",
		component = discord.ui.TextInput(
			max_length = 2048,
			custom_id = "report_msg",
			style = discord.TextStyle.paragraph,
			placeholder = "I would like to report...",
			required = False
		),
		description = "The message you wish for us to see"
	)
	replayURL = discord.ui.Label(
		text = "Evidence replay URL",
		component = discord.ui.TextInput(
			min_length = 44,
			max_length = 70,
			placeholder = "https://warthunder.com/en/tournament/replay/...",
			required = True,
			custom_id = "evidence",
			style = discord.TextStyle.short
		)
	)
	def __init__(self):
		super().__init__(timeout = 15 * 60)
	async def on_submit(self, interaction: ext.Interaction):
		#raise NotImplementedError("Currently rebuilding this code")
		await interaction.response.defer(thinking = True, ephemeral = True)

		config = await Config.GuildConfig.from_id(interaction.guild_id)
		if not config:
			await interaction.edit_original_response(content = "Could not get guild configs. No changes were made.")
			return
		management = config.management
		if management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return

		url:str = self.replayURL.component.value.strip().rstrip("/")
		report_category:discord.ui.Select = self.find_item(69)

		username:str = self.user.component.value.strip()
		try:
			members = await management.get(username = username)
		except Config.MANAGEMENT_ERRORS:
			_logger.exception("Could not look up the reported squadron member")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		for member in members:
			if member.username != username:
				continue
			if member.status == member.Status.EX_MEMBER:
				await interaction.edit_original_response(content = "This user is no longer a part of our squadron")
				return
			break
		else:
			await interaction.edit_original_response(content = "No such user exists in our database")
			return


		REPLAY_URL_REGEX = re.match(r"^https://warthunder\.com/[a-z]{2}/tournament/replay/([A-Fa-f0-9]{1,16})$", url)
		if not REPLAY_URL_REGEX:
			await interaction.edit_original_response(content = "**Invalid replay URL format.** Please use a valid War Thunder replay link: `https://warthunder.com/en/tournament/replay/<id>`")
			return
		try:
			replay = await ThunderAPI.replay.results(REPLAY_URL_REGEX.group(1))
		except (ClientError, TimeoutError, ValueError):
			_logger.exception("Could not retrieve the replay for a member report")
			await interaction.edit_original_response(content = "Could not get the replay data. Please try again later.")
			return
		for player in {**replay.team1, **replay.team2}:
			if int(player) == member.gaijin_id:
				break
		else:
			await interaction.edit_original_response(content = f"The match you provided a link to does not have the user '{username}' in it.")
			return

		report_msg:str = self.message.component.value.strip()
		embed = discord.Embed(title = "Report")
		embed.set_author(name = f"{interaction.user.name} (ID: {interaction.user.id})", icon_url = interaction.user.display_avatar.url)
		embed.add_field(name = "WT username", value = username, inline = False)
		if report_msg:
			embed.add_field(name = "Report message", value = report_msg, inline = False)
		embed.add_field(name = "Category", value = report_category.values[0])
		embed.add_field(name = "Evidence URL", value = url, inline = False)
		_logger.debug(f"Report from {interaction.user.name} ({interaction.user.id})\nWT username: {username}\nReport message: {report_msg}")
		await config.get(Config.Channels.LOGS).send(embed = embed)
		await interaction.edit_original_response(content = "Report submitted!")
	async def on_error(self, interaction: ext.Interaction, error: Exception) -> None:
		await interaction.edit_original_response(content = 'Oops! Something went wrong.')
		_logger.exception("An error occured while reporting", exc_info = error)

class ReportView(discord.ui.LayoutView):
	content = discord.ui.Container(
		discord.ui.ActionRow(
			discord.ui.Select(
				id = 1,
				placeholder = "Select the offending user"
			)
		),
		discord.ui.ActionRow(
			discord.ui.Button(
				label = "<",
				style = discord.ButtonStyle.primary,
				disabled = True,
				id = 2
			),
			discord.ui.Button(
				label = ">",
				style = discord.ButtonStyle.primary,
				disabled = False,
				id = 3
			)
		)
	)
	current_page: int = 1
	def __init__(self, management: Config.GuildConfig._Management):
		super().__init__(timeout = 600)
		self.management = management
		self.find_item(1).callback = self.submit
		self.find_item(2).callback = self.pgdown
		self.find_item(3).callback = self.pgup
	async def submit(self, interaction: discord.Interaction):
		pass # TODO: Implement
	async def pgup(self, interaction: discord.Interaction):
		await self._navigate(interaction, self.current_page + 1)
	async def pgdown(self, interaction: discord.Interaction):
		await self._navigate(interaction, self.current_page - 1)
	async def _navigate(self, interaction: discord.Interaction, page: int):
		await interaction.response.defer()
		try:
			has_members = await self.change_page(page)
		except Config.MANAGEMENT_ERRORS:
			_logger.exception("Could not load squadron members for report page %s", page)
			await interaction.followup.send(Config.MANAGEMENT_UNAVAILABLE, ephemeral = True)
			return
		if not has_members:
			self.find_item(3).disabled = True
		await interaction.edit_original_response(view = self)
	async def change_page(self, page: int) -> bool:
		# Leave the visible page and its controls intact if the lookup fails.
		users = await self.management.query(page, status = Config.GuildConfig._Management.Entry.Status.MEMBER,
			per_page = 25, sort_by = Config.GuildConfig._Management.SortFields.NAME)
		if not users:
			return False
		self.current_page = page
		self.find_item(2).disabled = page == 1
		self.find_item(3).disabled = len(users) < 25
		select: discord.ui.Select = self.find_item(1)
		select.options = [discord.SelectOption(label = f"{u.username} ({u.gaijin_id})", value = str(u.gaijin_id)) for u in users]
		return True
