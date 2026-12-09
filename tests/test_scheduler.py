import random
import unittest
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import scheduler


class TestScheduler(unittest.TestCase):
    def test_three_slots_in_window_with_gaps(self):
        tz = ZoneInfo("Europe/Moscow")
        rng = random.Random(42)
        for i in range(50):
            day = date(2026, 1, 1) + timedelta(days=i)
            slots = scheduler.generate_daily_slots(day, tz, rng)
            self.assertEqual(len(slots), 3)
            self.assertTrue(all(s.date() == day for s in slots))

            minutes = [s.hour * 60 + s.minute for s in slots]
            self.assertEqual(minutes, sorted(minutes))
            self.assertGreaterEqual(minutes[0], scheduler.WINDOW_START_MIN)
            self.assertLessEqual(minutes[2], scheduler.WINDOW_END_MIN)
            self.assertGreaterEqual(minutes[1] - minutes[0], scheduler.MIN_GAP_MIN)
            self.assertGreaterEqual(minutes[2] - minutes[1], scheduler.MIN_GAP_MIN)

    def test_week_generates_21_slots(self):
        start = date(2026, 2, 1)
        slots = scheduler.generate_week_slots(start, ZoneInfo("UTC"))
        self.assertEqual(len(slots), 21)
        self.assertTrue(all(s.date() >= start for s in slots))
        self.assertTrue(all(s.date() < start + timedelta(days=7) for s in slots))


if __name__ == "__main__":
    unittest.main()
