from asyncio import sleep
from collections.abc import AsyncGenerator
from logging import getLogger
from os import getenv
from typing import Any, NoReturn

from aiohttp import ClientResponseError, ClientSession

from utils import network
from utils.models.thunderapi.clan import (
	ApplicantModel,
	ClanLeaderboardModel,
	ClanModel,
	ClanSearchModel,
	CurrentSQBBracket,
	SQBTimeBracket,
)
from utils.models.thunderapi.generic import NewsModel, Replay
from utils.models.thunderapi.market import ItemModel, OrderHistoryModel, OrdersModel
from utils.models.thunderapi.units import LocalizationModel
from utils.models.thunderapi.user import GetModel, TerseModel

_logger = getLogger(__name__)

_api_url: str = getenv("thunderapi_url", "http://127.0.0.1:8008/")


async def news_ws() -> AsyncGenerator[NewsModel, NoReturn]:
	while True:
		try: # On failure, restart
			async with ClientSession(_api_url) as session, session.ws_connect("/v1/news_ws") as ws:
				while True:
					yield NewsModel.model_validate(await ws.receive_json())
		except Exception:
			_logger.exception("An exception occured during news websocket runtime")
			await sleep(3)

class replay:
	@staticmethod
	async def get(replay_id:str|int) -> Replay.ReplayModel:
		if isinstance(replay_id, str):
			replay_id = int(replay_id, 16)
		data = await _get_json(f"/v1/replay/{replay_id:016X}")
		return Replay.ReplayModel.model_validate(data)
	@staticmethod
	async def meta(replay_id:str|int) -> Replay.MatchModel:
		if isinstance(replay_id, str):
			replay_id = int(replay_id, 16)
		data = await _get_json(f"/v1/replay/{replay_id:016X}/match")
		return Replay.MatchModel.model_validate(data)
	@staticmethod
	async def results(replay_id:str|int) -> Replay.ResultsModel:
		if isinstance(replay_id, str):
			replay_id = int(replay_id, 16)
		data = await _get_json(f"/v1/replay/{replay_id:016X}/teams")
		return Replay.ResultsModel.model_validate(data)

class user:
	@staticmethod
	async def get(userid:int) -> GetModel:
		return GetModel.model_validate(await _get_json(f"/v1/users/{userid}/meta"))
	@staticmethod
	async def src(username:str) -> dict[str, TerseModel]:
		data = await _get_json(f"/v1/users/search/{username}")
		for k, v in dict(data).items():
			data[k] = TerseModel.model_validate(v)
		return data
	@staticmethod
	async def terse(*userids:int) -> dict[str, TerseModel]:
		data = await _get_json("/v1/users/terse", params = [("id", uid) for uid in userids])
		for k, v in dict(data).items():
			data[k] = TerseModel.model_validate(v)
		return data
class clan:
	@staticmethod
	async def search(src: str, page: int = 0) -> list[ClanSearchModel]:
		data = await _get_json("/v1/clans/search", params = {"clanName": src, "clanTag": src, "page": page})
		return tuple(ClanSearchModel.model_validate(item) for item in data)
	@staticmethod
	async def clanLeaderboard(limit:int = 20, page: int = 0) -> list[ClanLeaderboardModel]:
		data = await _get_json("/v1/clans/leaderboard", params = {"limit": limit, "page": page})
		return tuple(ClanLeaderboardModel.model_validate(item) for item in data)
	@staticmethod
	async def leaderboardPos(clan:int) -> ClanLeaderboardModel:
		return ClanLeaderboardModel.model_validate(await _get_json(f"/v1/clans/leaderboard/{clan}"))
	@staticmethod
	async def get(clan:int) -> ClanModel:
		return ClanModel.model_validate(await _get_json(f"/v1/clans/{clan}"))
	@staticmethod
	async def applicants(clan:int) -> list[ApplicantModel]:
		return tuple([ApplicantModel.model_validate(i) for i in await _get_json(f"/v1/clans/applicants/{clan}/")])
	@staticmethod
	async def sqb_brackets() -> tuple[SQBTimeBracket, ...]:
		return tuple([SQBTimeBracket.model_validate(i) for i in await _get_json("/v1/clans/sqb")])
	@staticmethod
	async def current_bracket() -> CurrentSQBBracket | None:
		try:
			data = await _get_json("/v1/clans/sqb/current")
		except ClientResponseError as error:
			if error.status == 404:
				return None
			raise
		return CurrentSQBBracket.model_validate(data) if data is not None else None
class market:
	@staticmethod
	async def get(item_hash:str) -> ItemModel:
		return ItemModel.model_validate(await _get_json(f"/v1/market/{item_hash}"))
	@staticmethod
	async def src(name: str | None = None) -> tuple[ItemModel]:
		data = await _get_json("/v1/market/search", params = {"name": name} if name is not None else {})
		return tuple(ItemModel.model_validate(item) for item in data)
	@staticmethod
	async def orders(item_hash: str) -> OrdersModel:
		return OrdersModel.model_validate(await _get_json(f"/v1/market/{item_hash}/orders"))
	@staticmethod
	async def orders_history(item_hash:str) -> OrderHistoryModel:
		return OrderHistoryModel.model_validate(await _get_json(f"/v1/market/{item_hash}/history"))
class units:
	@staticmethod
	async def get_loc(vehicle: str) -> LocalizationModel:
		return LocalizationModel.model_validate(await _get_json(f"/v1/units/{vehicle}/localization"))

#region Helpers
async def _get_json(path: str, **kwargs) -> Any:
	try:
		return await _fetch_json(path, **kwargs)
	except ClientResponseError as e:
		if e.status != 401:
			raise
	return await _fetch_json(path, **kwargs)

async def _fetch_json(path: str, **kwargs) -> Any:
	async with network.get(
		_create_url(path),
		**kwargs
	) as r:
		return await r.json()

def _create_url(path: str) -> str:
	return f"{_api_url.strip().removesuffix("/")}/{path.strip().removeprefix("/")}"
#endregion

if __name__ == '__main__':
	import asyncio
	async def main():
		await network.start()


		await network.close()
	loop = asyncio.new_event_loop()
	result = loop.run_until_complete(main())
