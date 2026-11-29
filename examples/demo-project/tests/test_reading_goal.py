import unittest

from reading_goal import ReadingGoal


class ReadingGoalTests(unittest.TestCase):
    def test_accumulates_sessions(self):
        goal = ReadingGoal(30).record_session(8).record_session(3)
        self.assertEqual(goal.pages_read, 11)
        self.assertEqual(goal.pages_remaining, 19)

    def test_completion_stays_at_zero(self):
        self.assertEqual(ReadingGoal(20).record_session(22).pages_remaining, 0)

    def test_rejects_invalid_session(self):
        for invalid in (0, -1, 1.5, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ReadingGoal(20).record_session(invalid)

    def test_requires_positive_target(self):
        with self.assertRaises(ValueError):
            ReadingGoal(0)
