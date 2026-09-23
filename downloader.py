#!/usr/bin/env python3
"""Download large Telegram files via MTProto (no 20MB limit)."""
import sys
import asyncio
from pyrogram import Client


async def main():
    api_id = sys.argv[1]
    api_hash = sys.argv[2]
    bot_token = sys.argv[3]
    file_id = sys.argv[4]
    output = sys.argv[5]

    app = Client("dlbot", api_id=int(api_id), api_hash=api_hash,
                 bot_token=bot_token, in_memory=True, no_updates=True)
    async with app:
        await app.download_media(file_id, file_name=output)
    print("OK")


if __name__ == "__main__":
    asyncio.run(main())
