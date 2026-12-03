import json
import os
import tempfile
import threading
from pathlib import Path


CONTENT_MODELS_FILE = os.getenv("CONTENT_MODELS_FILE", "content_models.json")
MAX_CONTENT_MODELS = 12
MAX_CONTENT_MODEL_LENGTH = 50
_models_lock = threading.RLock()


class ContentModelError(Exception):
    pass


def get_content_models(user_id, account_id):
    with _models_lock:
        models = _load_models()
        user_models = models.get(str(user_id), {})
        if not isinstance(user_models, dict):
            raise ContentModelError("تنظیمات مدل‌های محتوا معتبر نیست.")
        account_models = user_models.get(str(account_id), [])
        if not isinstance(account_models, list) or not all(
            isinstance(model, str) for model in account_models
        ):
            raise ContentModelError("مدل‌های محتوای این پیج معتبر نیستند.")
        return account_models[:]


def add_content_model(user_id, account_id, name):
    normalized_name = _normalize_name(name)
    with _models_lock:
        models = _load_models()
        account_models = _account_models(models, user_id, account_id)
        if len(account_models) >= MAX_CONTENT_MODELS:
            raise ContentModelError("برای هر پیج حداکثر ۱۲ مدل محتوا می‌توان ثبت کرد.")
        if _contains_name(account_models, normalized_name):
            raise ContentModelError("این مدل محتوا قبلاً برای این پیج ثبت شده است.")
        account_models.append(normalized_name)
        _write_models(models)
        return account_models[:]


def rename_content_model(user_id, account_id, index, name):
    normalized_name = _normalize_name(name)
    with _models_lock:
        models = _load_models()
        account_models = _account_models(models, user_id, account_id)
        _validate_index(account_models, index)
        if any(
            current_index != index and _same_name(model, normalized_name)
            for current_index, model in enumerate(account_models)
        ):
            raise ContentModelError("این مدل محتوا قبلاً برای این پیج ثبت شده است.")
        account_models[index] = normalized_name
        _write_models(models)
        return account_models[:]


def remove_content_model(user_id, account_id, index):
    with _models_lock:
        models = _load_models()
        account_models = _account_models(models, user_id, account_id)
        _validate_index(account_models, index)
        account_models.pop(index)
        if not account_models:
            del models[str(user_id)][str(account_id)]
            if not models[str(user_id)]:
                del models[str(user_id)]
        _write_models(models)
        return account_models[:]


def move_content_model(user_id, account_id, index, direction):
    if direction not in (-1, 1):
        raise ContentModelError("ترتیب انتخاب‌شده معتبر نیست.")
    with _models_lock:
        models = _load_models()
        account_models = _account_models(models, user_id, account_id)
        _validate_index(account_models, index)
        target_index = index + direction
        if not 0 <= target_index < len(account_models):
            return account_models[:]
        account_models[index], account_models[target_index] = (
            account_models[target_index],
            account_models[index],
        )
        _write_models(models)
        return account_models[:]


def _normalize_name(name):
    if not isinstance(name, str) or not name.strip():
        raise ContentModelError("نام مدل محتوا نمی‌تواند خالی باشد.")
    normalized = name.strip()
    if len(normalized) > MAX_CONTENT_MODEL_LENGTH:
        raise ContentModelError("نام مدل محتوا حداکثر ۵۰ نویسه باشد.")
    return normalized


def _same_name(first, second):
    return first.strip().casefold() == second.strip().casefold()


def _contains_name(models, name):
    return any(_same_name(model, name) for model in models)


def _validate_index(models, index):
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(models):
        raise ContentModelError("مدل محتوا پیدا نشد؛ منو را دوباره باز کن.")


def _account_models(models, user_id, account_id):
    user_models = models.setdefault(str(user_id), {})
    if not isinstance(user_models, dict):
        raise ContentModelError("تنظیمات مدل‌های محتوا معتبر نیست.")
    account_models = user_models.setdefault(str(account_id), [])
    if not isinstance(account_models, list) or not all(
        isinstance(model, str) for model in account_models
    ):
        raise ContentModelError("مدل‌های محتوای این پیج معتبر نیستند.")
    return account_models


def _load_models():
    path = Path(CONTENT_MODELS_FILE)
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as file:
            models = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        raise ContentModelError("فایل مدل‌های محتوا خوانده نشد.") from error
    if not isinstance(models, dict):
        raise ContentModelError("ساختار فایل مدل‌های محتوا معتبر نیست.")
    return models


def _write_models(models):
    path = Path(CONTENT_MODELS_FILE)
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
            json.dump(models, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, path)
    except OSError as error:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)
        raise ContentModelError("ذخیرهٔ مدل‌های محتوا انجام نشد.") from error
