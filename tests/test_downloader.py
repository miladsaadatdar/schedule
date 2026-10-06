import asyncio
import importlib
import os
import sys
import types
import unittest
from unittest.mock import patch


class FakeClient:
    instance = None

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.download_args = None
        FakeClient.instance = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def download_media(self, file_id, file_name):
        self.download_args = (file_id, file_name)
        return file_name


class DownloaderTests(unittest.TestCase):
    def test_download_uses_bot_token_mtproto_client_for_telegram_file_id(self):
        pyrogram_module = types.ModuleType("pyrogram")
        pyrogram_module.Client = FakeClient
        args = ["downloader.py", "telegram-file-id", "/tmp/file.mp4"]

        with patch.dict(
            sys.modules, {"pyrogram": pyrogram_module}
        ), patch.dict(
            os.environ,
            {
                "TELEGRAM_API_ID": "123",
                "TELEGRAM_API_HASH": "api-hash",
                "TELEGRAM_TOKEN": "bot-token",
            },
        ), patch.object(sys, "argv", args):
            sys.modules.pop("downloader", None)
            downloader = importlib.import_module("downloader")
            asyncio.run(downloader.main())

        client = FakeClient.instance
        self.assertEqual(client.args, ("dlbot",))
        self.assertEqual(client.kwargs["api_id"], 123)
        self.assertEqual(client.kwargs["api_hash"], "api-hash")
        self.assertEqual(client.kwargs["bot_token"], "bot-token")
        self.assertTrue(client.kwargs["in_memory"])
        self.assertTrue(client.kwargs["no_updates"])
        self.assertEqual(
            client.download_args, ("telegram-file-id", "/tmp/file.mp4")
        )


if __name__ == "__main__":
    unittest.main()
