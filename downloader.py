#!/usr/bin/env python3
"""دانلود فایل بزرگ از تلگرام با pyrogram (بدون محدودیت 20MB)"""
import sys
import asyncio
from pyrogram import Client


async def download(api_id, api_hash, bot_token, file_id, output_path):
    app = Client(
        "dl_bot",
        api_id=int(api_id),
        api_hash=api_hash,
        bot_token=bot_token,
        in_memory=True,
        no_updates=True,
    )
    async with app:
        await app.download_media(file_id, file_name=output_path)


if __name__ == "__main__":
    api_id = sys.argv[1]
    api_hash = sys.argv[2]
    bot_token = sys.argv[3]
    file_id = sys.argv[4]
    output_path = sys.argv[5]
    asyncio.run(download(api_id, api_hash, bot_token, file_id, output_path))
    print("OK")
