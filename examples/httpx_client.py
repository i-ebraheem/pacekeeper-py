"""Fetch many URLs with httpx, one pace per host.

Run: uv run examples/httpx_client.py https://example.com https://example.org
"""

from __future__ import annotations

import asyncio
import sys

import httpx

from pacekeeper import HttpDetector, Pacer, RemoteRateLimited


async def main(urls: list[str]) -> None:
    async with (
        httpx.AsyncClient() as client,
        Pacer(limit=10, interval=1, detector=HttpDetector(), pause_on_retry_after=True) as pacer,
    ):
        pacer.on(RemoteRateLimited, lambda event: print(f"{event.key} rate-limited us"))

        async def fetch(url: str) -> httpx.Response:
            return await pacer.key(httpx.URL(url).host).run(client.get, url, timeout=10)

        for response in await asyncio.gather(*(fetch(url) for url in urls)):
            print(response.status_code, response.url)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
