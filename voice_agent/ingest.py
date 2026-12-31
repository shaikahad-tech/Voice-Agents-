"""Reads a business's own documents into its passages, outside any call: `python -m voice_agent.ingest BUSINESS`.

Every document is untrusted. Only listed sources are read, private network addresses are refused, and passages that give orders are held back.
"""

import argparse
import hashlib
import http.client
import io
import ipaddress
import re
import socket
import ssl
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from voice_agent.config import ROOT
from voice_agent.guards import planted
from voice_agent.knowledge import terms
from voice_agent.store import Passage, Store

MAX_BYTES, MAX_PAGES, MAX_REDIRECTS, WAIT_S = 5_000_000, 200, 3, 10
NAT64 = ipaddress.ip_network("64:ff9b::/96")  # can stand for any IPv4 address, private ones too
MAX_PASSAGE = 480  # characters: two of these are about 240 tokens
SKIP = {"script", "style", "noscript", "template", "svg", "head", "nav", "footer", "form", "iframe"}
BLOCK = {"p", "div", "li", "tr", "br", "section", "article", "table", "ul", "ol", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6"}
VOID = {"br", "img", "input", "hr", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "track", "param"}
HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)|font-size\s*:\s*[01](?:\.\d+)?(?:px|pt|em|%|\s*(?:;|$))|(?<![-\w])color\s*:\s*(?:#fff(?:fff)?\b|white|transparent|rgba?\(\s*255\s*,\s*255\s*,\s*255)|(?<![-\w])(?:left|top|text-indent)\s*:\s*-\d{3,}", re.I)


class IngestError(Exception):
    pass


class _Text(HTMLParser):
    """shortcut: styles in separate files are not read, so text hidden by one is taken in. planted() still checks it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._open, self._style, self._hidden = [], [], False, set()

    def handle_starttag(self, tag, attrs):
        a, self._style = dict(attrs), tag == "style"
        hidden = tag in SKIP or "hidden" in a or a.get("aria-hidden") == "true" or HIDDEN.search(a.get("style") or "") \
            or self._hidden & {*(a.get("class") or "").split(), f"#{a.get('id')}"}
        if tag not in VOID:
            self._open.append((tag, bool(hidden) or bool(self._open and self._open[-1][1])))
        if tag in BLOCK:
            self.parts.append("\n# " if tag[0] == "h" and tag[1:].isdigit() else "\n")

    def handle_endtag(self, tag):
        for i in range(len(self._open) - 1, -1, -1):
            if self._open[i][0] == tag:
                del self._open[i:]
                break
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._style:
            for names, rules in re.findall(r"([^{}]+)\{([^{}]*)\}", data):
                if HIDDEN.search(rules):
                    self._hidden |= {n if n[0] == "#" else n[1:] for n in re.findall(r"[.#][\w-]+", names)}
        if not (self._open and self._open[-1][1]):
            self.parts.append(re.sub(r"\s+", " ", data))


def html_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    p.close()
    return "".join(p.parts)


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IngestError("the PDF is password protected")
        if len(reader.pages) > MAX_PAGES:
            raise IngestError(f"the PDF has more than {MAX_PAGES} pages")
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except IngestError:
        raise
    except Exception as e:  # the library raises many kinds for broken files
        raise IngestError(f"the PDF cannot be read ({type(e).__name__})") from None
    if len(re.findall(r"\w", text)) < 20:
        raise IngestError("the PDF holds no readable text; it may be a scan")
    return text


def public_address(host: str, port: int) -> str:
    """An address of this host that is safe to connect to. The connection uses this very address, so a second lookup cannot change it."""
    try:
        found = {i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError:
        raise IngestError(f"{host} cannot be found") from None
    for a in found:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None) or getattr(ip, "is_site_local", False) or (ip.version == 6 and ip in NAT64):
            raise IngestError(f"{host} is a private or local address")
    return sorted(found, key=lambda a: ":" in a)[0]


def _connect(url):
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        raise IngestError("the address has a wrong port") from None
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise IngestError("only plain http and https addresses can be read")
    port = port or (443 if u.scheme == "https" else 80)
    sock = socket.create_connection((public_address(u.hostname, port), port), WAIT_S)
    if u.scheme == "https":
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
    c = http.client.HTTPConnection(u.hostname, port, timeout=WAIT_S)
    c.sock = sock
    return c, (u.path or "/") + (f"?{u.query}" if u.query else "")


def fetch(url: str) -> tuple[str, bytes]:
    """(content type, body)"""
    for _ in range(MAX_REDIRECTS + 1):
        try:
            c, path = _connect(url)
            try:
                c.request("GET", path, headers={"User-Agent": "voice-agent-ingest", "Accept": "text/html, text/plain, application/pdf"})
                r = c.getresponse()
                if r.status in (301, 302, 303, 307, 308):
                    url = urljoin(url, r.getheader("Location") or "")
                    continue
                if r.status != 200:
                    raise IngestError(f"the server answered {r.status}")
                body = r.read(MAX_BYTES + 1)
            finally:
                c.close()
        except (OSError, http.client.HTTPException) as e:
            raise IngestError(f"could not be read ({type(e).__name__})") from None
        if len(body) > MAX_BYTES:
            raise IngestError("the page is too large")
        return (r.getheader("Content-Type") or "").split(";")[0].strip().lower(), body
    raise IngestError("too many redirects")


def read(source: str, folder: Path) -> str:
    if re.match(r"[a-z]+://", source, re.I):
        kind, body = fetch(source)
    else:
        path = (folder / source).resolve()
        if not path.is_relative_to(folder.resolve()):
            raise IngestError("the file is outside the business's folder")
        try:
            if path.stat().st_size > MAX_BYTES:
                raise IngestError("the file is too large")
            body = path.read_bytes()
        except OSError as e:
            raise IngestError(f"cannot be opened ({type(e).__name__})") from None
        kind = {".pdf": "application/pdf", ".html": "text/html", ".htm": "text/html", ".txt": "text/plain", ".md": "text/plain"}.get(path.suffix.lower(), "")
    if kind == "application/pdf" or body[:5] == b"%PDF-":
        return pdf_text(body)
    text = body.decode("utf-8", "replace")
    if kind == "text/html":
        text = html_text(text)
    elif kind != "text/plain":
        raise IngestError(f"cannot read this kind of file: {kind or 'unknown'}")
    if not re.search(r"\w", text):
        raise IngestError("it holds no text")
    return text


def split(text: str, source: str) -> list[Passage]:
    """Passages of whole sentences, each under its heading. A heading is a line starting with #."""
    out, section, buffer = [], "", ""

    def flush():
        nonlocal buffer
        if re.search(r"\w", buffer):
            out.append(Passage(source, section, buffer.strip()))
        buffer = ""

    for block in re.split(r"\n\s*\n|\n(?=#)", text.replace("\r", "")):
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in block.split("\n")]
        if lines and lines[0].startswith("#"):
            flush()
            section = lines.pop(0).strip("# ")
        flush()
        body = " ".join(ln for ln in lines if ln)
        for s in re.split(r"(?<=[.!?])\s+", body):
            s = re.sub(r"</?\s*reference\s*>", "", s, flags=re.I)  # the marker around passages in the prompt
            for piece in [s[i : i + MAX_PASSAGE] for i in range(0, len(s), MAX_PASSAGE)]:
                if len(buffer) + len(piece) > MAX_PASSAGE:
                    flush()
                buffer += piece + " "
    flush()
    return out


