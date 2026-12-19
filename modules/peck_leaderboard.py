"""Read PECK's public Squadron Battles rank and member ratings."""

import asyncio
import logging
from threading import Event
from time import monotonic

import aiohttp

from utils.squadron import PECK_SQUADRON_NAME, SQB_RANK_SOURCE_URL, squadron_member_rows, squadron_url
from utils import wt

_SOURCE = squadron_url(PECK_SQUADRON_NAME)
_TIMEOUT = aiohttp.ClientTimeout(total=7, connect=4)
_MAX_BODY = 1024 * 1024
_RANK_WAIT = 12
_RANK_TTL = 120
_RANK_FAILURE_TTL = 30
_rank_refresh: asyncio.Task[dict] | None = None
_rank_expires = 0.0
logger = logging.getLogger(__name__)


async def _refresh_sqb_rank() -> dict:
	global _rank_expires
	stop_event = Event()
	try:
		data = await asyncio.to_thread(wt.SQBData.fetch_data, stop_event=stop_event)
		if data is None:
			result = {"status": "not_found", "source_url": SQB_RANK_SOURCE_URL}
		else:
			result = {
				"status": "ok",
				"rank": data.pos + 1,
				"rating": data.astat.dr_era5,
				"source_url": SQB_RANK_SOURCE_URL,
			}
	except asyncio.CancelledError:
		stop_event.set()
		raise
	except wt.SQBLookupError as error:
		logger.warning("Could not refresh the PECK squadron ranking: %s", error)
	except Exception:
		logger.exception("Unexpected error refreshing the PECK squadron ranking")
	else:
		_rank_expires = monotonic() + _RANK_TTL
		return result
	_rank_expires = monotonic() + _RANK_FAILURE_TTL
	return {"status": "unavailable", "source_url": SQB_RANK_SOURCE_URL}


async def get_sqb_rank() -> dict:
	global _rank_refresh
	if _rank_refresh is None or (
		_rank_refresh.done() and (_rank_refresh.cancelled() or monotonic() >= _rank_expires)
	):
		_rank_refresh = asyncio.create_task(_refresh_sqb_rank())
	# Concurrent requests share one search. A slow upstream can finish refreshing
	# the cache after one request has reached its response deadline.
	try:
		return await asyncio.wait_for(asyncio.shield(_rank_refresh), timeout=_RANK_WAIT)
	except TimeoutError:
		return {"status": "unavailable", "source_url": SQB_RANK_SOURCE_URL}


async def stop_sqb_rank_refresh() -> None:
	refresh = _rank_refresh
	if refresh is not None and not refresh.done():
		refresh.cancel()
		await asyncio.gather(refresh, return_exceptions=True)


async def get_sqb_leaderboard(limit: int) -> dict:
	if type(limit) is not int or not 1 <= limit <= 10:
		return {"status": "invalid_query"}

	try:
		async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
			async with session.get(_SOURCE, allow_redirects=False) as response:
				if response.status != 200:
					return {"status": "unavailable"}
				body = bytearray()
				async for chunk in response.content.iter_chunked(16 * 1024):
					if len(body) + len(chunk) > _MAX_BODY:
						return {"status": "unavailable"}
					body.extend(chunk)
		with_ratings = []
		for row in await asyncio.to_thread(squadron_member_rows, body.decode("utf-8")):
			name, rating = row[1], int(row[2])
			if 0 < len(name) <= 100 and rating > 0:
				with_ratings.append({"name": name, "sqb_rating": rating})
	except (aiohttp.ClientError, TimeoutError, ValueError):
		return {"status": "unavailable"}

	with_ratings.sort(key=lambda member: member["sqb_rating"], reverse=True)
	return {"status": "ok", "members": with_ratings[:limit], "source_url": _SOURCE}
