import copy
import unittest
from unittest.mock import patch

import schedule_settings


class ScheduleSettingsTests(unittest.TestCase):
    def setUp(self):
        self.state = {}
        for name, fake in (
            ("load_state", lambda key, default: copy.deepcopy(self.state)),
            ("save_state", lambda key, value: setattr(self, "state", copy.deepcopy(value))),
        ):
            patcher = patch.object(schedule_settings, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_defaults_and_toggles_are_persisted_per_user(self):
        self.assertEqual(
            schedule_settings.get_schedule_settings(10),
            {"weekdays": [0, 2, 5], "hours": [19]},
        )

        schedule_settings.toggle_weekday(10, 6)

        self.assertEqual(
            schedule_settings.get_schedule_settings(10),
            {"weekdays": [0, 2, 5, 6], "hours": [19]},
        )
        self.assertEqual(
            schedule_settings.get_schedule_settings(20),
            {"weekdays": [0, 2, 5], "hours": [19]},
        )

    def test_saved_noon_slot_is_no_longer_offered(self):
        for saved in ([12, 19], [12]):
            self.state = {"10": {"hours": saved}}
            self.assertEqual(
                schedule_settings.get_schedule_settings(10)["hours"], [19])

    def test_settings_cannot_disable_the_last_day_or_hour(self):
        schedule_settings.toggle_weekday(10, 0)
        schedule_settings.toggle_weekday(10, 2)
        with self.assertRaises(schedule_settings.ScheduleSettingsError):
            schedule_settings.toggle_weekday(10, 5)
        with self.assertRaises(schedule_settings.ScheduleSettingsError):
            schedule_settings.toggle_hour(10, 19)

    def test_only_supported_time_options_can_be_enabled(self):
        for hour in (12, 13):
            with self.assertRaises(schedule_settings.ScheduleSettingsError):
                schedule_settings.toggle_hour(10, hour)


if __name__ == "__main__":
    unittest.main()
