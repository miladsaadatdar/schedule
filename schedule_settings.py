import threading

from pgstore import load_state, save_state


DEFAULT_WEEKDAYS = (5, 0, 2)
DEFAULT_HOURS = (19,)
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
            "hours": _offered_hours(user_settings.get("hours", DEFAULT_HOURS)),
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

        stored = user_settings.get(setting_name, defaults)
        current = (
            _offered_hours(stored) if setting_name == "hours"
            else _valid_values(stored, range(7))
        )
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


def _offered_hours(values):
    """Drop saved hours that are no longer offered (e.g. the old 12:00 slot)."""
    hours = [h for h in _valid_values(values, range(24)) if h in DEFAULT_HOURS]
    return hours or list(DEFAULT_HOURS)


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
    try:
        settings = load_state("schedule_settings", {})
    except Exception as error:
        raise ScheduleSettingsError("تنظیمات زمان‌بندی از دیتابیس خوانده نشد.") from error
    if not isinstance(settings, dict):
        raise ScheduleSettingsError("ساختار تنظیمات زمان‌بندی معتبر نیست.")
    return settings


def _write_settings(settings):
    try:
        save_state("schedule_settings", settings)
    except Exception as error:
        raise ScheduleSettingsError("ذخیره تنظیمات زمان‌بندی انجام نشد.") from error
