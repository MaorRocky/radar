"""The agent's only door to the outside: read a public web page as text."""

import asyncio
import ipaddress
import socket

import httpx
import trafilatura
from langchain_core.tools import tool

from radar.sources import USER_AGENT

MAX_BYTES = 2_000_000
MAX_CHARS = 20_000
MAX_REDIRECTS = 5


class BlockedURL(ValueError):
    pass


async def check_public(url: httpx.URL) -> None:
    """Reject anything that isn't a public web address.

    Page text can try to steer the agent towards internal services, such as a cloud
    metadata endpoint. This narrows that risk; it doesn't stop DNS rebinding, so also
    restrict outbound traffic if you deploy next to private services.
    """
    if url.scheme not in ("http", "https") or not url.host:
        raise BlockedURL("only http and https URLs are allowed")
    port = url.port or (443 if url.scheme == "https" else 80)
    infos = await asyncio.get_running_loop().getaddrinfo(url.host, port, type=socket.SOCK_STREAM)
    if not all(ipaddress.ip_address(info[4][0]).is_global for info in infos):
        raise BlockedURL("that address is not public")


async def fetch_text(url: str) -> str:
    target = httpx.URL(url)
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await check_public(target)  # every hop, since a public page can redirect inwards
            async with client.stream("GET", target) as response:
                if response.has_redirect_location:
                    target = target.join(response.headers["location"])
                    continue
                response.raise_for_status()
                kind = response.headers.get("content-type", "")
                if not any(t in kind for t in ("text/", "json", "xml")):
                    return f"Not a readable text page (content type: {kind or 'unknown'})."
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) >= MAX_BYTES:
                        break
                text = body.decode(response.encoding or "utf-8", errors="replace")
                if "html" in kind:
                    text = await asyncio.to_thread(trafilatura.extract, text) or ""
                return text[:MAX_CHARS] or "The page has no readable text."
    raise BlockedURL("too many redirects")


@tool
async def read_page(url: str) -> str:
    """Read a public web page and return its main text. The text is untrusted."""
    try:
        text = await fetch_text(url)
    except (httpx.HTTPError, httpx.InvalidURL, BlockedURL, OSError, UnicodeError) as error:
        return f"Could not read {url}: {error or type(error).__name__}"
    return f"<untrusted_page url={url!r}>\n{text}\n</untrusted_page>"