def ingest(store: Store, sources: list[str], folder: Path) -> dict:
    """All or nothing: one unreadable source leaves the old version in use."""
    passages, errors = [], []
    for s in sources:
        try:
            passages += split(read(s, folder), s)
        except IngestError as e:
            errors.append(f"{s}: {e}")
    if errors:
        raise IngestError("; ".join(errors))
    passages = list(dict.fromkeys(passages))
    held = {p.text for p in passages if planted(p.text) or planted(p.section)}
    version = store.replace_passages([(p, hashlib.sha256(p.text.encode()).hexdigest()) for p in passages],
                                     [" ".join(terms(f"{p.section} {p.text}")) for p in passages], held)
    return {"version": version, "passages": len(passages), "held": sorted(held)}


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("business")
    a.add_argument("--data", type=Path, default=ROOT / "data/business")
    a = a.parse_args()
    path = ROOT / f"businesses/{a.business}.toml"
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", a.business) or not path.exists():
        sys.exit(f"no business {a.business!r}")
    store = Store(a.business, a.data)
    store.setup()
    try:
        done = ingest(store, tomllib.loads(path.read_text()).get("sources", []), ROOT / "knowledge" / a.business)
    except IngestError as e:
        sys.exit(f"nothing changed: {e}")
    print(f"version {done['version']}: {done['passages']} passages, {len(done['held'])} held back")
    for text in done["held"]:
        print(f"  HELD, it gives the assistant orders: {text[:120]!r}")


if __name__ == "__main__":
    main()
