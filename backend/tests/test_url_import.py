"""Import-from-link: SSRF guard, fetch behaviour (mocked transport), HTML structure, API endpoint."""

import httpx
import pytest

from app.services import url_import
from app.services.parsing import parse_document
from app.services.url_import import UrlImportError, assert_public_host, fetch_document, validate_url

PUBLIC = "http://93.184.215.14"  # literal public IP: no DNS lookup needed in tests

PAGE = b"""<html><head><title>Trade Finance Portal - Requirements</title><script>alert(1)</script></head>
<body><nav>Home | Products | Login</nav>
<main>
  <h1>1. Introduction</h1><p>Digital letter of credit issuance for corporate clients.</p>
  <h2>3.1 LC Issuance</h2>
  <p>The system shall allow makers to <b>draft</b> an import LC under UCP 600.</p>
  <ul><li>Checker approval is mandatory</li><li>Amount limit 5,000,000 USD</li></ul>
  <table><tr><th>Field</th><th>Rule</th></tr><tr><td>LC Amount</td><td>Decimal(18,2)</td></tr></table>
</main><footer>Copyright</footer></body></html>"""


REAL_ASYNC_CLIENT = httpx.AsyncClient  # captured once, so repeated patches never wrap each other


def _client_with(handler, monkeypatch: pytest.MonkeyPatch) -> None:
    def factory(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = httpx.MockTransport(handler)
        return REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(url_import.httpx, "AsyncClient", factory)


@pytest.mark.parametrize(
    "url", ["ftp://example.com/x", "file:///etc/passwd", "https://user:pw@example.com/", "https://"]
)
def test_validate_url_rejects(url: str) -> None:
    with pytest.raises(UrlImportError):
        validate_url(url)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "localhost",
        "10.0.0.5",
        "192.168.1.10",
        "172.16.0.1",
        "169.254.169.254",
        "::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",  # noqa: S104 - asserting this address is rejected
        "intranet.local",
        "metadata.internal",
    ],
)
async def test_private_hosts_blocked(host: str) -> None:
    with pytest.raises(UrlImportError, match="internal or private"):
        await assert_public_host(host, 80)


async def test_public_literal_allowed() -> None:
    await assert_public_host("93.184.215.14", 443)


async def test_fetch_html_names_file_from_title(monkeypatch: pytest.MonkeyPatch) -> None:
    _client_with(
        lambda req: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=PAGE),
        monkeypatch,
    )
    doc = await fetch_document(f"{PUBLIC}/lc-requirements", 1_000_000)
    assert doc.filename == "Trade Finance Portal - Requirements.html"
    assert doc.final_url == f"{PUBLIC}/lc-requirements"


async def test_redirect_to_internal_address_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    _client_with(handler, monkeypatch)
    with pytest.raises(UrlImportError, match="internal or private"):
        await fetch_document(f"{PUBLIC}/go", 1_000_000)


