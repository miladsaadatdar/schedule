#!/usr/bin/env python3
"""Download large Telegram files via MTProto (no 20MB limit)."""
import sys
import asyncio
import os
from pyrogram import Client


async def main():
    api_id = os.environ["TELEGRAM_API_ID"]
    api_hash = os.environ["TELEGRAM_API_HASH"]
    bot_token = os.environ["TELEGRAM_TOKEN"]
    file_id = sys.argv[1]
    output = sys.argv[2]

    app = Client("dlbot", api_id=int(api_id), api_hash=api_hash,
                 bot_token=bot_token, in_memory=True, no_updates=True)
    async with app:
        downloaded = await app.download_media(file_id, file_name=output)
        if not downloaded:
            raise RuntimeError("Pyrogram returned no downloaded file")
    print("OK")


if __name__ == "__main__":
    asyncio.run(main())
