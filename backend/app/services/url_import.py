"""Fetch a requirement document from a user-supplied link, safely.

The server makes the request, so a URL is untrusted input that could point at internal systems (SSRF).
Guards:
- http/https only, no credentials in the URL;
- every hostname is resolved and *all* its addresses must be public (no loopback, private, link-local -
  which covers the cloud metadata endpoint 169.254.169.254 - reserved, multicast or unspecified);
- redirects are followed manually (max 5) and every hop is re-checked;
- response size capped at the upload limit while streaming; overall timeout.
Residual risk: DNS rebinding between the check and the connect. In Azure, egress is additionally restricted
by the network rules in infra/main.bicep.
"""

import html as html_lib
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

import anyio
import httpx

MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
USER_AGENT = "BA-Copilot/1.0 (requirement document import)"

# content-type -> file extension understood by the parsers
CONTENT_TYPES = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}
FILE_EXTENSIONS = {".html", ".htm", ".txt", ".md", ".pdf", ".docx", ".pptx", ".xlsx"}


class UrlImportError(ValueError):
    """User-facing reason a link could not be imported."""


@dataclass
class FetchedDocument:
    filename: str
    data: bytes
    final_url: str


def validate_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UrlImportError("Only http:// and https:// links can be imported")
    if not parts.hostname:
        raise UrlImportError("The link has no host name")
    if parts.username or parts.password:
        raise UrlImportError("Links with a user name or password in them are not allowed")
    if len(url) > 2048:
        raise UrlImportError("The link is too long")
    return url


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def assert_public_host(host: str, port: int) -> None:
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [literal]
    else:
        if host.lower() in ("localhost",) or host.lower().endswith((".localhost", ".local", ".internal")):
            raise UrlImportError("Links to internal or private addresses are not allowed")
        try:
            infos = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise UrlImportError(f"Could not find the website '{host}'") from exc
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses or not all(_is_public(a) for a in addresses):
        raise UrlImportError("Links to internal or private addresses are not allowed")


def _filename(
    final_url: str,
    content_type: str,
    disposition: str | None,
    html_title: str | None,
    fallback: str | None = None,
) -> str:
    ext = CONTENT_TYPES.get(content_type)
    name = None
    if disposition:
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disposition, re.IGNORECASE)
        if m:
            name = unquote(m.group(1))
    if not name and html_title and ext == ".html":
        name = html_title
    if not name and fallback:
        name = fallback
    if not name:
        parts = urlsplit(final_url)
        stem = PurePosixPath(unquote(parts.path)).name or parts.hostname or "imported"
        name = stem
    name = re.sub(r"[^\w.\- ]+", " ", name).strip(" .")[:150] or "imported"
    suffix = PurePosixPath(name).suffix.lower()
    if ext and suffix != ext and not (ext == ".html" and suffix == ".htm"):
        name = f"{name}{ext}"
    elif not ext and suffix not in FILE_EXTENSIONS:
        raise UrlImportError(f"Unsupported content type '{content_type or 'unknown'}'")
    return name


@dataclass
class _Response:
    url: str
    content_type: str
    disposition: str | None
    data: bytes


async def _get(client: httpx.AsyncClient, url: str, max_bytes: int) -> _Response:
    """GET with manual, re-checked redirects. Cookies set along the way stay on the client (a SharePoint
    'anyone with the link' share grants guest access through a cookie on its first redirect)."""
    current = validate_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(current)
        if (parts.hostname or "").lower() in SIGN_IN_HOSTS:
            raise UrlImportError(SIGN_IN_MESSAGE)
        await assert_public_host(parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))
        try:
            async with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise UrlImportError("The website returned a redirect without a destination")
                    current = validate_url(urljoin(current, location))
                    continue
                if resp.status_code in (401, 403):
                    raise UrlImportError(SIGN_IN_MESSAGE)
                if resp.status_code == 404:
                    raise UrlImportError("The page was not found (HTTP 404)")
                if resp.status_code >= 400:
                    raise UrlImportError(f"The website returned an error (HTTP {resp.status_code})")
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise UrlImportError(f"The file is larger than {max_bytes // (1024 * 1024)} MB")
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise UrlImportError(f"The file is larger than {max_bytes // (1024 * 1024)} MB")
                return _Response(
                    url=current,
                    content_type=resp.headers.get("content-type", "").split(";")[0].strip().lower(),
                    disposition=resp.headers.get("content-disposition"),
                    data=bytes(buf),
                )
        except httpx.TimeoutException as exc:
            raise UrlImportError("The website took too long to respond") from exc
        except httpx.HTTPError as exc:
            raise UrlImportError("Could not connect to the website") from exc
    raise UrlImportError("Too many redirects")


MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_CONCURRENCY = 4
_IMAGE_TYPES = ("image/", "application/octet-stream", "binary/octet-stream")


