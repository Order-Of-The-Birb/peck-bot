"""Recognize straightforward War Thunder questions and render verified data for Discord."""

import re
from dataclasses import dataclass

from discord.utils import escape_markdown

from utils.squadron import (
    PECK_SQUADRON_NAME,
    SQB_RANK_SEARCH_LIMIT,
    SQB_RANK_SOURCE_URL,
    squadron_url,
)

LOOKUP_ERROR = "I couldn’t complete that War Thunder lookup right now. Try again later."

_SQB = r"(?:realistic\s+)?(?:sqb|squadron battles)"
_SQB_QUESTIONS = (
    re.compile(_SQB, re.IGNORECASE),
    re.compile(
        rf"(?:what (?:br|battle rating|tier|br cap) is (?:the )?{_SQB}"
        rf"|what(?:'s| is) (?:the )?(?:current )?{_SQB} (?:br|battle rating|tier|br cap)"
        rf"|what {_SQB} (?:br|battle rating|tier|br cap) is)"
        r"(?: at)?(?: (?:currently|right now|today))?(?: at)?",
        re.IGNORECASE,
    ),
    re.compile(rf"when does (?:the next )?{_SQB} start(?: (?:today|in my local time))?", re.IGNORECASE),
)
_SQB_TIMING = re.compile(rf"when does (?:it|{_SQB}) start(?: in my local time)?", re.IGNORECASE)
_MODE = r"(?:arcade|realistic|simulator)(?: battles)?|ab|rb|sb"
_VEHICLE_QUESTION = re.compile(
    r"(?:what(?:'s| is) (?:the )?(?:br|battle rating) (?:of|for)|what (?:br|battle rating) is) "
    r"(?:the )?(?P<vehicle>.+)", re.IGNORECASE,
)
_MODE_SUFFIX = re.compile(rf" in (?P<mode>{_MODE})$", re.IGNORECASE)
_NEEDS_CONTEXT = re.compile(
    rf"\b(?:and|or|vs|versus|compared|compare|than|also|{_SQB}|that|this|those|these|them|both)\b"
    r"|^it(?:$|\s+(?!\d))|\bone$|[?,;&]",
    re.IGNORECASE,
)
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "1st", "2nd", "3rd", "4th", "5th")
_SELECTION = re.compile(
    rf"(?:the )?(?P<choice>{'|'.join(_ORDINALS)}|#?[1-5]|premium|last)(?: one)?(?: in (?P<mode>{_MODE}))?",
    re.IGNORECASE,
)
_CHANGE_MODE = re.compile(
    rf"(?:(?:and|what about|how about|what br is (?:it|that)) )?(?:in )?(?P<mode>{_MODE})", re.IGNORECASE,
)
_SCHEDULE_TIME = re.compile(r"<t:\d{1,12}:F>")
_RATING = re.compile(r"\d{1,2}(?:\.\d)?")
_PECK = r"(?:our squadron|peck(?: squadron)?|order of the birb)"
_PECK_SUBJECT = rf"(?:we|{_PECK})"
_LEADERBOARD = r"(?:the )?(?:war ?thunder(?:'s)? )?(?:(?:overall|global|realistic) )*(?:(?:sqb|squadron battles|squadron) )?leaderboard"
_RANK_QUESTIONS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    (rf"what(?:'s| is) (?:the )?(?:current )?{_PECK}(?:'s)? (?:overall )?"
     r"(?:(?:sqb|squadron battles|(?:squadron )?leaderboard) )?(?:rank|position|placement)"),
    rf"what(?:'s| is) (?:the )?(?:current )?(?:rank|position|placement) (?:of|for) {_PECK}(?: on {_LEADERBOARD})?",
    rf"where (?:is|are|do|does) {_PECK_SUBJECT}(?: (?:rank(?:ed)?|placed|stand))? (?:on|in) {_LEADERBOARD}",
    rf"(?:i want to know )?on {_LEADERBOARD}(?: (?:on|in) war ?thunder)?, where {_PECK_SUBJECT} (?:is|are) (?:ranked|placed)",
))
_TOP_MEMBERS = re.compile(
    rf"(?:(?:show|give)(?: me)? |who (?:has|are) )?(?:the )?"
    rf"(?:(?P<squadron>our|{_PECK}(?:'s)?) )?top(?: (?P<limit>10|[1-9]))? "
    rf"(?:(?P<category>peck|sqb|squadron battles|member) )?(?:players|members|ratings)"
    rf"(?: (?:in|of|for) (?P<within>{_PECK}))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Lookup:
    tool: str
    vehicle: str | None = None
    mode: str | None = None
    limit: int | None = None


@dataclass(frozen=True)
class VehicleChoice:
    identifier: str
    mode: str | None
    premium: bool


@dataclass(frozen=True)
class LookupReply:
    text: str
    # Keep verified vehicle IDs in the order shown, so a selection can go straight to the Wiki.
    vehicles: tuple[VehicleChoice, ...] = ()


def _mode(value: str) -> str:
    return {"arcade": "AB", "realistic": "RB", "simulator": "SB"}.get(value.lower().split()[0], value.upper())


def match_vehicle_followup(prompt: str, vehicles: tuple[VehicleChoice, ...]) -> Lookup | None:
    question = " ".join(prompt.lower().replace("’", "'").split()).rstrip("?.!")
    # A bare "SB" can also mean squadron battles. Leave it for clarification.
    if question == "sb":
        return None
    if len(vehicles) == 1 and (match := _CHANGE_MODE.fullmatch(question)):
        return Lookup("get_vehicle_br", vehicles[0].identifier, _mode(match["mode"]))
    if vehicle_question := _VEHICLE_QUESTION.fullmatch(question):
        question = vehicle_question["vehicle"]
    if len(vehicles) > 1 and (match := _SELECTION.fullmatch(question)):
        choice = match["choice"].lstrip("#")
        if choice == "premium":
            matches = [vehicle for vehicle in vehicles if vehicle.premium]
            if len(matches) != 1:
                return None
            selected = matches[0]
        elif choice == "last":
            selected = vehicles[-1]
        else:
            index = int(choice[0]) - 1 if choice[0].isdigit() else _ORDINALS.index(choice)
            if index >= len(vehicles):
                return None
            selected = vehicles[index]
        return Lookup("get_vehicle_br", selected.identifier, _mode(match["mode"]) if match["mode"] else selected.mode)
    return None


def match_lookup(prompt: str) -> Lookup | None:
    question = " ".join(prompt.replace("’", "'").split()).rstrip("?.!")
    if any(pattern.fullmatch(question) for pattern in _RANK_QUESTIONS):
        return Lookup("get_sqb_rank")
    members = _TOP_MEMBERS.fullmatch(question)
    if members and (members["squadron"] or members["within"] or (members["category"] or "").lower() == "peck"):
        return Lookup("get_sqb_leaderboard", limit=int(members["limit"]) if members["limit"] else None)
    first, _, rest = question.partition("?")
    if any(pattern.fullmatch(first) for pattern in _SQB_QUESTIONS) and (
        not rest or _SQB_TIMING.fullmatch(rest.strip())
    ):
        return Lookup("get_sqb_today")

    if match := _VEHICLE_QUESTION.fullmatch(question):
        vehicle = match["vehicle"]
        if _NEEDS_CONTEXT.search(vehicle) or _SELECTION.fullmatch(vehicle):
            return None
        mode_match = _MODE_SUFFIX.search(vehicle)
        mode = None
        if mode_match:
            mode = _mode(mode_match["mode"])
            vehicle = vehicle[:mode_match.start()]
        if 2 <= len(vehicle) <= 80:
            return Lookup("get_vehicle_br", vehicle, mode)
    return None


def _rating(value: object) -> str | None:
    value = str(value)
    return value if _RATING.fullmatch(value) else None


def _window(result: dict, key: str) -> dict:
    value = result.get(key)
    return value if isinstance(value, dict) else {}


def _timestamp(window: dict, key: str) -> str | None:
    stamp = window.get(key)
    return stamp if isinstance(stamp, str) and _SCHEDULE_TIME.fullmatch(stamp) else None


def _format_sqb(result: dict) -> str:
    if result.get("status") == "invalid_timezone":
        return "Use a timezone such as `Europe/Zurich` or `UTC+01:00`."
    active = _window(result, "active_window")
    upcoming = _window(result, "next_window")
    cap = _rating(active.get("max_br") if active else result.get("max_br"))
    next_cap = _rating(upcoming.get("max_br"))
    started = _timestamp(active, "discord_start")
    ends = _timestamp(active, "discord_end")
    next_start = _timestamp(upcoming, "discord_start")

    if cap:
        scope = "The current" if active else "Today’s"
        text = f"{scope} Squadron Battles BR cap is **{cap}**."
    elif not active and next_cap and next_start:
        text = "Squadron Battles is closed right now."
    else:
        text = "I couldn’t verify the Squadron Battles BR cap from War Thunder."
    if started and ends:
        text += f" The active window started {started} and ends {ends}."
    if not active and cap and next_start:
        text += " The queue is closed right now."
    if next_start:
        text += f" The next window starts {next_start}"
        text += f" (BR **{next_cap}**)." if next_cap and next_cap != cap else "."
    return text


def _format_sqb_rank(result: dict) -> str:
    status = result.get("status")
    if status == "ok":
        rank, rating = result["rank"], result["rating"]
        text = f"PECK is **#{rank:,}** in Realistic Squadron Battles with **{rating:,}** rating points."
    elif status == "not_found":
        text = f"PECK didn’t appear in the first {SQB_RANK_SEARCH_LIMIT:,} places in Realistic Squadron Battles."
    else:
        text = "I couldn’t verify PECK’s Realistic Squadron Battles rank right now. Try again in a moment."
    return f"{text}\n[War Thunder squadron leaderboard](<{SQB_RANK_SOURCE_URL}>)"


def _format_sqb_members(result: dict) -> str:
    if result.get("status") != "ok":
        return "I couldn’t look up PECK’s Squadron Battles member ratings right now. Try again later."
    members = result["members"]
    if not members:
        return "War Thunder doesn’t list any rated Squadron Battles players for PECK right now."
    lines = ["**PECK’s Squadron Battles member ratings**"]
    for position, member in enumerate(members, 1):
        name = escape_markdown(member["name"], ignore_links=False)
        lines.append(f"{position}. {name} — {member['sqb_rating']:,}")
    lines.append(f"[War Thunder squadron profile](<{squadron_url(PECK_SQUADRON_NAME)}>)")
    return "\n".join(lines)


def _format_vehicle(result: dict, mode: str | None) -> str:
    status = result.get("status")
    if status == "ambiguous":
        candidates = result.get("candidates", ())[:5]
        names = []
        for candidate in candidates:
            name = escape_markdown(candidate["vehicle"])
            if description := candidate.get("description"):
                name += f" ({escape_markdown(description)})"
            names.append(name)
        if not names:
            return "Which vehicle did you mean?"
        choices = "\n".join(f"{i}. {name}" for i, name in enumerate(names, 1))
        return f"Which vehicle did you mean? Reply with a number.\n{choices}"
    if status == "not_found":
        return "I couldn’t find that vehicle in the War Thunder Wiki. Try its full in-game name."
    if status != "ok":
        return "I couldn’t look up that vehicle’s BR on the War Thunder Wiki right now. Try again later."
    vehicle = escape_markdown(result["vehicle"])
    ratings = result["battle_ratings"]
    lines = []
    for battle_type, label_name in (
        ("air", "Air"), ("ground", "Ground"), ("naval", "Naval"),
        ("helicopter", "Helicopter"), ("standard", "BR"),
    ):
        battle_ratings = ratings.get(battle_type, {})
        entries = [f"{label} **{value}**" for label in ("AB", "RB", "SB") if (mode is None or mode == label)
                   and (value := _rating(battle_ratings.get(label))) is not None]
        if entries:
            lines.append(f"{label_name}: {' · '.join(entries)}")
    if not lines:
        return f"The War Thunder Wiki doesn’t list a {mode or 'battle'} rating for **{vehicle}**."
    source = result.get("source_url")
    if isinstance(source, str) and re.fullmatch(r"https://wiki\.warthunder\.com/unit/[a-zA-Z0-9_-]+", source):
        lines.append(f"[War Thunder Wiki](<{source}>)")
    return f"**{vehicle}**\n" + "\n".join(lines)


def format_lookup(lookup: Lookup, result: dict) -> str:
    if result.get("status") == "lookup_failed":
        return LOOKUP_ERROR
    if lookup.tool == "get_sqb_today":
        return _format_sqb(result)
    if lookup.tool == "get_sqb_rank":
        return _format_sqb_rank(result)
    if lookup.tool == "get_sqb_leaderboard":
        return _format_sqb_members(result)
    return _format_vehicle(result, lookup.mode)


def lookup_reply(lookup: Lookup, result: dict) -> LookupReply:
    text = format_lookup(lookup, result)
    if lookup.tool != "get_vehicle_br" or result.get("status") not in ("ok", "ambiguous"):
        return LookupReply(text)
    rows = result["candidates"][:5] if result["status"] == "ambiguous" else [result]
    vehicles = tuple(VehicleChoice(
        row.get("vehicle_id") or row["vehicle"], lookup.mode, row.get("premium", False),
    ) for row in rows)
    return LookupReply(text, vehicles)