async def test_sign_in_and_size_and_type_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _client_with(lambda req: httpx.Response(401), monkeypatch)
    with pytest.raises(UrlImportError, match="needs a sign-in"):
        await fetch_document(f"{PUBLIC}/wiki", 1_000_000)

    # An organisation-only share redirects to the Microsoft sign-in page; it is never fetched
    seen: list[str] = []

    def to_login(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location": "https://login.microsoftonline.com/common/oauth2"})

    _client_with(to_login, monkeypatch)
    with pytest.raises(UrlImportError, match="Anyone with the link"):
        await fetch_document(f"{PUBLIC}/share", 1_000_000)
    assert seen == [f"{PUBLIC}/share"]

    _client_with(
        lambda req: httpx.Response(200, headers={"content-type": "text/plain"}, content=b"x" * 2000),
        monkeypatch,
    )
    with pytest.raises(UrlImportError, match="larger than"):
        await fetch_document(f"{PUBLIC}/big.txt", 1000)

    _client_with(
        lambda req: httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG"),
        monkeypatch,
    )
    with pytest.raises(UrlImportError, match="Unsupported content type"):
        await fetch_document(f"{PUBLIC}/logo", 1_000_000)


SP = "https://contoso-my.sharepoint.com"
DOCX_BYTES = b"PK\x03\x04 fake docx"


def _viewer(get_url: str | None) -> bytes:
    info = '"FileName":"Own_Account_Transfer_BRD.docx","FileSize":37249'
    if get_url:
        info += ',"FileGetUrl":"' + get_url.replace("&", "\\u0026").replace("/", "\\/") + '"'
    return (
        b"<html><head><title>Own_Account_Transfer_BRD.docx</title></head><body><script>var c={"
        + info.encode()
        + b'};</script><form action="WopiFrame.aspx"></form></body></html>'
    )


def _sharepoint(download: str | None, disposition: bool = True):  # type: ignore[no-untyped-def]
    """Share link -> sets guest cookie -> Word Online viewer -> download.aspx (needs the cookie)."""

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.startswith("/:w:/g/"):
            return httpx.Response(
                302,
                headers={
                    "location": f"{SP}/personal/u/_layouts/15/Doc.aspx?sourcedoc=%7Babc%7D&action=default",
                    "set-cookie": "FedAuth=guest; Path=/; Secure",
                },
            )
        if path.endswith("/Doc.aspx"):
            return httpx.Response(
                200, headers={"content-type": "text/html; charset=utf-8"}, content=_viewer(download)
            )
        if path.endswith("/download.aspx"):
            if "FedAuth=guest" not in req.headers.get("cookie", ""):
                return httpx.Response(403)
            headers = {"content-type": "application/octet-stream"}
            if disposition:
                headers["content-disposition"] = 'attachment; filename="Own Account Transfer BRD.docx"'
            return httpx.Response(200, headers=headers, content=DOCX_BYTES)
        return httpx.Response(404)

    return handler


@pytest.fixture
def no_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def public(host: str, port: int) -> None:
        return None

    monkeypatch.setattr(url_import, "assert_public_host", public)


async def test_sharepoint_viewer_link_downloads_the_real_file(
    monkeypatch: pytest.MonkeyPatch, no_dns: None
) -> None:
    download = f"{SP}/personal/u/_layouts/15/download.aspx?UniqueId=abc&Translate=false"
    _client_with(_sharepoint(download), monkeypatch)
    doc = await fetch_document(f"{SP}/:w:/g/personal/u/IQDJ?e=x", 1_000_000)
    assert doc.data == DOCX_BYTES and doc.filename == "Own Account Transfer BRD.docx"
    assert doc.final_url == f"{SP}/:w:/g/personal/u/IQDJ?e=x"  # the share link, not the session-bound viewer

    # No content-disposition: the name comes from the viewer's FileName
    _client_with(_sharepoint(download, disposition=False), monkeypatch)
    doc = await fetch_document(f"{SP}/:w:/g/personal/u/IQDJ?e=x", 1_000_000)
    assert doc.filename == "Own_Account_Transfer_BRD.docx"


async def test_sharepoint_viewer_without_usable_download_is_rejected(
    monkeypatch: pytest.MonkeyPatch, no_dns: None
) -> None:
    for download in (None, "http://contoso-my.sharepoint.com/x", "https://evil.example.com/download.aspx"):
        _client_with(_sharepoint(download), monkeypatch)
        with pytest.raises(UrlImportError, match="online viewer"):
            await fetch_document(f"{SP}/:w:/g/personal/u/IQDJ?e=x", 1_000_000)


async def test_html_keeps_headings_lists_tables_and_drops_chrome() -> None:
    parsed = await parse_document(PAGE, "page.html")
    titles = [s.title for s in parsed.sections]
    assert titles == ["Introduction", "LC Issuance"]
    lc = parsed.sections[1]
    assert lc.number == "3.1" and lc.level == 2 and lc.table_count == 1
    assert "- Checker approval is mandatory" in lc.content
    assert "| LC Amount | Decimal(18,2) |" in lc.content
    assert "draft an import LC" in lc.content
    everything = " ".join(s.content for s in parsed.sections)
    assert "Login" not in everything and "alert" not in everything and "Copyright" not in everything


async def test_page_without_h1_uses_title_as_first_section() -> None:
    html = (
        b"<html><head><title>Payments Rulebook</title></head><body><p>Cut-off is 16:00 CET.</p></body></html>"
    )
    parsed = await parse_document(html, "page.html")
    assert parsed.sections[0].title == "Payments Rulebook"
    assert "Cut-off is 16:00 CET." in parsed.sections[0].content


async def test_import_endpoint(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routes import documents

    async def fake_fetch(url: str, max_bytes: int) -> url_import.FetchedDocument:
        if "intranet" in url:
            raise UrlImportError("Links to internal or private addresses are not allowed")
        return url_import.FetchedDocument("LC Requirements.html", PAGE, url)

    monkeypatch.setattr(documents, "fetch_document", fake_fetch)
    pid = (await client.post("/api/v1/projects", json={"key": "LINK1", "name": "Link import"})).json()["id"]

    r = await client.post(
        f"/api/v1/projects/{pid}/documents/import-url",
        json={"url": "https://intranet.bank/brd", "auto_extract": False},
    )
    assert r.status_code == 422 and "private" in r.json()["detail"]

    r = await client.post(
        f"/api/v1/projects/{pid}/documents/import-url",
        json={"url": "https://example.com/lc", "doc_type": "spec", "auto_extract": False},
    )
    assert r.status_code == 202, r.text
    doc = r.json()["document"]
    assert doc["source_url"] == "https://example.com/lc" and doc["filename"] == "LC Requirements.html"
    job = (await client.get(f"/api/v1/projects/{pid}/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "succeeded" and job["result"]["sections"] == 2

    r = await client.post(
        f"/api/v1/projects/{pid}/documents/import-url", json={"url": "https://example.com/lc"}
    )
    assert r.status_code == 409  # same content already imported


def _png_bytes(color: str, size: tuple[int, int] = (240, 160)) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


async def test_html_images_are_found_with_the_best_source() -> None:
    import base64

    from app.services.parsing.parsers import parse_html

    inline = base64.b64encode(_png_bytes("red")).decode()
    page = f"""<html><body><main>
      <h1>Checkout</h1>
      <p>Full page checkout. <img src="/img/full.png" alt="Full page"></p>
      <figure><img src="small.png" srcset="small.png 480w, large.png 1200w, medium.png 800w"></figure>
      <div><img data-src="https://cdn.example.com/lazy.png" src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></div>
      <p><img src="data:image/png;base64,{inline}" alt="Inline"></p>
      <p><img src="javascript:alert(1)"></p>
    </main></body></html>""".encode()
    blocks = [b for b in parse_html(page) if b.kind == "image"]
    assert [b.image_url for b in blocks[:3]] == [
        "/img/full.png",
        "large.png",
        "https://cdn.example.com/lazy.png",
    ]
    assert blocks[0].text == "Full page"
    assert blocks[3].image == _png_bytes("red") and blocks[3].image_url is None  # data: URI decoded in place
    assert len(blocks) == 4  # javascript: is ignored


async def test_link_import_downloads_page_images_safely(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes import documents

    page_url = f"{PUBLIC}/docs/payments"
    page = f"""<html><head><title>Payments</title></head><body><main>
      <h1>Payments</h1><p>Accept payments online with a hosted checkout page.</p>
      <h2>Checkout</h2><p>Customers pay on a full page. <img src="/assets/full.png" alt="Full page"></p>
      <p>Or in an embedded form. <img src="{PUBLIC}/assets/embedded.png"></p>
      <p><img src="http://127.0.0.1/secret.png"> <img src="/assets/broken.png"> <img src="/assets/icon.png"></p>
    </main></body></html>""".encode()

    async def fake_fetch(url: str, max_bytes: int) -> url_import.FetchedDocument:
        return url_import.FetchedDocument("Payments.html", page, page_url)

    requested: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requested.append(req.url.path)
        images = {
            "/assets/full.png": _png_bytes("navy"),
            "/assets/embedded.png": _png_bytes("green"),
            "/assets/icon.png": _png_bytes("red", (16, 16)),  # too small: an icon
        }
        if req.url.path in images:
            return httpx.Response(200, headers={"content-type": "image/png"}, content=images[req.url.path])
        if req.url.path == "/assets/broken.png":
            return httpx.Response(
                200, headers={"content-type": "text/html"}, content=b"<html>not found</html>"
            )
        return httpx.Response(404)

    monkeypatch.setattr(documents, "fetch_document", fake_fetch)
    _client_with(handler, monkeypatch)
    pid = (await client.post("/api/v1/projects", json={"key": "IMG1", "name": "Page images"})).json()["id"]
    r = await client.post(
        f"/api/v1/projects/{pid}/documents/import-url", json={"url": page_url, "auto_extract": False}
    )
    assert r.status_code == 202, r.text
    job = (await client.get(f"/api/v1/projects/{pid}/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "succeeded", job
    assert (
        job["result"]["images"] == 2
    )  # full + embedded; internal address, HTML "image" and icon are dropped
    assert "/secret.png" not in requested  # 127.0.0.1 is refused before any request is made
    doc = (await client.get(f"/api/v1/projects/{pid}/documents")).json()[0]
    assert doc["image_count"] == 2


async def test_document_without_text_fails_instead_of_extracting_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.routes import documents

    empty = b"<html><head><title>Viewer</title></head><body><script>boot()</script><div id='app'></div></body></html>"

    async def fake_fetch(url: str, max_bytes: int) -> url_import.FetchedDocument:
        return url_import.FetchedDocument("Viewer.html", empty, url)

    monkeypatch.setattr(documents, "fetch_document", fake_fetch)
    pid = (await client.post("/api/v1/projects", json={"key": "EMPTY1", "name": "Empty import"})).json()["id"]
    r = await client.post(
        f"/api/v1/projects/{pid}/documents/import-url", json={"url": "https://example.com/app"}
    )
    assert r.status_code == 202, r.text
    job = (await client.get(f"/api/v1/projects/{pid}/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "failed" and "No readable text" in job["error"]
    doc = (await client.get(f"/api/v1/projects/{pid}/documents/{r.json()['document']['id']}")).json()
    assert doc["status"] == "failed" and "No readable text" in doc["error"]