async def fetch_images(urls: list[str], max_bytes: int = MAX_IMAGE_BYTES) -> dict[str, bytes]:
    """Download pictures an imported web page links to. Each one goes through the same checks as the page
    (http/https only, public hosts only, every redirect re-checked, size cap). Failures are skipped silently:
    a missing picture must not fail the import. Returns {url: bytes} for the ones that downloaded."""
    out: dict[str, bytes] = {}
    sem = anyio.Semaphore(IMAGE_CONCURRENCY)
    async with httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    ) as client:

        async def one(url: str) -> None:
            async with sem:
                try:
                    resp = await _get(client, url, max_bytes)
                except UrlImportError:
                    return
            if not resp.content_type or resp.content_type.startswith(_IMAGE_TYPES):
                out[url] = resp.data

        async with anyio.create_task_group() as tg:
            for url in dict.fromkeys(urls):
                tg.start_soon(one, url)
    return out


async def fetch_document(url: str, max_bytes: int) -> FetchedDocument:
    async with httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    ) as client:
        page = await _get(client, url, max_bytes)
        if CONTENT_TYPES.get(page.content_type) != ".html":
            name = _filename(page.url, page.content_type, page.disposition, None)
            return FetchedDocument(filename=name, data=page.data, final_url=page.url)

        title = _html_title(page.data)
        if is_office_viewer(page.url, page.data):
            # SharePoint/OneDrive opened the file in Word/Excel/PowerPoint Online. The viewer page has no
            # document text, but names the file's download address: fetch the real file from there.
            download = office_download_url(page.data)
            if not download:
                raise UrlImportError(OFFICE_VIEWER_MESSAGE)
            file = await _get(client, download, max_bytes)
            if CONTENT_TYPES.get(file.content_type) == ".html":
                raise UrlImportError(OFFICE_VIEWER_MESSAGE)
            name = _filename(
                file.url, file.content_type, file.disposition, None, office_file_name(page.data) or title
            )
            # Keep the share link the user gave: the viewer address only works inside the guest session.
            return FetchedDocument(filename=name, data=file.data, final_url=validate_url(url))

        name = _filename(page.url, page.content_type, page.disposition, title)
        return FetchedDocument(filename=name, data=page.data, final_url=page.url)


# ------------------------------------------------------------------ SharePoint / OneDrive

SIGN_IN_HOSTS = {"login.microsoftonline.com", "login.live.com", "login.windows.net", "accounts.google.com"}
SIGN_IN_MESSAGE = (
    "This link needs a sign-in, so BA Copilot cannot read it. Share the file as 'Anyone with the link' "
    "(view only), or download it and upload the file. Signed-in SharePoint/Confluence connectors arrive in Phase 5"
)
OFFICE_VIEWER_MESSAGE = (
    "SharePoint returned its online viewer instead of the file. Share the file as 'Anyone with the link' "
    "(view only), or download it and upload the file"
)
OFFICE_HOST_SUFFIXES = (".sharepoint.com",)
_FILE_GET_URL = re.compile(rb'"FileGetUrl"\s*:\s*"((?:[^"\\]|\\.)+)"')
_FILE_NAME = re.compile(rb'"FileName"\s*:\s*"((?:[^"\\]|\\.)+)"')
_VIEWER_MARKERS = (b"FileGetUrl", b"WOPISrc", b"wopiframe", b"_layouts/15/Doc.aspx", b"_layouts/15/WopiFrame")


def _is_office_host(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower().endswith(OFFICE_HOST_SUFFIXES)


def is_office_viewer(page_url: str, html: bytes) -> bool:
    if not _is_office_host(page_url):
        return False
    head = html[:600_000]
    return "/_layouts/15/doc" in page_url.lower() or any(m.lower() in head.lower() for m in _VIEWER_MARKERS)


def _json_string(raw: bytes) -> str | None:
    try:
        value = json.loads(b'"' + raw + b'"')
    except ValueError:
        return None
    return html_lib.unescape(value) if isinstance(value, str) else None


def office_download_url(html: bytes) -> str | None:
    """The 'FileGetUrl' the Office viewer embeds. Only an https SharePoint address is accepted; it is fetched
    through the same SSRF checks as any other link."""
    m = _FILE_GET_URL.search(html)
    url = _json_string(m.group(1)) if m else None
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or not _is_office_host(url):
        return None
    return url


def office_file_name(html: bytes) -> str | None:
    m = _FILE_NAME.search(html)
    return _json_string(m.group(1)) if m else None


def _html_title(data: bytes) -> str | None:
    m = re.search(rb"<title[^>]*>(.*?)</title>", data[:200_000], re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    title = re.sub(r"\s+", " ", m.group(1).decode("utf-8", errors="replace")).strip()
    return title or None
