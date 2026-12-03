import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import schedule_settings


class ScheduleSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        path_patcher = patch.object(
            schedule_settings,
            "SCHEDULE_SETTINGS_FILE",
            str(Path(self.temp_dir.name) / "nested" / "settings.json"),
        )
        path_patcher.start()
        self.addCleanup(path_patcher.stop)

    def test_defaults_and_toggles_are_persisted_per_user(self):
        self.assertEqual(
            schedule_settings.get_schedule_settings(10),
            {"weekdays": [0, 2, 5], "hours": [12, 19]},
        )

        updated = schedule_settings.toggle_weekday(10, 6)
        updated = schedule_settings.toggle_hour(10, 12)

        self.assertEqual(updated, {"weekdays": [0, 2, 5, 6], "hours": [19]})
        self.assertEqual(
            schedule_settings.get_schedule_settings(10),
            {"weekdays": [0, 2, 5, 6], "hours": [19]},
        )
        self.assertEqual(
            schedule_settings.get_schedule_settings(20),
            {"weekdays": [0, 2, 5], "hours": [12, 19]},
        )

    def test_settings_cannot_disable_the_last_day_or_hour(self):
        schedule_settings.toggle_weekday(10, 0)
        schedule_settings.toggle_weekday(10, 2)
        with self.assertRaises(schedule_settings.ScheduleSettingsError):
            schedule_settings.toggle_weekday(10, 5)

        schedule_settings.toggle_hour(10, 12)
        with self.assertRaises(schedule_settings.ScheduleSettingsError):
            schedule_settings.toggle_hour(10, 19)

    def test_only_supported_time_options_can_be_enabled(self):
        with self.assertRaises(schedule_settings.ScheduleSettingsError):
            schedule_settings.toggle_hour(10, 13)


if __name__ == "__main__":
    unittest.main()
