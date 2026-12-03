import json
import os
import tempfile
import threading
from pathlib import Path


SCHEDULE_SETTINGS_FILE = os.getenv(
    "SCHEDULE_SETTINGS_FILE", "schedule_settings.json"
)
DEFAULT_WEEKDAYS = (5, 0, 2)
DEFAULT_HOURS = (12, 19)
_settings_lock = threading.RLock()


class ScheduleSettingsError(Exception):
    pass


def get_schedule_settings(user_id):
    with _settings_lock:
        settings = _load_settings()
        user_settings = settings.get(str(user_id), {})
        if not isinstance(user_settings, dict):
            raise ScheduleSettingsError("تنظیمات زمان‌بندی معتبر نیست.")
        return {
            "weekdays": _valid_values(
                user_settings.get("weekdays", DEFAULT_WEEKDAYS), range(7)
            ),
            "hours": _valid_values(
                user_settings.get("hours", DEFAULT_HOURS), range(24)
            ),
        }


def toggle_weekday(user_id, weekday):
    if weekday not in range(7):
        raise ScheduleSettingsError("روز انتخاب‌شده قابل تنظیم نیست.")
    return _toggle_value(user_id, "weekdays", weekday, DEFAULT_WEEKDAYS)


def toggle_hour(user_id, hour):
    if hour not in DEFAULT_HOURS:
        raise ScheduleSettingsError("ساعت انتخاب‌شده قابل تنظیم نیست.")
    return _toggle_value(user_id, "hours", hour, DEFAULT_HOURS)


def _toggle_value(user_id, setting_name, value, defaults):
    with _settings_lock:
        settings = _load_settings()
        user_key = str(user_id)
        user_settings = settings.setdefault(user_key, {})
        if not isinstance(user_settings, dict):
            raise ScheduleSettingsError("تنظیمات زمان‌بندی معتبر نیست.")

        allowed = range(24 if setting_name == "hours" else 7)
        current = _valid_values(user_settings.get(setting_name, defaults), allowed)
        if value in current:
            if len(current) == 1:
                raise ScheduleSettingsError("حداقل یک گزینه باید فعال بماند.")
            current.remove(value)
        else:
            current.append(value)
            current.sort()
        user_settings[setting_name] = current
        _write_settings(settings)
        return get_schedule_settings(user_id)


def _valid_values(values, allowed):
    if not isinstance(values, (list, tuple)):
        raise ScheduleSettingsError("تنظیمات زمان‌بندی معتبر نیست.")
    allowed_values = set(allowed)
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value not in allowed_values:
            raise ScheduleSettingsError("تنظیمات زمان‌بندی معتبر نیست.")
        if value not in result:
            result.append(value)
    return sorted(result)


def _load_settings():
    path = Path(SCHEDULE_SETTINGS_FILE)
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as file:
            settings = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        raise ScheduleSettingsError("فایل تنظیمات زمان‌بندی خوانده نشد.") from error
    if not isinstance(settings, dict):
        raise ScheduleSettingsError("ساختار فایل تنظیمات زمان‌بندی معتبر نیست.")
    return settings


def _write_settings(settings):
    path = Path(SCHEDULE_SETTINGS_FILE)
    temporary_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(settings, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, path)
    except OSError as error:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)
        raise ScheduleSettingsError("ذخیره تنظیمات زمان‌بندی انجام نشد.") from error
