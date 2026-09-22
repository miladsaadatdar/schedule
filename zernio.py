import os
import requests
from datetime import datetime

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")
ZERNIO_PAGE_ID = os.getenv("ZERNIO_PAGE_ID")

def schedule_post(caption, media_url, schedule_time):
    """
    پست رو توی زرنیو زمان بندی می‌کنه
    schedule_time: ISO format (2024-09-22T15:30:00)
    """
    try:
        headers = {
            "Authorization": f"Bearer {ZERNIO_API_KEY}",
            "Content-Type": "application/json"
        }

        payload = {
            "caption": caption,
            "media_url": media_url,
            "schedule_time": schedule_time,
            "page_id": ZERNIO_PAGE_ID
        }

        response = requests.post(
            "https://api.zernio.com/v1/posts/schedule",
            json=payload,
            headers=headers,
            timeout=10
        )

        if response.status_code == 200 or response.status_code == 201:
            return True, response.json()
        else:
            return False, response.text

    except Exception as e:
        return False, str(e)

def cancel_post(zernio_post_id):
    """پست رو توی زرنیو لغو می‌کنه"""
    try:
        headers = {
            "Authorization": f"Bearer {ZERNIO_API_KEY}",
            "Content-Type": "application/json"
        }

        response = requests.delete(
            f"https://api.zernio.com/v1/posts/{zernio_post_id}",
            headers=headers,
            timeout=10
        )

        if response.status_code == 200 or response.status_code == 204:
            return True
        else:
            return False

    except Exception as e:
        return False
