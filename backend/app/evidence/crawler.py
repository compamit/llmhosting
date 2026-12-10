import asyncio
from html.parser import HTMLParser
from urllib.parse import urljoin, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.evidence.extract import Reference, excerpt
from app.evidence.ssrf_guard import pinned_addresses, public_url

MAX_BYTES = 512 * 1024
MAX_PAGES = 8
AGENT = "EnterpriseLLMArchitect"
PAGE_PATHS = ("about", "services", "products", "industries", "solutions", "security", "trust")


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.text = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template", "noscript", "svg"}:
            self.hidden.append(tag)
        if tag == "a" and not self.hidden:
            href = dict(attrs).get("href")
            if href and len(self.links) < 500:
                self.links.append(href)
        if tag in {"p", "li", "h1", "h2", "h3", "td", "article", "section", "br"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in {"p", "li", "h1", "h2", "h3", "td", "article", "section"}:
            self.text.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


async def fetch_public(url: str, allowed_host: str, robots: RobotFileParser | None = None) -> tuple[str, str, int]:
    async with asyncio.timeout(20):
        for _ in range(4):
            parts = public_url(url)
            if parts.hostname != allowed_host:
                raise ValueError("Cross-host redirects are disabled")
            if robots is not None and not robots.can_fetch(AGENT, parts.geturl()):
                raise ValueError("Website crawl policy disallows this path")
            port = parts.port or (443 if parts.scheme == "https" else 80)
            addresses = await pinned_addresses(allowed_host, port)
            response_error = None
            for address in addresses[:4]:
                ip = f"[{address}]" if ":" in address else address
                target = urlunsplit((parts.scheme, f"{ip}:{port}", parts.path or "/", parts.query, ""))
                try:
                    async with httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False) as client:
                        async with client.stream(
                            "GET", target, headers={"Host": allowed_host, "User-Agent": AGENT, "Accept-Encoding": "identity"},
                            extensions={"sni_hostname": allowed_host},
                        ) as response:
                            if response.is_redirect:
                                next_url = urljoin(url, response.headers["location"])
                                redirect = public_url(next_url)
                                if parts.scheme == "https" and redirect.scheme != "https":
                                    raise ValueError("HTTPS downgrade redirects are disabled")
                                url = next_url
                                break
                            if response.is_error:
                                return url, "", response.status_code
                            if response.headers.get("content-encoding", "identity").lower() != "identity":
                                raise ValueError("Compressed website responses are disabled")
                            media = response.headers.get("content-type", "").split(";", 1)[0].lower()
                            if media not in {"text/html", "text/plain", "application/xhtml+xml"}:
                                raise ValueError("Website response is not text or HTML")
                            data = bytearray()
                            async for chunk in response.aiter_bytes(16_384):
                                data.extend(chunk)
                                if len(data) > MAX_BYTES:
                                    raise ValueError("Website response exceeded the crawl limit")
                            return url, data.decode(response.encoding or "utf-8", errors="replace"), response.status_code
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    response_error = exc
            else:
                if response_error is not None:
                    raise response_error
        raise ValueError("Website exceeded the redirect limit")


async def crawl_site(url: str) -> list[Reference]:
    parts = public_url(url)
    site = f"{parts.scheme}://{parts.netloc}"
    host = parts.hostname
    robots_url = f"{site}/robots.txt"
    _, robots_data, status = await fetch_public(robots_url, host)
    robots = RobotFileParser(robots_url)
    if status == 200:
        robots.parse(robots_data.splitlines())
    elif status in {404, 410}:
        robots.parse([])
    else:
        raise ValueError("Website crawl policy is unavailable")
    homepage = parts.geturl()
    links = [homepage]
    if parts.path not in {"", "/"}:
        links.append(f"{site}/")
    links.extend(f"{site}/{path}" for path in PAGE_PATHS)
    seen = set()
    results = []
    for candidate in links:
        if len(seen) >= MAX_PAGES:
            break
        if candidate in seen or not robots.can_fetch(AGENT, candidate):
            continue
        seen.add(candidate)
        try:
            resolved, html, status = await fetch_public(candidate, host, robots)
        except (ValueError, OSError, httpx.HTTPError, TimeoutError):
            if candidate == homepage:
                raise
            continue
        if status != 200 or not robots.can_fetch(AGENT, resolved):
            continue
        parser = PageParser()
        parser.feed(html)
        lines = [" ".join(line.split()) for line in "".join(parser.text).splitlines()]
        for index, line in enumerate((line for line in lines if line), 1):
            if index > 80:
                break
            results.append(excerpt({"url": resolved, "paragraph": index}, "text", line[:4000]))
        if candidate == homepage:
            for href in reversed(parser.links):
                try:
                    link = public_url(urljoin(resolved, href))
                except ValueError:
                    continue
                if link.hostname == host and not link.query and link.path.strip("/").lower().split("/")[0] in PAGE_PATHS:
                    links.insert(1, link.geturl())
    if not results:
        raise ValueError("No permitted website content was found")
    return results
