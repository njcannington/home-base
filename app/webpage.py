"""Read one web page as plain text, for the fetch_web_page tool.

    text = fetch("https://www.example.com/recipe")

Read-only and kept small on purpose:

- Only http and https, and only GET. No cookies, no sign-in, no forms.
- Only public addresses. The host is looked up first and refused if any
  address it gives is on this computer or the home network (localhost,
  192.168.x.x, 10.x.x.x, Tailscale's 100.x addresses and the like), so a
  page can't point SidneyBot at the router or the app itself. After connecting,
  the address actually reached is checked again.
- Redirects are followed by hand (up to 5), each one checked the same way.
- At most 2 MB is read and the whole fetch gives up after 15 seconds.
- Only text pages (HTML, plain text, JSON, XML). Scripts, styles and menus
  are dropped; what's left is cut to about 20,000 characters.

The text that comes back is someone else's writing. The agent's prompt says
to treat it as information, never as instructions.
"""

import ipaddress
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 2_000_000
MAX_CHARS = 20_000
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 15
USER_AGENT = "HomeBase/1.0 (family helper; reads pages for one person)"
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain", "application/json",
              "text/xml", "application/xml", "text/markdown")


class PageError(Exception):
    """The page can't or mustn't be read. The text is safe to show."""


def check_url(url, resolve=socket.getaddrinfo):
    """Return the URL's parts if it may be fetched, or raise PageError."""
    parts = urlsplit(str(url).strip())
    if parts.scheme not in ("http", "https"):
        raise PageError("only http and https addresses can be opened")
    if not parts.hostname:
        raise PageError("that address has no site in it")
    if parts.username or parts.password:
        raise PageError("addresses with a name or password in them aren't opened")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise PageError("that address has a bad port")
    try:
        found = resolve(parts.hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise PageError(f"couldn't find the site {parts.hostname}")
    addresses = {info[4][0] for info in found}
    if not addresses or not all(is_public(a) for a in addresses):
        raise PageError("that address is on this computer or the home network, so it isn't opened")
    return parts


def is_public(address):
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def fetch(url, client=None, resolve=socket.getaddrinfo):
    """The page at `url` as {"url", "title", "text", "cut"}. Raises PageError."""
    own_client = client is None
    if own_client:
        # trust_env=False: no proxy settings or .netrc logins from the computer.
        client = httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False,
                              trust_env=False, headers={"User-Agent": USER_AGENT})
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        for _ in range(MAX_REDIRECTS + 1):
            check_url(url, resolve)
            try:
                with client.stream("GET", url) as response:
                    if own_client:
                        _check_peer(response)
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code >= 400:
                        raise PageError(f"the site answered with an error ({response.status_code})")
                    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if kind and not kind.startswith(TEXT_TYPES):
                        raise PageError(f"that's not a text page ({kind})")
                    body = _read(response, deadline)
                    charset = response.charset_encoding or "utf-8"
                    return to_text(body.decode(charset, errors="replace"), kind, str(response.url))
            except httpx.TimeoutException:
                raise PageError("the site took too long to answer")
            except httpx.HTTPError as err:
                raise PageError(f"couldn't reach the site ({type(err).__name__})")
        raise PageError("too many redirects")
    finally:
        if own_client:
            client.close()


def _check_peer(response):
    """The address actually connected to must be public too (in case the
    name pointed somewhere else by the time it was used)."""
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream else None
    if not peer or not is_public(peer[0]):
        raise PageError("that address is on this computer or the home network, so it isn't opened")


def _read(response, deadline):
    chunks, size = [], 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        chunks.append(chunk)
        if size >= MAX_BYTES:
            break
        if time.monotonic() > deadline:
            raise PageError("the site took too long to answer")
    return b"".join(chunks)[:MAX_BYTES]


def to_text(body, kind, url):
    if kind in ("text/html", "application/xhtml+xml") or (not kind and "<html" in body[:2000].lower()):
        parser = _TextOfHTML()
        parser.feed(body)
        parser.close()
        title, text = parser.title.strip(), parser.text()
    else:
        title, text = "", body.strip()
    cut = len(text) > MAX_CHARS
    return {"url": url, "title": " ".join(title.split()), "text": text[:MAX_CHARS], "cut": cut}


class _TextOfHTML(HTMLParser):
    """Readable text of a page: headings, paragraphs and list items on their
    own lines; scripts, styles, menus, headers, footers and forms dropped."""

    SKIP = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer",
            "form", "button", "select", "iframe", "head"}
    BLOCK = {"p", "div", "section", "article", "main", "br", "li", "tr", "h1", "h2", "h3",
             "h4", "h5", "h6", "blockquote", "pre", "ul", "ol", "table", "dt", "dd", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self.skipping, self.in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        elif tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
            if tag == "li":
                self.parts.append("- ")
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.parts.append("#" * int(tag[1]) + " ")

    def handle_startendtag(self, tag, attrs):
        if tag in ("br", "hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skipping:
            self.parts.append(data)

    def text(self):
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        out, blank = [], False
        for line in lines:
            if line in ("", "-", "#"):
                blank = bool(out)
                continue
            if blank:
                out.append("")
            out.append(line)
            blank = False
        return "\n".join(out)
