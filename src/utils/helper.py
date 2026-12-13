import asyncio
import logging
import re

import discord

import bot.client as Client
import bot.config as Config
import bot.extensions as Shared

logger = logging.getLogger(__name__)

def demarkdownify(text:str):
	replace_list = ["_", "*", "#", "~", "`", "|"]
	for i in replace_list:
		text = text.replace(i, "\\"+i)
	return text

async def get_clip_threads(channel: Shared.ForumChannel, user_id: int) -> tuple[discord.Thread | None, discord.Thread | None]:
	user_thread: discord.Thread | None = None
	vote_thread: discord.Thread | None = None

	name = str(user_id)

	async for thread in channel.get_threads():
		if thread.flags.pinned:
			vote_thread = thread
		elif user_thread is None and thread.name == name:
			user_thread = thread
		if vote_thread is not None and user_thread is not None:
			break
	return vote_thread, user_thread

async def find_clip_channel(config: Config.GuildConfig, request: str) -> discord.Thread | discord.TextChannel | None:
	text = request.casefold()
	category = config.get(Config.Categories.CLIPS)
	if isinstance(category, discord.CategoryChannel):
		for channel in category.text_channels:
			names = [channel.name, *(channel.topic or "").splitlines()]
			if any(name.strip() and name.strip().casefold() in text for name in names):
				return channel

	forum = config.get(Config.Channels.CLIPS)
	if not isinstance(forum, Shared.ForumChannel):
		return None
	threads: list[discord.Thread] = []
	async for thread in forum.get_threads(exclude_pinned=True):
		if not thread.name.isdecimal():
			continue
		member = config.guild.get_member(int(thread.name))
		names = [thread.name]
		if member is not None:
			names.extend((member.name, member.display_name))
		if any(re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", text) for name in names):
			return thread
		threads.append(thread)

	# Check aliases only after ruling out a direct member match.
	for thread in threads:
		try:
			# Discord gives a forum post and its starter message the same ID.
			starter = thread.starter_message or await thread.fetch_message(thread.id)
		except (discord.NotFound, discord.Forbidden) as exc:
			logger.warning("Cannot read starter message for clip thread %s (HTTP %s)", thread.id, exc.status)
			continue
		for line in starter.content.splitlines():
			if line.startswith("- ") and (alias := line[2:].strip().casefold()) and alias in text:
				return thread
	return None

async def count_votes(message: discord.Message) -> tuple[int, int]:
	for_votes = 0
	against_votes = 0
	for_vote_emoji = await asyncio.to_thread(Client.BOT.get_emoji, 1277999470038220902)
	against_vote_emoji = await asyncio.to_thread(Client.BOT.get_emoji, 1277999500262244362)
	for vote in message.reactions:
		if not vote.me:
			continue
		if vote.emoji == for_vote_emoji:
			for_votes = vote.count-1
		elif vote.emoji == against_vote_emoji:
			against_votes = vote.count-1

	return for_votes, against_votes
