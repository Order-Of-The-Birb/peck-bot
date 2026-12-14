import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum, auto
from os import getenv
from pathlib import Path
from random import choice
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Literal, overload

import discord
from aiohttp import ClientError
from typing_extensions import Doc

import bot.client as Client
import bot.extensions as ext
import utils.network as Network
from paths import GUILDS

_MANAGEMENT_URL: str = getenv("management_api_url", "http://127.0.0.1:8000/").strip().removesuffix("/")
MANAGEMENT_ERRORS = (ClientError, TimeoutError, ValueError)
MANAGEMENT_NOT_CONFIGURED = "Configure squadron management for this server first."
MANAGEMENT_UNAVAILABLE = "Squadron management is unavailable. Please try again later."

class Channels(Enum):
	ANNOUNCEMENTS = auto()
	AUDIT_LOG = auto()
	LOGS = auto()
	SCORE = auto()
	SQB = auto()
	PROPAGANDA = auto()
	WTNEWS = auto()
	CLIPS = auto()
class Roles(Enum):
	MEMBER = auto()
	EX_MEMBER = auto()
	PING = auto()
	OLD_TIMER = auto()
	MAJOR_NEWS = auto()
	EVENT_NEWS = auto()
	APPLICANT = auto()
	COMMON = auto()
class Categories(Enum):
	CLIPS = auto()
	SQUAD_VC = auto()

_CACHE: dict[int, GuildConfig] = {}
_CONFIG_LOCK = Lock()
_logger = logging.getLogger(__name__)


def _write_config(path: Path, data: dict) -> None:
	"""Replace the file only after the complete configuration is on disk."""
	file = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
	temp = Path(file.name)
	try:
		with file:
			json.dump(data, file, indent=4)
			file.write("\n")
		temp.replace(path)
	finally:
		temp.unlink(missing_ok=True)


