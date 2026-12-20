import unittest
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

from modules.peck_sqb import _describe_day, get_sqb_brackets
from utils.sqb import parse_sqb_season


class SquadronBattleScheduleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.season = tuple(parse_sqb_season("""
            <title>Season Schedule for Squadron Battles (01.11 - 31.12.2026)</title>
            <div class="post"><p>
            2 week мах BR 12.0 (09.11 — 15.11)<br>
            3 week мах BR 10.7 (16.11 — 22.11)
            </p></div>
        """))

    def test_score_posts_run_thirty_minutes_after_each_session(self):
        from cogs.tasks import Tasks
        from utils.time import sqb_brackets

        self.assertEqual(Tasks.sqb_post.time, [end.replace(minute=30, tzinfo=UTC) for _, end in sqb_brackets])

    def test_active_and_next_windows_can_have_different_caps_on_the_same_local_day(self):
        now = datetime(2026, 11, 15, 18, tzinfo=UTC)
        data = _describe_day(now, timezone(timedelta(hours=9)), self.season)

        self.assertEqual(data["on_date"], "2026-11-16")
        self.assertIsNone(data["max_br"])
        self.assertEqual(data["active_window"]["max_br"], 12.0)
        self.assertEqual(data["next_window"]["max_br"], 10.7)

    def test_days_cap_stays_available_after_the_last_window_closes(self):
        data = _describe_day(datetime(2026, 11, 15, 22, tzinfo=UTC), UTC, self.season)

        self.assertIsNone(data["active_window"])
        self.assertEqual(data["max_br"], 12.0)
        self.assertEqual(data["next_window"]["max_br"], 10.7)

    async def test_weekly_change_is_distinct_from_the_next_session(self):
        now = datetime(2026, 11, 10, 9, tzinfo=UTC)
        with (
            patch("modules.peck_sqb._get_season", return_value=self.season[::-1]),
            patch("modules.peck_sqb.datetime", wraps=datetime) as clock,
        ):
            clock.now.return_value = now
            schedule = await get_sqb_brackets()
            current, following = schedule["brackets"]
            self.assertEqual((current["status"], current["max_br"]), ("current", 12.0))
            self.assertEqual((following["status"], following["max_br"]), ("next", 10.7))
            self.assertEqual(following["first_date_utc"], "2026-11-16")
            self.assertEqual(following["discord_start"], f"<t:{int(self.season[1].start.timestamp())}:F>")
            self.assertEqual(_describe_day(now, UTC, self.season)["next_window"]["max_br"], 12.0)
            clock.now.return_value = self.season[0].end
            self.assertEqual([row["status"] for row in (await get_sqb_brackets())["brackets"]], ["ended", "next"])
            clock.now.return_value = self.season[-1].end
            self.assertEqual([row["status"] for row in (await get_sqb_brackets())["brackets"]], ["ended", "ended"])

    async def test_missing_or_overlapping_season_is_unavailable(self):
        for season in ((), self.season * 2):
            with patch("modules.peck_sqb._get_season", return_value=season):
                result = await get_sqb_brackets()
                self.assertEqual(result["status"], "unavailable")
                self.assertNotIn("brackets", result)
