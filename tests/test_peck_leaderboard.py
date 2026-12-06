import asyncio
from contextlib import nullcontext
import json
import unittest
from unittest.mock import MagicMock, patch

from modules import peck_leaderboard
from utils.wt import SQBData, SQBLookupError


class SquadronRankSourceTests(unittest.TestCase):
    def setUp(self):
        self.squadron = {"_id": 1061551, "pos": 0, "tag": "PECK", "name": "Order Of The Birb", "astat": {}}

    def fetch(self):
        response = MagicMock(status_code=200, ok=True)
        response.text = json.dumps({"status": "ok", "data": [self.squadron]})
        with (
            patch("utils.wt.SQB_RANK_SEARCH_LIMIT", 20),
            patch("utils.wt.requests.get", return_value=nullcontext(response)),
        ):
            return SQBData.fetch_data()

    def test_missing_rating_is_unavailable(self):
        with self.assertRaises(SQBLookupError):
            self.fetch()

    def test_zero_rating_is_valid_when_published(self):
        self.squadron["astat"]["dr_era5_hist"] = 0

        self.assertEqual(self.fetch().astat.dr_era5, 0)

    def test_invalid_position_is_unavailable(self):
        self.squadron["pos"] = -1
        self.squadron["astat"]["dr_era5_hist"] = 500

        with self.assertRaises(SQBLookupError):
            self.fetch()


class SquadronRankTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(peck_leaderboard, "_rank_refresh", None))
        self.enterContext(patch.object(peck_leaderboard, "_rank_expires", 0.0))
        self.data = SQBData({"pos": 41, "astat": {"dr_era5_hist": 12345}}, page_num=3)

    async def test_reports_one_based_rank_and_reuses_one_search(self):
        with patch.object(SQBData, "fetch_data", return_value=self.data) as fetch:
            result, other = await asyncio.gather(
                peck_leaderboard.get_sqb_rank(), peck_leaderboard.get_sqb_rank()
            )
            cached = await peck_leaderboard.get_sqb_rank()

        self.assertEqual(result, {
            "status": "ok",
            "rank": 42,
            "rating": 12345,
            "source_url": "https://warthunder.com/en/community/clansleaderboard/page/1/?type=hist",
        })
        self.assertEqual(other, result)
        self.assertEqual(cached, result)
        fetch.assert_called_once_with()

    async def test_complete_miss_has_distinct_status(self):
        with patch.object(SQBData, "fetch_data", return_value=None):
            result = await peck_leaderboard.get_sqb_rank()

        self.assertEqual(result["status"], "not_found")
        self.assertNotIn("rank", result)

    async def test_upstream_failure_is_cached_briefly_then_retried(self):
        with (
            patch.object(SQBData, "fetch_data", side_effect=[SQBLookupError("Failed page"), self.data]) as fetch,
            patch.object(peck_leaderboard, "monotonic", return_value=100.0) as clock,
            self.assertLogs(peck_leaderboard.logger, "WARNING"),
        ):
            unavailable = await peck_leaderboard.get_sqb_rank()
            self.assertEqual(unavailable["status"], "unavailable")
            self.assertNotIn("rank", unavailable)
            clock.return_value = 129.0
            self.assertEqual(await peck_leaderboard.get_sqb_rank(), unavailable)
            clock.return_value = 131.0
            self.assertEqual((await peck_leaderboard.get_sqb_rank())["rank"], 42)

        self.assertEqual(fetch.call_count, 2)

    async def test_waiter_timeout_preserves_the_running_search(self):
        release = asyncio.Event()

        async def fetch_in_thread(_fetch):
            await release.wait()
            return self.data

        with patch.object(peck_leaderboard.asyncio, "to_thread", side_effect=fetch_in_thread) as fetch:
            with patch.object(peck_leaderboard, "_RANK_WAIT", 0.01):
                result = await peck_leaderboard.get_sqb_rank()
            self.assertEqual(result["status"], "unavailable")

            release.set()
            self.assertEqual((await peck_leaderboard.get_sqb_rank())["rank"], 42)
            fetch.assert_awaited_once_with(SQBData.fetch_data)
