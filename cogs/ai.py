import asyncio
import json
import logging
from collections import OrderedDict
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from os import getenv
from time import monotonic
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord.ext import commands

from modules.peck_ai import DEFAULT_MODEL, PeckAI, PeckAIError
from modules.peck_lookup import (
	LOOKUP_ERROR,
	VehicleChoice,
	match_lookup,
	match_vehicle_followup,
)
from utils.bot import ChannelIDs

if TYPE_CHECKING:
	from utils.bot import Bot


logger = logging.getLogger(__name__)
MAX_PROMPT_LENGTH = 2000
MAX_REPLY_LENGTH = 2000
INFERENCE_WAIT_SECONDS = 15
HISTORY_TTL = 15 * 60
MAX_SAVED_REPLIES = 128
MAX_HISTORY_TURNS = 3


@dataclass(frozen=True, slots=True)
class _Turn:
	created: float
	channel_id: int
	author_id: int
	question: str
	reply: str
	parent_id: int | None
	vehicles: tuple[VehicleChoice, ...]

	def for_model(self) -> tuple[str, str]:
		# Keep the exact selection, without giving Airbot an earlier rating to reuse.
		if len(self.vehicles) == 1:
			vehicle = self.vehicles[0]
			return self.question, (
				f"Looked up vehicle_id={vehicle.identifier}, mode={vehicle.mode or 'all'}. "
				"Use get_vehicle_br for current ratings."
			)
		if self.vehicles:
			choices = ", ".join(f"{i}. vehicle_id={v.identifier}" for i, v in enumerate(self.vehicles, 1))
			return self.question, f"{self.reply}\n{choices}"
		return self.question, self.reply


class PeckAICog(commands.Cog):
	def __init__(self, bot: 'Bot', ai: PeckAI):
		self.bot = bot
		self.ai = ai
		self.inference = asyncio.Lock()
		self._turns: OrderedDict[int, _Turn] = OrderedDict()

	async def cog_load(self):
		await self.ai.start()

	async def cog_unload(self):
		self._turns.clear()
		await self.ai.close()

	def _prune(self) -> None:
		cutoff = monotonic() - HISTORY_TTL
		while self._turns and (len(self._turns) > MAX_SAVED_REPLIES or next(iter(self._turns.values())).created <= cutoff):
			self._turns.popitem(last=False)

	def _history(self, message: discord.Message, previous_reply: str) -> list[_Turn]:
		# The parent was verified as Peck's message in this guild and channel.
		# Never walk Discord history or cross from a reply into another member's questions.
		self._prune()
		reply_id = message.reference.message_id
		turns = []
		while reply_id is not None and len(turns) < MAX_HISTORY_TURNS:
			turn = self._turns.get(reply_id)
			if not turn or turn.author_id != message.author.id or turn.channel_id != message.channel.id:
				break
			if not turns and turn.reply != previous_reply:
				break
			turns.append(turn)
			reply_id = turn.parent_id
		return turns[::-1]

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

	async def _reply(self, message: discord.Message, text: str) -> discord.Message | None:
		if len(text) > MAX_REPLY_LENGTH:
			text = text[:MAX_REPLY_LENGTH - 1].rstrip() + "…"
		try:
			return await message.reply(text, allowed_mentions=discord.AllowedMentions.none(), mention_author=False)
		except discord.HTTPException:
			logger.warning("Could not send the Peck AI response to Discord")
			return None

	async def _chat(self, message: discord.Message, prompt: str, previous_reply: str | None,
					turns: list[_Turn], timezone: int | None) -> str:
		async with AsyncExitStack() as stack:
			# A failed typing notification must not cost the user their answer.
			if isinstance(message.channel, discord.abc.Messageable):
				with suppress(discord.HTTPException, aiohttp.ClientError, OSError):
					async with asyncio.timeout(1):
						await stack.enter_async_context(message.channel.typing())
			if turns:
				history = tuple(turn.for_model() for turn in turns)
				return await self.ai.answer(prompt, default_timezone=timezone, history=history)
			if previous_reply:
				prompt = json.dumps({"previous_peck_reply": previous_reply, "question": prompt}, ensure_ascii=False)
			return await self.ai.answer(prompt, default_timezone=timezone)

	async def handle_message(self, message: discord.Message) -> bool:
		request = await self._get_prompt(message)
		if request is None:
			return False
		prompt, previous_reply = request
		if not prompt:
			if message.attachments:
				await self._reply(message, "I can only read text. Paste the relevant details and your question here.")
			else:
				await self._reply(message, "Add a question to your message.")
			return True
		if len(prompt) > MAX_PROMPT_LENGTH:
			await self._reply(message, f"Please keep your question to {MAX_PROMPT_LENGTH:,} characters.")
			return True

		lookup = match_lookup(prompt)
		vehicles = ()
		if previous_reply is None and lookup is None:
			previous_reply = await self._peck_reply(message)
		turns = self._history(message, previous_reply) if previous_reply else []
		if lookup is None and turns:
			lookup = match_vehicle_followup(prompt, turns[-1].vehicles)
		author_id = message.author.id
		timezone = self._stored_timezone(author_id) if lookup is None or lookup.tool == "get_sqb_today" else None
		if lookup:
			result = await self.ai.answer_lookup(lookup, default_timezone=timezone)
			answer, vehicles = result.text, result.vehicles
		else:
			if self.inference.locked():
				await self._reply(message, f"Airbot is busy. I’ll wait up to {INFERENCE_WAIT_SECONDS} seconds for it to free up.")
			try:
				async with asyncio.timeout(INFERENCE_WAIT_SECONDS):
					await self.inference.acquire()
			except TimeoutError:
				await self._reply(message, "Airbot is still busy. Try again in a moment.")
				return True
			try:
				answer = await self._chat(message, prompt, previous_reply, turns, timezone)
			except PeckAIError as error:
				logger.warning("Airbot could not answer (%s)", type(error.__cause__ or error).__name__)
				answer = None
			finally:
				self.inference.release()
			if answer is None:
				await self._reply(message, "I couldn’t finish that answer. Try again, or ask me for a vehicle BR or today’s SQB times.")
				return True
		sent = await self._reply(message, answer)
		if sent is not None and answer != LOOKUP_ERROR:
			self._turns[sent.id] = _Turn(
				monotonic(), message.channel.id, author_id, prompt, sent.content[:MAX_REPLY_LENGTH],
				message.reference.message_id if turns else None, vehicles,
			)
			self._prune()
		return True


async def setup(bot: 'Bot'):
	base_url = getenv("PECK_AI_BASE_URL", "").strip()
	if not base_url:
		return
	model = getenv("PECK_AI_MODEL", "").strip() or DEFAULT_MODEL
	try:
		ai = PeckAI(base_url, model, command_tree=bot.tree)
	except ValueError:
		logger.warning("Invalid Peck AI configuration. Discord AI replies are disabled.")
		return
	await bot.add_cog(PeckAICog(bot, ai))
