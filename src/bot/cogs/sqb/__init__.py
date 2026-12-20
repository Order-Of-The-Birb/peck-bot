import logging
import re
from datetime import UTC, datetime, time, timedelta

import discord
from aiohttp import ClientError
from discord.ext import commands, tasks

import bot.client as Client
import bot.config as Config
import bot.extensions as ext
import utils.thunderapi as ThunderAPI
import utils.time as timeUtil

_NO_SESSION = "No SQB session is active. Try again during a session."
_REFUSAL_WINDOW = timedelta(minutes = 30)
_DECLINED = "This member declined an invitation in the last 30 minutes."


class SQBCog(commands.GroupCog, group_name = "sqb"):
	def __init__(self):
		self.asked_users = {}
		self.context_items = (
			discord.app_commands.ContextMenu(
				name = "Get War Thunder username",
				callback = self.get_wt_name
			),
			discord.app_commands.ContextMenu(
				name = "Recruit for SQB",
				callback = self.recruit
			)
		)
		self.tasks = (
			self.sqb_post,
		)
		self.logger = logging.getLogger(__name__)
		self.logger.debug(f"{self.__class__.__name__} initialized")

	async def interaction_check(self, interaction: ext.Interaction):
		if isinstance(interaction.channel, discord.DMChannel):
			await interaction.response.send_message("This command can only be run in servers.")
			return False

		config = await Config.GuildConfig.from_id(interaction.guild_id)
		if config is None:
			await interaction.response.send_message(content = "This server is not yet configured.")
			return False

		member_role = config.get(Config.Roles.MEMBER)
		return member_role in interaction.user.roles

	#region Commands
	asked_users: dict[int, dict[int, datetime]] # guild: {userid: asked_at}
	@discord.app_commands.command(name = "recruit")
	@Client.admin_only()
	@Client.guild_only()
	@discord.app_commands.default_permissions(manage_channels = True)
	@discord.app_commands.describe(username = "Enter War Thunder username, who the message gets sent to",dc_user = "Ping a user to send a message to")
	async def sqbrecruit(self, interaction: ext.Interaction, username:str|None = None, dc_user:discord.Member|None = None):
		"""Recruits a given person for SQB"""
		await interaction.response.defer(thinking = True)
		config = interaction.extras["config"]
		if config.management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return
		if username is not None:
			username = username.strip()
		if (username is None) == (dc_user is None) or username == "":
			await interaction.edit_original_response(content = "Enter one War Thunder username or select one Discord member.")
			return

		try:
			if username is not None:
				accounts = await config.management.get(username = username)
			else:
				accounts = await config.management.get(discord_id = dc_user.id)
		except Config.MANAGEMENT_ERRORS:
			self.logger.exception("Could not look up SQB recruitment accounts")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		if username is not None:
			exact = [account for account in accounts if account.username.casefold() == username.casefold()]
			accounts = exact or accounts
			if len(accounts) > 1:
				await interaction.edit_original_response(content = "Several accounts match. Enter the full username or select a Discord member.")
				return
		if not accounts:
			await interaction.edit_original_response(content = "Could not find a matching War Thunder account.")
			return

		account = accounts[0]
		if dc_user is None:
			if account.discord_id is None:
				await interaction.edit_original_response(content = "This account has no linked Discord member.")
				return
			dc_user = interaction.guild.get_member(account.discord_id)
			if dc_user is None:
				try:
					dc_user = await interaction.guild.fetch_member(account.discord_id)
				except discord.HTTPException:
					await interaction.edit_original_response(content = "Could not find the linked Discord member in this server.")
					return
		await self._send_invitation(interaction, config, account.username, dc_user, active_only = False)

	async def _current_bracket(self, interaction: ext.Interaction) -> ThunderAPI.CurrentSQBBracket | None:
		try:
			bracket = await ThunderAPI.clan.current_bracket()
		except (ClientError, TimeoutError, ValueError):
			self.logger.exception("Could not retrieve the current SQB bracket")
			await interaction.edit_original_response(content = "Could not get current BR data. Please try again later.")
			return None
		if bracket is None:
			await interaction.edit_original_response(content = _NO_SESSION)
		return bracket

	async def _send_invitation(
		self, interaction: ext.Interaction, config: Config.GuildConfig, username: str,
		recipient: discord.Member, *, active_only: bool,
	) -> None:
		cutoff = datetime.now(UTC) - _REFUSAL_WINDOW
		denials = self.asked_users.setdefault(interaction.guild_id, {})
		for user_id, denied_at in list(denials.items()):
			if denied_at <= cutoff:
				del denials[user_id]
		if recipient.id in denials:
			await interaction.edit_original_response(content = _DECLINED)
			return

		current_br = await self._current_bracket(interaction)
		if current_br is None:
			return
		start, end = current_br.start, current_br.end
		if start is None or end is None or not start <= datetime.now(UTC) < end:
			if active_only:
				await interaction.edit_original_response(content = _NO_SESSION)
				return
			end = None

		message = f"Hello {username}! You have an invitation to SQB. The current BR is {current_br.bracket.br}."
		if config.get(Config.Channels.PROPAGANDA) and (attachment := await config.random_propaganda()):
			message += f"\n{attachment}"

		async def accept(response: ext.Interaction) -> bool:
			channel = config.get(Config.Channels.SQB)
			await response.followup.send(f"Join {channel.mention} to play." if channel else "Invitation accepted.")
			if not interaction.is_expired():
				await interaction.edit_original_response(content = f"{recipient.name} accepted the invitation.")
			return True

		async def deny(response: ext.Interaction) -> bool:
			denials[recipient.id] = datetime.now(UTC)
			await response.followup.send("Invitation declined.")
			if not interaction.is_expired():
				await interaction.edit_original_response(content = f"{recipient.name} declined the invitation.")
			return True

		# The recipient can decline an earlier invitation while we load the bracket or attachment.
		now = datetime.now(UTC)
		if recipient.id in denials and denials[recipient.id] > now - _REFUSAL_WINDOW:
			await interaction.edit_original_response(content = _DECLINED)
			return
		timeout = (end - now).total_seconds() if end is not None else 180
		if timeout <= 0:
			await interaction.edit_original_response(content = _NO_SESSION)
			return
		view = Client.genericButtons(timeout = timeout, acceptFunc = accept, denyFunc = deny,
			acceptLabel = "Accept invitation", denyLabel = "Decline invitation", removeButtonsAfter = True)
		try:
			await recipient.send(message, view = view)
		except discord.Forbidden:
			await interaction.edit_original_response(content = f"Could not send a direct message to {recipient.name}.")
			return
		await interaction.edit_original_response(content = f"Sent an invitation to {recipient.name} ({username}).")

	@discord.app_commands.command(name = "brackets")
	@Client.guild_only()
	async def sqb_brackets(self, interaction:ext.Interaction, pin:bool = False):
		"""Posts the seasonal schedule for SQB"""
		await interaction.response.defer(thinking = True)
		if pin and not interaction.user.guild_permissions.pin_messages:
			await interaction.edit_original_response(content = "You do not have the permission to pin messages")
			return
		try:
			sqbSeason = await ThunderAPI.clan.sqb_brackets()
		except (ClientError, TimeoutError, ValueError):
			self.logger.exception("Could not retrieve the SQB schedule")
			await interaction.edit_original_response(content = "Could not get the SQB schedule. Please try again later.")
			return
		if not sqbSeason:
			await interaction.edit_original_response(content = "No SQB schedule is available yet.")
			return
		messageContent = f"# Seasonal schedule for SQB:\nSchedule from {sqbSeason[0].start.strftime('%Y-%m-%d')} to {sqbSeason[-1].end.strftime('%Y-%m-%d')}\n\n"
		i = 1
		for bracket in sqbSeason:
			messageContent += f"## Bracket {i}\n- BR: **{bracket.br:.1f}**\n- Start: {timeUtil.discord_timestamp(bracket.start, timeUtil.timestampTypes.SHORT_DATE)} ({timeUtil.discord_timestamp(bracket.start, timeUtil.timestampTypes.RELATIVE)})\n- End: {timeUtil.discord_timestamp(bracket.end, timeUtil.timestampTypes.SHORT_DATE)} ({timeUtil.discord_timestamp(bracket.end, timeUtil.timestampTypes.RELATIVE)})\n\n"
			i += 1
		await interaction.edit_original_response(content = messageContent)
		if pin:
			for i in (await interaction.channel.pins(limit = None)):
				if i.content.startswith("Seasonal schedule for SQB:") and i.author.id == Client.BOT.user.id:
					await i.delete()
					self.logger.debug("Pinned message found and deleted")
					break
			await (await interaction.original_response()).pin(reason = "Pinning SQB BR message")
			await interaction.channel.purge(limit = 1, reason = "Removing pin message", check = lambda m: m.author == interaction.client.user)

	@discord.app_commands.command(name = "current_br")
	async def current_br(self, interaction:ext.Interaction):
		"""Posts the current active BR"""
		await interaction.response.defer(thinking = True, ephemeral = True)
		bracket = await self._current_bracket(interaction)
		if bracket is None:
			return
		if bracket.bracket.start <= datetime.now(UTC):
			await interaction.edit_original_response(content = f"Current BR:\n# {bracket.bracket.br:.1f}\nCurrent bracket started {timeUtil.discord_timestamp(bracket.bracket.start, timeUtil.timestampTypes.RELATIVE)} and ends {timeUtil.discord_timestamp(bracket.bracket.end, timeUtil.timestampTypes.RELATIVE)}")
		else:
			await interaction.edit_original_response(content = f"Next BR:\n# {bracket.bracket.br:.1f}\nBracket starts {timeUtil.discord_timestamp(bracket.bracket.start, timeUtil.timestampTypes.RELATIVE)} and ends {timeUtil.discord_timestamp(bracket.bracket.end, timeUtil.timestampTypes.RELATIVE)}")

	@discord.app_commands.command(name = "analyze")
	@Client.guild_only()
	async def analyze_replay(self, interaction: ext.Interaction, session_id: str):
		await interaction.response.defer(thinking = True)

		if not re.fullmatch(r"[0-9a-fA-F]{1,16}", session_id):
			await interaction.edit_original_response(content = "Enter the hexadecimal session ID from the replay link.")
			return
		squadron = interaction.extras["config"].squadron
		if squadron is None:
			await interaction.edit_original_response(content = "Configure a squadron for this server first.")
			return
		try:
			squadron_data = await ThunderAPI.clan.get(squadron)
			results = await ThunderAPI.replay.results(session_id)
		except (ClientError, TimeoutError, ValueError):
			self.logger.exception("Could not retrieve the squadron or replay for SQB analysis")
			await interaction.edit_original_response(content = "Could not get the replay data. Please try again later.")
			return
		team1, team2 = results.team1, results.team2
		tag = squadron_data.tag
		matches = [team for team in (team1, team2) if tag and any(player.clanTag == tag for player in team.values())]
		if not matches:
			# Replay tags can include a border. Match member IDs when the tags differ.
			member_ids = {str(member.uid) for member in squadron_data.members or ()}
			matches = [team for team in (team1, team2) if member_ids.intersection(team)]
		if len(matches) != 1:
			await interaction.edit_original_response(content = "Could not identify a single team for this squadron.")
			return
		friendly = matches[0]
		enemy = team2 if friendly is team1 else team1
		vehicles = {vehicle for player in enemy.values() for vehicle in player.lineup.vehicles}
		team_kills = sum(player.stats.teamKills for player in friendly.values())
		await interaction.edit_original_response(content = (
			f"SQB replay {session_id}\n"
			f"Players on our team — {len(friendly)}\nTeam kills on our team — {team_kills}\n"
			f"Players on the enemy team — {len(enemy)}\nDistinct vehicles in enemy lineups — {len(vehicles)}"
		))
	#endregion
	#region Tasks
	@tasks.loop(
		time = (
			time(hour = timeUtil.sqb_brackets[0][1].hour, minute = 30, tzinfo = UTC),
			time(hour = timeUtil.sqb_brackets[1][1].hour, minute = 30, tzinfo = UTC)
		) # 30 minute delay to account for last-second matches
	)
	async def sqb_post(self):
		self.logger.debug("Running sqb_post")
		await Client.BOT.wait_until_ready()
		async for guild in Config.GuildConfig.guilds():
			ch = guild.get(Config.Channels.SCORE)
			if ch is None or guild.squadron is None:
				continue
			self.pings_cnt = 0
			try:
				data = await ThunderAPI.clan.leaderboardPos(guild.squadron)
			except (ClientError, TimeoutError, ValueError):
				self.logger.exception("Could not get the SQB rank for squadron %s", guild.squadron)
				continue
			if data is None:
				continue
			embed = discord.Embed(title = f"SQB Stats of {data.tag} {data.name}", color = 0xFF0000)
			embed.add_field(name = "Leaderboard ranking", value = data.pos)
			embed.add_field(name = "Squadron rating", value = data.stats.rating)
			embed.add_field(name = "Battles", value = data.stats.battles, inline = False)
			embed.add_field(name = "Ground kills", value = data.stats.ground_kills)
			embed.add_field(name = "Air kills", value = data.stats.air_kills)
			embed.add_field(name = "Deaths", value = data.stats.deaths)
			embed.set_footer(text = f"{datetime.now(UTC).strftime("%Y.%m.%d")}", icon_url = Client.PECK_SERVER_ICON)
			try:
				await ch.send(embed = embed)
			except discord.HTTPException:
				self.logger.exception("Could not post SQB results in guild %s", guild.guild.id)

	#endregion
	#region Context Menu
	@Client.guild_only()
	async def get_wt_name(self, interaction:ext.Interaction, user:discord.Member):
		await interaction.response.defer(ephemeral = True, thinking = True)
		management = interaction.extras["config"].management
		if management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return
		try:
			accounts = await management.get(discord_id = user.id)
		except Config.MANAGEMENT_ERRORS:
			self.logger.exception("Could not look up War Thunder usernames")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		if not accounts:
			await interaction.edit_original_response(content = "Could not find any accounts associated with the user.")
			return
		accounts_string = "\n".join(f'- {account.username}' for account in accounts)
		await interaction.edit_original_response(content = f"The following accounts are connected to the user:\n{accounts_string}")

	@Client.guild_only()
	async def recruit(self, interaction: ext.Interaction, user: discord.Member):
		"""Recruits person for SQB"""
		await interaction.response.defer(thinking = True)
		config = interaction.extras["config"]
		management = config.management
		if management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return
		try:
			accounts = await management.query(1, search = user.id, sort_by = management.SortFields.JOINDATE,
				status = management.Entry.Status.MEMBER)
		except Config.MANAGEMENT_ERRORS:
			self.logger.exception("Could not look up the squadron member for SQB recruitment")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		account = next((entry for entry in accounts if entry.discord_id == user.id), None)
		if account is None:
			await interaction.edit_original_response(content = "This member has no linked squadron account.")
			return
		await self._send_invitation(interaction, config, account.username, user, active_only = True)
	#endregion
	async def cog_load(self):
		for item in self.context_items:
			Client.BOT.tree.add_command(item)
		for item in self.tasks:
			item.start()

	async def cog_unload(self):
		for item in self.context_items:
			Client.BOT.tree.remove_command(item.name, type = item.type)
		for item in self.tasks:
			item.cancel()

async def setup(bot: Client._Bot):
	await bot.add_cog(SQBCog())