class GuildConfig:
	class _Management:
		squadron_id: int

		def __init__(self, squadron_id: int):
			self.squadron_id = squadron_id

		@dataclass(slots = True, frozen = True)
		class Entry:
			class ContextModels:
				@dataclass(slots = True)
				class AbsenceOnce:
					id: int
					from_: date
					to: date
					type: Literal["onceAbsence"] = "onceAbsence"

				@dataclass(slots = True)
				class AbsenceRecurring:
					id: int
					weekdays: list[int] | None = None
					monthDay: int | None = None
					type: Literal["recurringAbsence"] = "recurringAbsence"

				@dataclass(slots = True)
				class Miscellaneous:
					id: int
					comment: str
					type: Literal["misc"] = "misc"

			class Status(Enum):
				MEMBER = "member"
				EX_MEMBER = "ex_member"
			gaijin_id: int
			username: str
			discord_id: int | None
			status: Status
			joined_at: datetime | None
			timezone: int | None
			sqb_part: bool | None

			@classmethod
			def from_dict(cls, obj:dict[str, str|int]):
				return cls(
					obj["gaijin_id"],
					obj["username"],
					obj["discord_id"],
					GuildConfig._Management.Entry.Status(obj["status"]),
					datetime.fromtimestamp(obj["joined_at"], UTC) if obj["joined_at"] is not None else None,
					obj["tz"],
					obj["sqb_part"]
				)

			async def context(self) -> tuple["ContextModels.AbsenceOnce | ContextModels.AbsenceRecurring | ContextModels.Miscellaneous", ...]:
				async with Network.get(f"{_MANAGEMENT_URL}/api/v1/users/{self.gaijin_id}/context") as r:
					data: list[dict[str, int|str|list[str]]] = await r.json()
				parsed = []
				for item in data:
					match item.get("type"):
						case "recurringAbsence":
							parsed.append(self.ContextModels.AbsenceRecurring(
								id = item["id"],
								weekdays = item.get("weekdays"),
								monthDay = item.get("monthDay")
							))
						case "onceAbsence":
							parsed.append(self.ContextModels.AbsenceOnce(
								id = item["id"],
								from_ = datetime.strptime(item["from"], "%Y-%m-%d"),
								to = datetime.strptime(item["from"], "%Y-%m-%d")
							))
						case "misc":
							parsed.append(self.ContextModels.Miscellaneous(
								id = item["id"],
								comment = item["comment"]
							))
						case _:
							raise RuntimeError(f"Invalid type {item.get("type")} given")
				return tuple(parsed)

		@overload
		async def get(self, *, username:str, discord_id: int | None = None, gaijin_id: int | None = None) -> tuple["Entry", ...]: ...
		@overload
		async def get(self, *, username:str | None = None, discord_id: int, gaijin_id: int | None = None) -> tuple["Entry", ...]: ...
		@overload
		async def get(self, *, username:str | None = None, discord_id: int | None = None, gaijin_id: int) -> "Entry| None": ...
		async def get(self, *, username:str | None = None, discord_id: int | None = None, gaijin_id: int | None = None):
			if not (username or discord_id or gaijin_id):
				raise RuntimeError("You must provide either `username`, `discord_id` or `gaijin_id`")
			if len([i for i in [username, discord_id, gaijin_id] if i is not None]) != 1:
				raise RuntimeError("You must provide only one of `username`, `discord_id` or `gaijin_id`")

			if username or discord_id:
				user = username or discord_id
				name = username.casefold() if username else None
				i = 1
				users = []
				while True:
					async with Network.get(f"{_MANAGEMENT_URL}/api/v1/users", params={"search": user, "page": i}) as r:
						data = (await r.json())["data"]
					if data == []:
						return tuple(users)
					for _user in data:
						if (name and name in _user["username"].casefold()) or (discord_id and _user["discord_id"] == discord_id):
							users.append(self.Entry.from_dict(_user))
					i += 1

			elif gaijin_id:
				async with Network.get(f"{_MANAGEMENT_URL}/api/v1/users/{gaijin_id}") as r:
					data = (await r.json())["data"]
				if not data:
					return
				return self.Entry.from_dict(data)


		class SortFields(Enum):
			NAME = "username"
			GAIJIN = "gaijin_id"
			STATUS = "status"
			DISCORD = "discord_id"
			TZ = "tz"
			SQB = "sqb_part"
			JOINDATE = "joined_at"
		async def query(
			self,
			page:int = 1,
			/, *,
			per_page: int = 50,
			search: Annotated[int | str | None, Doc("Search for a specific user")] = None,
			status: Annotated[Entry.Status | None, Doc("Filter by a specific status\nString searches by username, int searches both Gaijin and Discord IDs")] = None,
			tz: Annotated[int | None, Doc("Filter by a specific timezone")] = None,
			sort_direction: Literal["asc", "desc"] = "asc",
			sort_by: SortFields | None = None
		) -> tuple["GuildConfig._Management.Entry", ...]:
			if page < 1:
				raise ValueError("Page value must be above 0")
			if not 1 <= per_page <= 100:
				raise ValueError("per_page must be between 1 and 100")
			if tz is not None and not -11 <= tz <= 12:
				raise ValueError(f"timezone value '{tz}' is invalid")
			if sort_direction not in ["asc", "desc"]:
				raise ValueError(f"Invalid sort direction '{sort_direction}' given")

			queries = {
				"page": page,
				"per_page": per_page
			}
			if sort_by is not None:
				queries["sort_direction"] = sort_direction
				queries["sort_by"] = sort_by.value
			if tz is not None:
				queries["tz"] = tz
			if search is not None:
				queries["search"] = search
			if status is not None:
				queries["status"] = status.value

			async with Network.get(f"{_MANAGEMENT_URL}/api/v1/users", params=queries) as r:
				data = (await r.json())["data"]
			for i, user in enumerate(data):
				data[i] = GuildConfig._Management.Entry.from_dict(user)
			return tuple(data)

	def __init__(self, guild_id: int, path: Path, data: dict):
		self.__ID = guild_id
		self.__CONFIG_PATH = path
		self.__data = data
		squadron_id = data.get("squadron")
		self.__MANAGEMENT = self._Management(squadron_id) if squadron_id is not None else None

	@classmethod
	async def from_id(cls, guild_id: int | discord.Interaction | None, create: bool = False) -> "GuildConfig | None":
		if isinstance(guild_id, discord.Interaction):
			guild_id = guild_id.guild_id
		if guild_id is None or Client.BOT.get_guild(guild_id) is None:
			return None
		if guild_id in _CACHE:
			return _CACHE[guild_id]
		return await asyncio.to_thread(cls._load, guild_id, create)

	@classmethod
	def _load(cls, guild_id: int, create: bool) -> "GuildConfig | None":
		with _CONFIG_LOCK:
			if guild_id in _CACHE:
				return _CACHE[guild_id]
			path = GUILDS / f"{guild_id}.json"
			try:
				text = path.read_text(encoding="utf-8")
			except FileNotFoundError:
				if not create:
					return None
				path.parent.mkdir(parents=True, exist_ok=True)
				text = ""
			if text:
				data = json.loads(text)
				if not isinstance(data, dict):
					raise ValueError(f"Expected a JSON object in {path.name}")
			else:
				# Earlier versions could leave a new configuration empty.
				data = {}
				_write_config(path, data)
			config = cls(guild_id, path, data)
			_CACHE[guild_id] = config
			return config

	@staticmethod
	async def guilds() -> AsyncIterator[GuildConfig]:
		for path in GUILDS.glob("*.json"):
			if not path.stem.isdecimal():
				continue
			try:
				config = await GuildConfig.from_id(int(path.stem))
			except (OSError, ValueError):
				_logger.exception("Could not read guild configuration %s", path.name)
				continue
			if config is not None:
				yield config

	#region Get
	@overload
	def get(self, value: Literal[Roles.COMMON]) -> tuple[discord.Role, ...]: ...
	@overload
	def get(self, value: Roles) -> discord.Role | None: ...
	@overload
	def get(self, value: Categories) -> discord.CategoryChannel | None: ...
	@overload
	def get(self, value: Literal[Channels.ANNOUNCEMENTS, Channels.AUDIT_LOG, Channels.LOGS, Channels.SCORE, Channels.PROPAGANDA]) -> discord.TextChannel | None: ...
	@overload
	def get(self, value: Literal[Channels.WTNEWS, Channels.CLIPS]) -> ext.ForumChannel | None: ...
	def get(self, value: Roles|Channels|Categories):
		if isinstance(value, Channels):
			channel_id = self.__data.get("channels", {}).get(value.name)
			if channel_id is None:
				return None
			channel = self.guild.get_channel(channel_id)
			if isinstance(channel, discord.ForumChannel):
				channel.__class__ = ext.ForumChannel
			return channel
		if isinstance(value, Categories):
			category_id = self.__data.get("categories", {}).get(value.name)
			return self.guild.get_channel(category_id) if category_id is not None else None
		roles = self.__data.get("roles", {})
		if value == Roles.COMMON:
			return tuple(role for role_id in roles.get(value.name, []) if (role := self.guild.get_role(role_id)))
		role_id = roles.get(value.name)
		return self.guild.get_role(role_id) if role_id is not None else None
	#endregion

	@property
	def guild(self)	-> discord.Guild:
		return Client.BOT.get_guild(self.__ID)
	@property
	def squadron(self) -> int | None:
		return self.__data.get("squadron")
	@property
	def management(self) -> _Management | None:
		return self.__MANAGEMENT

	async def create_missing_tags_wtnews(self):
		channel = self.get(Channels.WTNEWS)
		tags = list(channel.available_tags)
		existing = {tag.name for tag in tags}
		required = ("Event", "Development", "Video", "Shop", "Fixed", "eSport", "Market", "Special", "Warbonds", "Fair Play", "Update")
		missing = [discord.ForumTag(name=name, moderated=True) for name in required if name not in existing]
		# Discord allows up to 20 tags in a forum.
		additions = missing[:max(0, 20 - len(tags))]
		if additions:
			channel = await channel.edit(available_tags=tags + additions, reason="Add missing news tags")
		return channel.available_tags

	async def random_propaganda(self):
		channel = self.get(Channels.PROPAGANDA)
		if channel is None:
			raise ext.MissingConfigError("Propaganda channel not set up")

		attachments = []
		async for msg in channel.history(limit = None):
			if not msg.attachments:
				await msg.delete(reason = "No propaganda attachment given")
			else:
				attachments.extend(msg.attachments)
		if attachments:
			return choice(attachments)
		return None

	async def set(
		self,
		key: Roles | Channels | Categories,
		value: int | discord.abc.Snowflake | list[int | discord.Role],
	):
		if key == Roles.COMMON:
			values = value if isinstance(value, list) else [value]
			ids = [item if isinstance(item, int) else item.id for item in values]
		else:
			ids = value if isinstance(value, int) else value.id
		section = {Channels: "channels", Roles: "roles", Categories: "categories"}[type(key)]
		await asyncio.to_thread(self._set_value, section, key.name, ids)

	def _set_value(self, section: str, key: str, value: int | list[int]):
		with _CONFIG_LOCK:
			updated = self.__data.copy()
			updated[section] = {**updated.get(section, {}), key: value}
			_write_config(self.__CONFIG_PATH, updated)
			self.__data = updated
