import asyncio
import json
import logging
from os import getenv
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from modules.peck_ai import PeckAI, PeckAIError
from modules.peck_lookup import match_lookup
from utils.bot import ChannelIDs

if TYPE_CHECKING:
	from utils.bot import Bot


logger = logging.getLogger(__name__)
MAX_PROMPT_LENGTH = 2000
MAX_REPLY_LENGTH = 2000
INFERENCE_WAIT_SECONDS = 15


class PeckAICog(commands.Cog):
	def __init__(self, bot: 'Bot', ai: PeckAI):
		self.bot = bot
		self.ai = ai
		self.inference = asyncio.Lock()

	async def cog_load(self):
		await self.ai.start()

	async def cog_unload(self):
		await self.ai.close()

	async def _get_prompt(self, message: discord.Message) -> tuple[str, str | None] | None:
		bot_user = self.bot.user
		if (
			bot_user is None or message.author.bot or message.webhook_id is not None
			or message.guild is None or message.guild.id != self.bot.peckServer
			or message.channel.id == self.bot.channelIDs[ChannelIDs.WTNEWS]
		):
			return None
		content = message.content.strip()
		for tag in (f"<@{bot_user.id}>", f"<@!{bot_user.id}>"):
			if content.startswith(tag):
				return content[len(tag):].lstrip().removeprefix(",").strip(), None

		# Without a mention, even a direct lookup must be a reply to Peck.
		previous_reply = await self._peck_reply(message)
		return (content, previous_reply) if previous_reply is not None else None

	async def _peck_reply(self, message: discord.Message) -> str | None:
		reference = message.reference
		if message.type != discord.MessageType.reply or reference is None or reference.channel_id != message.channel.id:
			return None
		target = reference.resolved or reference.cached_message
		if target is None and reference.message_id is not None:
			try:
				target = await message.channel.fetch_message(reference.message_id)
			except discord.HTTPException:
				return None
		bot_user = self.bot.user
		if bot_user is not None and isinstance(target, discord.Message) and target.author.id == bot_user.id:
			return target.content[:MAX_REPLY_LENGTH]
		return None

	def _stored_timezone(self, author_id: int) -> int | None:
		offsets = set()
		for account in self.bot.db.getByDID(author_id):
			try:
				offset = account.timezone
			except KeyError:
				continue
			if type(offset) is int and -12 <= offset <= 14:
				offsets.add(offset)
		return offsets.pop() if len(offsets) == 1 else None

	async def _reply(self, message: discord.Message, text: str) -> None:
		if len(text) > MAX_REPLY_LENGTH:
			text = text[:MAX_REPLY_LENGTH - 1].rstrip() + "…"
		try:
			await message.reply(text, allowed_mentions=discord.AllowedMentions.none(), mention_author=False)
		except discord.HTTPException:
			logger.warning("Could not send the Peck AI response to Discord")

	async def handle_message(self, message: discord.Message) -> bool:
		request = await self._get_prompt(message)
		if request is None:
			return False
		prompt, previous_reply = request
		if not prompt:
			await self._reply(message, "Add a question to your message.")
			return True
		if len(prompt) > MAX_PROMPT_LENGTH:
			await self._reply(message, f"Please keep your question to {MAX_PROMPT_LENGTH:,} characters.")
			return True

		lookup = match_lookup(prompt)
		author_id = message.author.id
		timezone = self._stored_timezone(author_id) if lookup is None or lookup.tool == "get_sqb_today" else None
		if lookup:
			answer = await self.ai.answer_lookup(lookup, default_timezone=timezone)
		else:
			if previous_reply is None:
				previous_reply = await self._peck_reply(message)
			if self.inference.locked():
				await self._reply(message, f"Airbot is busy. I’ll wait up to {INFERENCE_WAIT_SECONDS} seconds for it to free up.")
			try:
				async with asyncio.timeout(INFERENCE_WAIT_SECONDS):
					await self.inference.acquire()
			except TimeoutError:
				await self._reply(message, "Airbot is still busy. Try again in a moment.")
				return True
			try:
				if previous_reply:
					prompt = json.dumps({"previous_peck_reply": previous_reply, "question": prompt}, ensure_ascii=False)
				answer = await self.ai.answer(prompt, default_timezone=timezone)
			except PeckAIError:
				logger.warning("Airbot could not answer a Peck AI request")
				answer = "Peck Bot couldn’t answer right now. Try again in a moment."
			finally:
				self.inference.release()
		await self._reply(message, answer)
		return True


async def setup(bot: 'Bot'):
	base_url = getenv("PECK_AI_BASE_URL", "").strip()
	if not base_url:
		return
	model = getenv("PECK_AI_MODEL", "gemma-4-heretic").strip() or "gemma-4-heretic"
	try:
		ai = PeckAI(base_url, model)
	except ValueError:
		logger.warning("Invalid Peck AI configuration. Discord AI replies are disabled.")
		return
	await bot.add_cog(PeckAICog(bot, ai))
