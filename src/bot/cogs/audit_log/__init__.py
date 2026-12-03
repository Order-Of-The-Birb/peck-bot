import logging
from asyncio import sleep as aSleep
from calendar import monthrange
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from typing import Literal

import discord
from discord.ext import commands

import bot.client as Client
import bot.config as Config


class AuditColor(IntEnum):
	# Taken directly from Dyno's colors
	CREATE = 0x43B582
	DELETE = 0xFF470F
	MODIFY = 0x337FD5
class AuditLogDiffTypes(StrEnum):
	ACTIONS = "actions"
	AFK_CHANNEL = "afk_channel"
	AFK_TIMEOUT = "afk_timeout"
	ALLOW = "allow"
	APP_COMMAND_PERMISSIONS = "app_command_permissions"
	APPLIED_TAGS = "applied_tags"
	ARCHIVED = "archived"
	AUTO_ARCHIVE_DURATION = "auto_archive_duration"
	AVAILABLE = "available"
	AVAILABLE_TAGS = "available_tags"
	AVATAR = "avatar"
	BANNER = "banner"
	BITRATE = "bitrate"
	CHANNEL = "channel"
	CODE = "code"
	COLOR = "color"
	COLOUR = "colour"
	COVER_IMAGE = "cover_image"
	DEAF = "deaf"
	DEFAULT_AUTO_ARCHIVE_DURATION = "default_auto_archive_duration"
	DEFAULT_CHANNELS = "default_channels"
	DEFAULT_NOTIFICATIONS = "default_notifications"
	DEFAULT_REACTION_EMOJI = "default_reaction_emoji"
	DEFAULT_THREAD_SLOWMODE_DELAY = "default_thread_slowmode_delay"
	DENY = "deny"
	DESCRIPTION = "description"
	DISCOVERY_SPLASH = "discovery_splash"
	EMOJI = "emoji"
	ENABLE_EMOTICONS = "enable_emoticons"
	ENABLED = "enabled"
	ENTITY_TYPE = "entity_type"
	EVENT_TYPE = "event_type"
	EXEMPT_CHANNELS = "exempt_channels"
	EXEMPT_ROLES = "exempt_roles"
	EXPIRE_BEHAVIOR = "expire_behavior"
	EXPIRE_BEHAVIOUR = "expire_behaviour"
	EXPIRE_GRACE_PERIOD = "expire_grace_period"
	EXPLICIT_CONTENT_FILTER = "explicit_content_filter"
	FLAGS = "flags"
	FORMAT_TYPE = "format_type"
	GUILD = "guild"
	HOIST = "hoist"
	ICON = "icon"
	ID = "id"
	IN_ONBOARDING = "in_onboarding"
	INVITABLE = "invitable"
	INVITER = "inviter"
	LOCKED = "locked"
	MAX_AGE = "max_age"
	MAX_USES = "max_uses"
	MENTIONABLE = "mentionable"
	MFA_LEVEL = "mfa_level"
	MODE = "mode"
	MUTE = "mute"
	NAME = "name"
	NICK = "nick"
	NSFW = "nsfw"
	OPTIONS = "options"
	OVERWRITES = "overwrites"
	OWNER = "owner"
	PERMISSIONS = "permissions"
	POSITION = "position"
	PREFERRED_LOCALE = "preferred_locale"
	PREMIUM_PROGRESS_BAR_ENABLED = "premium_progress_bar_enabled"
	PRIVACY_LEVEL = "privacy_level"
	PROMPTS = "prompts"
	PRUNE_DELETE_DAYS = "prune_delete_days"
	PUBLIC_UPDATES_CHANNEL = "public_updates_channel"
	REQUIRED = "required"
	ROLES = "roles"
	RTC_REGION = "rtc_region"
	RULES_CHANNEL = "rules_channel"
	SECONDARY_COLOR = "secondary_color"
	SECONDARY_COLOUR = "secondary_colour"
	SINGLE_SELECT = "single_select"
	SLOWMODE_DELAY = "slowmode_delay"
	SPLASH = "splash"
	STATUS = "status"
	SYSTEM_CHANNEL = "system_channel"
	SYSTEM_CHANNEL_FLAGS = "system_channel_flags"
	TEMPORARY = "temporary"
	TERTIARY_COLOR = "tertiary_color"
	TERTIARY_COLOUR = "tertiary_colour"
	TIMED_OUT_UNTIL = "timed_out_until"
	TITLE = "title"
	TOPIC = "topic"
	TRIGGER = "trigger"
	TRIGGER_TYPE = "trigger_type"
	TYPE = "type"
	UNICODE_EMOJI = "unicode_emoji"
	USER = "user"
	USER_LIMIT = "user_limit"
	USES = "uses"
	VANITY_URL_CODE = "vanity_url_code"
	VERIFICATION_LEVEL = "verification_level"
	VIDEO_QUALITY_MODE = "video_quality_mode"
	VOLUME = "volume"
	WIDGET_CHANNEL = "widget_channel"
	WIDGET_ENABLED = "widget_enabled"
