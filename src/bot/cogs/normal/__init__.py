import asyncio
import logging
import re
from datetime import UTC, datetime, time, timedelta

import discord
from discord.ext import commands
from psutil import Process as psutilProcess
from psutil import virtual_memory
from psutil._common import bytes2human

import bot.client as Client
import bot.config as Config
import bot.extensions as ext
import utils.media as Media
import utils.time as timeUtil

from . import modals as Modals


class NormalCog(commands.Cog):
	def __init__(self):
		self.context_items = (
			discord.app_commands.ContextMenu(
				name = "Add up/downvote reactions",
				callback = self.updoot_msg
			),
		)
		self.logger = logging.getLogger(__name__)
		self.logger.debug(f"{self.__class__.__name__} initialized")

	@discord.app_commands.command(description = "Command to report a squadron member")
	@Client.guild_only()
	async def report(self, interaction: ext.Interaction):
		await interaction.response.defer(thinking = True)
		management = interaction.extras["config"].management
		if management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return
		view = Modals.ReportView(management)
		try:
			has_members = await view.change_page(1)
		except Config.MANAGEMENT_ERRORS:
			self.logger.exception("Could not load squadron members for a report")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		if not has_members:
			await interaction.edit_original_response(content = "No squadron members found.")
			return
		await interaction.edit_original_response(view = view)

	@discord.app_commands.command()
	async def info(self, interaction:ext.Interaction):
		embed = discord.Embed(title = "Bot info", color = 0xFF0000)
		embed.add_field(name = "Ping", value = f"{round(Client.BOT.latency*1000, 2)} ms", inline = False)
		uptime = datetime.now(UTC)-Client.BOT.RUNNING_SINCE
		embed.add_field(name = "Uptime", value = f"{uptime.days}d {uptime.seconds//60//60}h {uptime.seconds//60%60}m {uptime.seconds%60}s", inline = False)
		memstat = virtual_memory()
		embed.add_field(name = "Bot RAM usage", value = bytes2human(psutilProcess().memory_info().rss))
		embed.add_field(name = "System RAM usage", value = f"{bytes2human(memstat.used)}/{bytes2human(memstat.total)}", inline = False)
		embed.add_field(name = "System RAM available", value = bytes2human(memstat.available), inline = False)
		embed.set_author(name = "PECK bot", icon_url = Client.BOT.user.display_avatar.url)
		await interaction.response.send_message(embed = embed)

	@discord.app_commands.command()
	async def convert_to_gif(self, interaction:ext.Interaction, image:discord.Attachment, name_appendix: str = ""):
		await interaction.response.defer(thinking = True)
		try:
			file = await Media.convertImageToGif(image, name_appendix = name_appendix)
		except ValueError as e:
			await interaction.edit_original_response(content = str(e))
			return
		await interaction.edit_original_response(content = "Here you go", attachments = [file,])

	@discord.app_commands.command()
	async def ge_to_gjn(self, interaction:ext.Interaction, value:int):
		msg_content = ""
		if value % 10 != 0: # Gaijin limitation: Only sold in steps of 10
			value = round(value, -1)
			msg_content += "An invalid value was given for the value (Not divisible by 10), so the value is calculated using a rounded value\n"
		msg_content += f"{value} GE is worth {round(0.0066*value, 2)} GJN/EUR\n"
		if value < 150: # Gaijin limitation: Minimum buy value is 150
			msg_content += "-# Due to gaijin's limitations, this amount cannot be bought\n"
		elif value > 75000: # Gaijin limitation: Maximum buy value at once is 75000
			msg_content += "-# Due to gaijin's limitations, this amount can't be bought in one purchase, so the amount cannot be calculated precisely\n"
			msg_content += f"-# This amount can be bought by purchasing {value//75000}x 75000 GE and then {value%75000} GE separately"
		await interaction.response.send_message(msg_content)

	# region Download Commands
	group_download = discord.app_commands.Group(name = "download", description = "Commands for downloading media from providers")

	@group_download.command(name = "medal", description = "Gives the raw .mp4 of the shared link")
	@discord.app_commands.describe(share_url = "Medal share link to the clip")
	async def download_medal_clip(self, interaction:ext.Interaction, share_url:str):
		URL_REGEX = re.compile(r"https://medal.tv/games/(.*)/clips/(.*)")
		if URL_REGEX.fullmatch(share_url) is None:
			await interaction.response.send_message(content = "You did not provide a valid medal.tv url.", ephemeral = True)
			return
		await interaction.response.defer(thinking = True, ephemeral = True)
		try:
			clip = await Media.medalDownload(share_url)
		except LookupError as e:
			await interaction.edit_original_response(content = f"An error occurred while downloading the clip: {e}")
			return
		await interaction.followup.send("Here you go.", file = clip)
	# endregion
	# region Request Commands
	@discord.app_commands.command(name = "request_user")
	@discord.app_commands.describe(user = "The user to search for")
	async def request_wt(self, interaction: ext.Interaction, user:discord.Member):
		"""Requests a user's War Thunder username(s) from the database"""
		await interaction.response.defer(thinking = True)
		config = await Config.GuildConfig.from_id(interaction)
		if config is None:
			await interaction.edit_original_response(content = "This server is not yet configured.")
			return
		management = config.management
		if management is None:
			await interaction.edit_original_response(content = Config.MANAGEMENT_NOT_CONFIGURED)
			return

		try:
			db_user = await management.get(discord_id = user.id)
		except Config.MANAGEMENT_ERRORS:
			self.logger.exception("Could not look up War Thunder accounts for /request_user")
			await interaction.edit_original_response(content = Config.MANAGEMENT_UNAVAILABLE)
			return
		if not db_user:
			await interaction.edit_original_response(content = "User not found")
			return
		await interaction.edit_original_response(content = f"Account(s) found: \n{"\n".join(f"- {i.username}" for i in db_user)}")
	# endregion

	@discord.app_commands.command()
	async def deepseek_peak(self, interaction: ext.Interaction):
		"""Determines whether currently it is on- or off-peak for Deepseek:tm: API token usage"""
		peak_times = (
			( time(hour = 1, tzinfo = UTC), time(hour = 4, tzinfo = UTC) ),
			( time(hour = 6, tzinfo = UTC), time(hour = 10, tzinfo = UTC) )
		)
		rn = datetime.now(UTC)
		next_peak_start = datetime.combine(rn.date(), peak_times[0][0])

		for peak_start, peak_end in peak_times:
			if peak_start <= rn.timetz() <= peak_end:
				await interaction.response.send_message(
					content = f"We are currently in peak time\nPeak time ends {timeUtil.discord_timestamp(datetime.combine(rn.date(), peak_end), type = timeUtil.timestampTypes.RELATIVE)}",
					ephemeral = True
				)
				return
			if rn.timetz() < peak_start and next_peak_start.timetz() < rn.timetz():
				next_peak_start = datetime.combine(rn.date(), peak_start)

		if next_peak_start.timetz() < rn.timetz():
			next_peak_start = datetime.combine((rn + timedelta(days = 1)).date(), peak_times[0][0])

		await interaction.response.send_message(
			content = f"We are currently in off-peak time\nPeak time starts {timeUtil.discord_timestamp(next_peak_start, type = timeUtil.timestampTypes.RELATIVE)}",
			ephemeral = True
		)

	#region Tasks

	#endregion
	#region Context Menu
	async def updoot_msg(self, interaction: discord.Interaction, message: discord.Message):
		await interaction.response.defer(ephemeral = True)
		await message.add_reaction(Client.BOT.get_emoji(1277999470038220902))
		await asyncio.sleep(0.2)
		await message.add_reaction(Client.BOT.get_emoji(1277999500262244362))
		await interaction.edit_original_response(content = "Successfully added reactions")
	#endregion
	async def cog_load(self):
		for item in self.context_items:
			Client.BOT.tree.add_command(item)
	async def cog_unload(self):
		for item in self.context_items:
			Client.BOT.tree.remove_command(item.name, type = item.type)

async def setup(bot: Client._Bot):
	await bot.add_cog(NormalCog())
