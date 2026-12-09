import tempfile
import unittest
from datetime import date

import database


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = database.Database(self.tmp.name + "/test.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_reminder_and_response_flow(self):
        run_id = self.db.start_run(1, date(2026, 1, 2), date(2026, 1, 8))
        reminder_id = self.db.create_reminder(1, run_id, "2026-01-02T09:00:00+00:00")
        self.db.mark_sent(reminder_id, "2026-01-02T09:00:05+00:00")

        response_id = self.db.save_emotion(1, reminder_id, "радость")
        self.db.save_reason(response_id, "встретил друга")

        rows = self.db.get_last_responses(1, 3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["emotion"], "радость")
        self.assertEqual(rows[0]["reason"], "встретил друга")

        # Ответ получен, поэтому пропущенного напоминания больше нет.
        self.assertIsNone(
            self.db.get_latest_unanswered_reminder_id(1, "2026-01-03T00:00:00+00:00")
        )

    def test_unanswered_reminder_detection(self):
        run_id = self.db.start_run(1, date(2026, 1, 2), date(2026, 1, 8))
        reminder_id = self.db.create_reminder(1, run_id, "2026-01-02T09:00:00+00:00")
        self.db.mark_sent(reminder_id, "2026-01-02T09:00:05+00:00")

        self.assertEqual(
            self.db.get_latest_unanswered_reminder_id(1, "2026-01-02T12:00:00+00:00"),
            reminder_id,
        )
        missed = self.db.get_missed_reminders(1, "2026-01-02T12:00:00+00:00")
        self.assertEqual(len(missed), 1)
        self.assertEqual(missed[0]["id"], reminder_id)

    def test_new_run_cancels_previous_pending(self):
        self.db.start_run(1, date(2026, 1, 2), date(2026, 1, 8))
        reminder_id = self.db.create_reminder(1, 1, "2026-01-02T09:00:00+00:00")

        # Новый запуск отменяет старое ожидающее напоминание.
        self.db.start_run(1, date(2026, 1, 9), date(2026, 1, 15))
        self.assertIsNone(
            self.db.get_latest_unanswered_reminder_id(1, "2026-01-02T12:00:00+00:00")
        )
        missed = self.db.get_missed_reminders(1, "2026-01-02T12:00:00+00:00")
        self.assertEqual(missed, [])
        self.assertIsNotNone(reminder_id)

    def test_stop_run_cancels_reminders(self):
        run_id = self.db.start_run(1, date(2026, 1, 2), date(2026, 1, 8))
        reminder_id = self.db.create_reminder(1, run_id, "2026-01-02T09:00:00+00:00")
        self.db.mark_sent(reminder_id, "2026-01-02T09:00:05+00:00")

        self.db.stop_run(1)

        self.assertIsNone(
            self.db.get_latest_unanswered_reminder_id(1, "2026-01-02T12:00:00+00:00")
        )
        self.assertEqual(
            self.db.get_missed_reminders(1, "2026-01-02T12:00:00+00:00"), []
        )


if __name__ == "__main__":
    unittest.main()