class auditLogCog(commands.Cog):
	def __init__(self):
		self.logger = logging.getLogger(__name__)
		self.logger.debug(f"{self.__class__.__name__} initialized")
	# region Helpers
	@staticmethod
	def _format_account_age(created_at: datetime, now: datetime | None = None) -> str:
		"""Return a calendar-accurate age string in years, months, days."""
		current = (now or datetime.now(UTC)).astimezone(UTC).date()
		created = created_at.astimezone(UTC).date()

		if current < created:
			return "0 years, 0 months, 0 days"

		years = current.year - created.year
		months = current.month - created.month
		days = current.day - created.day

		if days < 0:
			months -= 1
			prev_month = 12 if current.month == 1 else current.month - 1
			prev_month_year = current.year - 1 if current.month == 1 else current.year
			days += monthrange(prev_month_year, prev_month)[1]

		if months < 0:
			years -= 1
			months += 12

		return f"{f"{years} year{"s" if years > 1 else ""}, " if years > 0 else ""}{f"{months} month{"s" if months > 1 else ""}, " if months > 0 else ""}{days} days"

	@staticmethod
	async def generateAuditLog(
		guild: int,
		/,
		*,
		description:str | None = None,
		author:discord.User|discord.Member|discord.Guild = None,
		title:str  | None = None,
		url:str | None = None,
		color:int | None = None,
		footer_text:str | None = None,
		footer_icon_url:str | None = None,
		items:list[dict[Literal["name", "value"], str]] | None = None,
		timestamp:datetime | None = None,
		author_name_override:str | None = None,
		author_avatar_thumbnail:bool = False
	) -> None:
		config = await Config.GuildConfig.from_id(guild)
		if config is None:
			return
		channel = config.get(Config.Channels.AUDIT_LOG)
		if channel is None:
			return
		if items is None:
			items = []

		embed = discord.Embed(
			title = title,
			description = description,
			timestamp = datetime.now(UTC) if not timestamp else timestamp,
			color = color,
			url = url
		)
		if author_avatar_thumbnail:
			embed.set_thumbnail(
				url = (
					author.display_avatar.url
					if isinstance(author, (discord.Member, discord.User)) else
					(
						author.icon.url
						if isinstance(author, discord.Guild) else
						None
					)
				)
			)
		if isinstance(author, (discord.Member, discord.User)):
			embed.set_author(
				name = author.name,
				icon_url = author.display_avatar.url
			)
		elif isinstance(author, discord.Guild):
			embed.set_author(
				name = author.name,
				icon_url = author.icon.url
			)
		if author_name_override:
			embed.set_author(
				name = author_name_override,
				icon_url = author.icon.url
				if isinstance(author, discord.Guild) else
				(
					author.display_avatar.url
					if isinstance(author, (discord.Member, discord.User)) else
					None
				)
			)
		for item in items:
			if item is None:
				continue
			embed.add_field(
				name = item["name"],
				value = item["value"],
				inline = False
			)
		embed.set_footer(
			text = footer_text
			if footer_text else (
				f"ID: {author.id}"
				if author else
				""
			),
			icon_url = footer_icon_url
		)

		await channel.send(embed = embed)

	@staticmethod
	async def getAuditLogEntry(
		action: discord.AuditLogAction,
		/,
		*,
		guild: discord.Guild,
		target: discord.abc.Snowflake | None = None,
		targeting: discord.Role|discord.Member|discord.User|None = None,
		key: AuditLogDiffTypes | None = None,
		lookupAfter: bool = True,
		limit: int = 10
	) -> discord.AuditLogEntry | None:
		await aSleep(0.2) # to let audit log populate
		_missing = object()
		async for entry in guild.audit_logs(limit = limit, action = action):
			if target is not None and (entry.target is None or entry.target.id != target.id):
				continue
			if targeting is not None and not (entry.extra and entry.extra.id == targeting.id):
				continue
			if key is None:
				return entry
			changes = entry.changes.after if lookupAfter else entry.changes.before
			if getattr(changes, str(key), _missing) is not _missing:
				return entry
		return None
	# endregion
	# region AutoMod
	# on_automod_rule_create(rule)
	# on_automod_rule_update(rule)
	# on_automod_rule_delete(rule)
	# on_automod_action(execution)
	# endregion
	# region Channels
	@commands.Cog.listener()
	async def on_guild_channel_delete(self, channel:discord.abc.GuildChannel):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.channel_delete, guild = channel.guild, target = channel)
		await self.generateAuditLog(
			channel.guild.id,
			title = "Channel deleted", color = AuditColor.DELETE, author = channel.guild,
			items = [
				{"name": "Channel ID", "value": channel.id},
				{"name": "Channel Name", "value": channel.name},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
			],
			footer_text = f"ID: {channel.id}"
		)
	@commands.Cog.listener()
	async def on_guild_channel_create(self, channel:discord.abc.GuildChannel):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.channel_create, guild = channel.guild, target = channel)
		await self.generateAuditLog(
			channel.guild.id,
			title = "Channel created", color = AuditColor.CREATE, author = channel.guild,
			items = [
				{"name": "Channel", "value": channel.mention},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
			],
			footer_text = f"ID: {channel.id}"
		)
	@commands.Cog.listener()
	async def on_guild_channel_update(self, before:discord.abc.GuildChannel, after:discord.abc.GuildChannel):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.channel_update, guild = after.guild, target = after)
		if before.name != after.name:
			await self.generateAuditLog(
				before.guild.id,
				title = "Channel renamed", description = after.mention, color = AuditColor.CREATE, author = auditLogEntry.user,
				items = [
					{"name": "Before", "value": before.name},
					{"name": "After", "value": after.name},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				],
				footer_text = auditLogEntry.user.mention
			)
		if before.position != after.position:
			await self.generateAuditLog(
				before.guild.id,
				title = "Channel moved", description = after.mention, color = AuditColor.CREATE, author = auditLogEntry.user,
				items = [
					{"name": "Position before", "value": before.position},
					{"name": "Position after", "value": after.position},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				],
				footer_text = f"ID: {after.id}"
			)
		removed_overwrites: dict[int, set[str]] = {}
		changed_overwrites: dict[int, set[str]] = {}
		added_overwrites: dict[int, set[str]] = {}
		for obj, afterPerms in after.overwrites.items():
			beforePerms = before.overwrites_for(obj)
			if beforePerms == afterPerms:
				continue
			for permission, afterValue in afterPerms:
				beforeValue: bool | None = getattr(beforePerms, permission, None)
				if beforeValue == afterValue:
					continue
				if beforeValue is None and afterValue is not None:
					added_overwrites[obj.id].add(permission)
				elif beforeValue is not None and afterValue is None:
					removed_overwrites[obj.id].add(permission)
				elif beforeValue != afterValue:
					changed_overwrites[obj.id].add(permission)
		for obj, beforePerms in before.overwrites.items():
			afterPerms = after.overwrites_for(obj)
			if afterPerms == beforePerms:
				continue
			for permission, beforeValue in beforePerms:
				afterValue: bool | None = getattr(afterPerms, permission, None)
				if beforeValue == afterValue:
					continue
				elif beforeValue is None and afterValue is not None:
					added_overwrites[obj.id].add(permission)
				elif beforeValue is not None and afterValue is None:
					removed_overwrites[obj.id].add(permission)
				elif beforeValue != afterValue:
					changed_overwrites[obj.id].add(permission)

		for roleid, changed in added_overwrites.items():
			role = after.guild.get_role(roleid)
			if role is None:
				continue

			overwrites = after.overwrites_for(role)
			changes = [{"name": perm.capitalize(), "value": "Yes" if (_ := getattr(overwrites, perm, None)) else ("No" if _ is not None else "Unset")} for perm in changed]

			prev = 0
			for i in range(0, len(changes), 25):
				await self.generateAuditLog(
					before.guild.id,
					title = "Permission overwrite added", description = role.mention, color = AuditColor.CREATE,
					author = auditLogEntry.user,
					items = changes[prev:i],
					footer_text = f"ID: {role.id}"
				)
				prev = i

		for roleid, changed in changed_overwrites.items():
			role = after.guild.get_role(roleid)
			if role is None:
				continue

			overwrites = after.overwrites_for(role)
			changes = [{"name": perm.capitalize(), "value": "Yes" if (_ := getattr(overwrites, perm, None)) else ("No" if _ is not None else "Unset")} for perm in changed]


			prev = 0
			for i in range(0, len(changes), 25):
				await self.generateAuditLog(
					after.guild.id,
					title = "Permission overwrite changed", description = role.mention, color = AuditColor.CREATE,
					author = auditLogEntry.user,
					items = changes,
					footer_text = f"ID: {role.id}"
				)
				prev = i

		for roleid, changed in removed_overwrites.items():
			role = after.guild.get_role(roleid)
			if role is None:
				continue

			overwrites = before.overwrites_for(role)
			changes = [{"name": perm.capitalize(), "value": "Yes" if (_ := getattr(overwrites, perm, None)) else ("No" if _ is not None else "Unset")} for perm in changed]


			prev = 0
			for i in range(0, len(changes), 25):
				await self.generateAuditLog(
					after.guild.id,
					title = "Permission overwrite removed", description = role.mention, color = AuditColor.DELETE,
					author = auditLogEntry.user,
					items = changes,
					footer_text = f"ID: {role.id}"
				)
				prev = i
	# on_guild_channel_pins_update(channel, last_pin)
	# endregion
	# region Guilds
	# on_audit_log_entry_create(self, entry:discord.AuditLogEntry)
	# endregion
	# region Members
	@commands.Cog.listener()
	async def on_member_join(self, member:discord.Member):
		account_age = self._format_account_age(member.created_at)
		await self.generateAuditLog(
			member.guild.id,
			title = "User Joined", author = member, color = AuditColor.CREATE, timestamp = member.joined_at,
			items = [
				{"name":"User", "value": member.mention},
				{"name":"Account age", "value": account_age}
			], author_avatar_thumbnail = True
		)
	@commands.Cog.listener()
	async def on_member_remove(self, member:discord.Member):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.kick, guild = member.guild, target = member)
		await self.generateAuditLog(
			member.guild.id,
			title = f"User {"Kicked" if auditLogEntry and auditLogEntry.user and auditLogEntry.user.id != member.id else "Left"}", author = member, color = AuditColor.DELETE,
			items = [
				{"name": "User", "value": member.mention},
				{"name": "Moderator", "value": auditLogEntry.user.mention} if auditLogEntry and auditLogEntry.user else None
			], author_avatar_thumbnail = True
		)
	@commands.Cog.listener()
	async def on_member_update(self, before:discord.Member, after:discord.Member):
		if before.nick != after.nick:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = after.guild, target = after)
			await self.generateAuditLog(
				before.guild.id,
				description = f"**{after.mention} nickname changed**", author = before, color = AuditColor.MODIFY,
				items = [
					{"name": "Before", "value": before.nick},
					{"name": "After", "value": after.nick},
					{"name": "Moderator", "value": auditLogEntry.user.mention} if auditLogEntry and auditLogEntry.user and auditLogEntry.user.id != after.id else None
				]
			)
		if before.roles != after.roles:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = after.guild, target = after)
			new_roles = [i for i in after.roles if i not in before.roles]
			if new_roles:
				await self.generateAuditLog(
					before.guild.id,
					title = f"Role{"s" if len(new_roles) > 1 else ""} given", description = ", ".join(i.name for i in new_roles), author = after, color = AuditColor.MODIFY,
					items = [
						{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
					]
				)
			rm_roles = [i for i in before.roles if i not in after.roles]
			if rm_roles:
				await self.generateAuditLog(
					before.guild.id,
					title = f"Role{"s" if len(rm_roles) > 1 else ""} removed", description = ", ".join(i.name for i in rm_roles), author = after, color = AuditColor.MODIFY,
					items = [
						{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
					]
				)
		if not before.is_timed_out() and after.is_timed_out():
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = after.guild, target = after, key = AuditLogDiffTypes.TIMED_OUT_UNTIL)
			await self.generateAuditLog(
				before.guild.id,
				description = f"**{before.mention} got timed out**", author = after, color = AuditColor.DELETE,
				items = [
					{"name": "Until", "value": f"{after.timed_out_until.strftime("%Y-%m-%d %H:%M (%Z)")}"},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"},
					{"name": "Reason", "value": auditLogEntry.reason if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		elif before.is_timed_out() and not after.is_timed_out():
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = after.guild, target = after, key = AuditLogDiffTypes.TIMED_OUT_UNTIL)
			await self.generateAuditLog(
				before.guild.id,
				description = f"**{before.mention}'s timeout has been removed**", author = after, color = AuditColor.CREATE,
				items = [{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry else "Unknown"}]
			)
	# on_user_update(before, after)
	@commands.Cog.listener()
	async def on_member_ban(self, guild:discord.Guild, user:discord.User|discord.Member):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.ban, guild = guild, target = user)
		await self.generateAuditLog(
			guild.id,
			title = "User banned", author = guild, color = AuditColor.DELETE, author_avatar_thumbnail = True,
			items = [
				{"name": "User", "value": user.mention},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"},
				{"name": "Reason", "value": auditLogEntry.reason if auditLogEntry else "Unknown"}
			]
		)
	@commands.Cog.listener()
	async def on_member_unban(self, guild:discord.Guild, user:discord.User):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.unban, guild = guild, target = user)
		await self.generateAuditLog(
			guild.id,
			title = "User unbanned", author = guild, color = AuditColor.MODIFY, author_avatar_thumbnail = True,
			items = [
				{"name": "User", "value": user.mention},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
			]
		)
	# endregion
	# region Messages
	@commands.Cog.listener()
	async def on_message_edit(self, before:discord.Message, after:discord.Message):
		if after.author.bot:
			return
		if before.content != after.content:
			await self.generateAuditLog(
				after.guild.id,
				title = "Message edited", description = f"In channel {after.channel.mention}", author = after.author, url = after.jump_url, color = AuditColor.MODIFY,
				items = [
					{"name": "Before", "value": before.content},
					{"name": "After", "value":after.content}
				]
			)
		elif not before.pinned and after.pinned:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.message_pin, guild = after.guild)
			await self.generateAuditLog(
				after.guild.id,
				title = "Message pinned", url = after.jump_url, author = after.author, color = AuditColor.CREATE,
				items = [
					{"name": "Channel", "value": after.channel.mention},
					{"name": "Content", "value": after.content},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		elif before.pinned and not after.pinned:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.message_unpin, guild = after.guild)
			await self.generateAuditLog(
				after.guild.id,
				title = "Message unpinned", url = after.jump_url, author = after.author, color = AuditColor.DELETE,
				items = [
					{"name": "Channel", "value": after.channel.mention},
					{"name": "Content", "value": after.content},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
	@commands.Cog.listener()
	async def on_message_delete(self, message:discord.Message):
		if message.author.bot or isinstance(message.channel, discord.DMChannel):
			return
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.message_delete, guild = message.guild)
		await self.generateAuditLog(
			message.guild.id,
			title = "Message deleted", author = message.author, color = AuditColor.DELETE,
			items = [
				{"name": "Sent by", "value": message.author.mention},
				{"name": "Channel", "value": message.channel.mention},
				{"name": "Content", "value": message.content},
				{"name": "Deleted by", "value": auditLogEntry.user.mention} if auditLogEntry and auditLogEntry.user and auditLogEntry.user.id != message.author.id else None
			]
		)
	# on_bulk_message_delete(messages)
	# endregion
	# region Roles
	@commands.Cog.listener()
	async def on_guild_role_create(self, role:discord.Role):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.role_create, guild = role.guild)
		await self.generateAuditLog(
			role.guild.id,
			title = "Role created", color = AuditColor.CREATE, author = role.guild,
			items = [
				{"name": "Role", "value": role.mention},
				{"name": "Color", "value": f"#{role._colour:06X}"},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
			]
		)
	@commands.Cog.listener()
	async def on_guild_role_delete(self, role:discord.Role):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.role_delete, guild = role.guild)
		await self.generateAuditLog(
			role.guild.id,
			title = "Role deleted", footer_text = f"ID: {role.id}", color = AuditColor.DELETE, author = role.guild,
			items = [
				{"name": "Role ID", "value": role.id},
				{"name": "Role Name", "value": role.name},
				{"name": "Permissions bit array", "value": f"0x{role.permissions.value:014X}"},
				{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
			]
		)
	@commands.Cog.listener()
	async def on_guild_role_update(self, before:discord.Role, after:discord.Role):
		auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.role_update, guild = after.guild)
		if before.color != after.color:
			await self.generateAuditLog(
				after.guild.id,
				title = "Role changed", color = AuditColor.MODIFY, author = before.guild,
				items = [
					{"name": "Before", "value": f"#{before._colour:06X}"},
					{"name": "After", "value": f"#{after._colour:06X}"},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		if before.name != after.name:
			await self.generateAuditLog(
				after.guild.id,
				title = "Role renamed", color = AuditColor.MODIFY, author = before.guild,
				items = [
					{"name": "Before", "value": before.name},
					{"name": "After", "value": after.name},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
	# endregion
	# region Scheduled event
	@commands.Cog.listener()
	async def on_scheduled_event_create(self, event:discord.ScheduledEvent):
		await self.generateAuditLog(
			event.guild_id,
			title = "Scheduled event created", url = event.url, color = AuditColor.CREATE, author = event.creator,
			items = [
				{"name":"Title", "value":event.name},
				{"name":"Description", "value":event.description} if event.description else None,
				{"name":"Duration", "value": f"{event.start_time.strftime("%Y-%m-%dT%H:%M")} - {event.end_time.strftime("%Y-%m-%dT%H:%M") if event.end_time else "Undefined"}"},
				{"name":"Location", "value": event.location} if event.location else None,
				{"name":"Channel", "value": event.channel.mention} if event.channel else None,
				{"name": "Cover image", "value": event._cover_image} if event._cover_image else None
			]
		)
	# on_scheduled_event_update(before, after)
	@commands.Cog.listener()
	async def on_scheduled_event_delete(self, event:discord.ScheduledEvent):
		await self.generateAuditLog(
			event.guild_id,
			title = "Scheduled event deleted", url = event.url, color = AuditColor.DELETE, author = event.creator,
			items = [
				{"name":"Title", "value":event.name},
				{"name":"Description", "value":event.description} if event.description else None,
				{"name":"Duration", "value": f"{event.start_time.strftime("%Y-%m-%dT%H:%M")} - {event.end_time.strftime("%Y-%m-%dT%H:%M") if event.end_time else "Undefined"}"},
				{"name":"Location", "value": event.location} if event.location else None,
				{"name":"Channel", "value": event.channel.mention} if event.channel else None,
				{"name": "Cover image", "value": event._cover_image} if event._cover_image else None
			]
		)
	# endregion
	# region Threads
	# on_thread_create(thread)
	# on_thread_join(thread)
	# on_thread_update(before, after)
	# on_thread_remove(thread)
	# on_thread_delete(thread)
	# endregion
	# region Voice
	@commands.Cog.listener()
	async def on_voice_state_update(self, member:discord.Member, before:discord.VoiceState, after:discord.VoiceState):
		if before.channel is not None and after.channel is None:
			await self.generateAuditLog(
				before.channel.guild.id,
				description = f"{member.mention} left voice channel {before.channel.mention}", color = AuditColor.DELETE, author = member
			)
		elif before.channel is None and after.channel is not None:
			await self.generateAuditLog(
				after.channel.guild.id,
				description = f"{member.mention} joined voice channel {after.channel.mention}", color = AuditColor.CREATE, author = member
			)
		elif before.channel is not None and after.channel is not None and before.channel.id != after.channel.id:
			await self.generateAuditLog(
				before.channel.guild.id,
				description = f"{member.mention} switched voice channels {before.channel.mention} -> {after.channel.mention}", color = AuditColor.MODIFY, author = member
			)
		if not before.deaf and (after.deaf and not after.self_deaf):
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = member.guild, target = member, key = AuditLogDiffTypes.DEAF)
			await self.generateAuditLog(
				before.channel.guild.id,
				title = "User server deafened", color = AuditColor.MODIFY, author = member,
				items = [
					{"name": "User", "value": member.mention},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		elif (before.deaf and not before.self_deaf) and not after.deaf:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = member.guild, target = member, key = AuditLogDiffTypes.DEAF, lookupAfter = False)
			await self.generateAuditLog(
				before.channel.guild.id,
				title = "User server undeafened", color = AuditColor.MODIFY, author = member,
				items = [
					{"name": "User", "value": member.mention},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		if not before.mute and (after.mute and not after.self_mute):
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = member.guild, target = member, key = AuditLogDiffTypes.MUTE)
			await self.generateAuditLog(
				before.channel.guild.id,
				title = "User server muted", color = AuditColor.MODIFY, author = member,
				items = [
					{"name": "User", "value": member.mention},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
		elif (before.mute and not before.self_mute) and not after.mute:
			auditLogEntry = await self.getAuditLogEntry(discord.AuditLogAction.member_update, guild = member.guild, target = member, key = AuditLogDiffTypes.MUTE, lookupAfter = False)
			await self.generateAuditLog(
				before.channel.guild.id,
				title = "User server unmuted", color = AuditColor.MODIFY, author = member,
				items = [
					{"name": "User", "value": member.mention},
					{"name": "Moderator", "value": auditLogEntry.user.mention if auditLogEntry and auditLogEntry.user else "Unknown"}
				]
			)
	# endregion
async def setup(bot: Client._Bot):
	await bot.add_cog(auditLogCog())
