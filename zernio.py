import os
import requests
from datetime import datetime

ZERNIO_API_KEY = os.getenv("ZERNIO_API_KEY")

def schedule_post_on_zernio(caption, media_url, schedule_time, page_id):
    """پست رو روی زرنیو زمان بندی می‌کنه"""
    try:
        headers = {
            "Authorization": f"Bearer {ZERNIO_API_KEY}",
            "Content-Type": "application/json"
        }

        payload = {
            "caption": caption,
            "media_url": media_url,
            "schedule_time": schedule_time,
            "page_id": page_id
        }

        response = requests.post(
            "https://api.zernio.com/v1/posts/schedule",
            json=payload,
            headers=headers,
            timeout=10
        )

        if response.status_code in [200, 201]:
            result = response.json()
            return True, result.get('id')
        else:
            return False, response.text

    except Exception as e:
        return False, str(e)

def cancel_post_on_zernio(zernio_post_id):
    """پست رو از زرنیو حذف می‌کنه"""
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

        return response.status_code in [200, 204]

    except Exception as e:
        return False
