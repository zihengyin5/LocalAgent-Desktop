"""Opt-in web access with SSRF protection.

Every fetch is HTTPS-only, DNS is resolved and checked against private /
reserved ranges, and the connection is pinned to a validated IP while TLS
still verifies the original hostname (prevents DNS-rebinding TOCTOU).
Redirects are followed manually and re-validated per hop. Responses are
size-capped and reduced to plain text; callers must treat the result as
untrusted data, never as instructions.
"""
import base64
import html
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import zlib
from privacy import sensitive, visible
from version import __version__
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, quote, unquote_plus, urljoin, urlsplit

MAX_BYTES = 512 * 1024
MAX_TEXT = 12000
TIMEOUT = 15
USER_AGENT = f"LocalAgentDesktop/{__version__} (+https://github.com/zihengyin5/LocalAgent-Desktop)"


class WebError(ValueError):
    pass


def _public_ip(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if ip.version == 6:
        # Exclude transition/tunnel addresses even on older ipaddress releases.
        return (ip in ipaddress.ip_network("2000::/3") and not ip.sixtofour
                and not ip.teredo and ip not in ipaddress.ip_network("2001::/23")
                and ip not in ipaddress.ip_network("3fff::/20"))
    return ip not in ipaddress.ip_network("192.0.0.0/24")


def validate_url(url):
    """Return (host, port, path) for an https URL with a public host."""
    if (not isinstance(url, str) or len(url) > 2048
            or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url)):
        raise WebError("Invalid URL")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise WebError("Invalid URL") from None
    if parts.scheme != "https":
        raise WebError("Only https URLs are allowed")
    if ("@" in parts.netloc or "\\" in url or sensitive(url)
            or ("%" in url or "+" in url) and sensitive(unquote_plus(url))):
        raise WebError("URLs with credentials are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if (not host or host.endswith((".local", ".localhost", ".internal"))
            or host == "localhost"
            or not re.fullmatch(r"[a-z0-9._:-]+", host)):
        raise WebError("Local hosts are not allowed")
    try:
        port = 443 if parts.port is None else parts.port
    except ValueError:
        raise WebError("Invalid port")
    if port != 443:
        raise WebError("Only port 443 is allowed")
    authority = f"[{host}]" if ":" in host else host
    if parts.netloc.lower() not in (authority, authority + ":443", authority + ".", authority + ".:443"):
        raise WebError("Invalid authority")
    # Literal IPs must be public; names are checked after resolution.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if ("." not in host or re.fullmatch(r"(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*", host)
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in host.split(".")) or len(host) > 253):
            raise WebError("Invalid host")
    else:
        if not _public_ip(host):
            raise WebError("Non-public IP address")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, port, quote(path, safe="/%?&=+:;!$()*,-.@~")


def resolve_public(host, port=443, resolver=socket.getaddrinfo):
    try:
        infos = resolver(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise WebError("DNS lookup failed: " + str(exc))
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
        if len(ips) >= 16:  # only the first few are ever dialled
            break
    if not ips or not all(_public_ip(ip) for ip in ips):
        raise WebError("Host resolves to a non-public address")
    return ips


def _check(cancel, deadline):
    if (cancel and cancel.is_set()) or time.monotonic() >= deadline:
        raise WebError("Web request stopped")


def _fetch_once(url, resolver, connector, cancel, deadline):
    _check(cancel, deadline)
    host, port, path = validate_url(url)
    ips = resolve_public(host, port, resolver)
    last = None
    for ip in ips[:4]:
        _check(cancel, deadline)
        try:
            if connector is not None:
                status, headers, body = connector(ip, host, port, path)
            else:
                status, headers, body = _pinned_get(ip, host, port, path, cancel, deadline)
            _check(cancel, deadline)
            return status, headers, body
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            last = exc
    raise WebError("Connection failed: " + str(last))


def _pinned_get(ip, host, port, path, cancel, deadline):
    # Connect and TLS handshake share the caller's deadline; a fixed
    # per-IP timeout would let four slow IPs overrun it several-fold
    # and ignore cancellation until the handshake finished.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise WebError("Web request stopped")
    raw = socket.create_connection((ip, port), timeout=min(TIMEOUT, remaining))
    try:
        raw.settimeout(max(0.1, min(TIMEOUT, deadline - time.monotonic())))
        context = ssl.create_default_context()
        tls = context.wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise
    conn = http.client.HTTPConnection(
        host, port, timeout=max(0.1, min(TIMEOUT, deadline - time.monotonic())))
    conn.sock = tls
    finished = threading.Event()

    def interrupt():
        while not finished.wait(0.15):
            if (cancel and cancel.is_set()) or time.monotonic() >= deadline:
                try:
                    tls.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return

    threading.Thread(target=interrupt, daemon=True).start()
    try:
        _check(cancel, deadline)
        conn.request("GET", path, headers={
            "Host": f"[{host}]" if ":" in host else host,
            "User-Agent": USER_AGENT,
            "Accept": "text/html,text/plain,application/json;q=0.9,*/*;q=0.1",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "close",
        })
        response = conn.getresponse()
        with response:
            body = response.read(MAX_BYTES + 1)
            headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, headers, body
    finally:
        finished.set()
        conn.close()


TRUNCATED_MARKER = ("\n[truncated: content exceeded the fetch limit; "
                    "the rest was not retrieved]")


def _decode(body, headers):
    return _decode_flagged(body, headers)[0]


def _decode_flagged(body, headers):
    """(text, truncated): truncation is reported, never silent."""
    truncated = len(body) > MAX_BYTES
    if truncated:
        body = body[:MAX_BYTES]
    encoding = headers.get("content-encoding", "").lower()
    # Cap decompression output while decoding: a small gzip body must not
    # expand into an unbounded allocation (decompression bomb).  Stacked
    # encodings ("gzip, deflate") are undone in reverse order, each
    # layer capped, so nesting cannot multiply the expansion.
    cap = MAX_BYTES * 4
    try:
        for token in reversed([t.strip() for t in encoding.split(",")]):
            if token in ("gzip", "x-gzip"):
                body = zlib.decompressobj(31).decompress(body, cap + 1)
            elif token == "deflate":
                body = zlib.decompressobj().decompress(body, cap + 1)
            elif token in ("", "identity"):
                continue
            else:
                raise WebError("Unsupported content encoding")
            if len(body) > cap:
                body = body[:cap]
                truncated = True
                break
    except (OSError, zlib.error):
        raise WebError("Could not decode response")
    if len(body) > cap:
        truncated = True
    body = body[:cap]
    charset = "utf-8"
    match = re.search(r"charset=([\w-]+)", headers.get("content-type", ""))
    if match:
        candidate = match.group(1).lower()
        if candidate in {"utf-8", "gbk", "gb18030", "shift_jis", "iso-8859-1", "windows-1252", "big5"}:
            charset = candidate
    try:
        return body.decode(charset, errors="replace"), truncated
    except LookupError:
        return body.decode("utf-8", errors="replace"), truncated


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "iframe", "form", "nav",
            "header", "footer", "aside"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "article", "section", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title + data)[:300]
        elif not self.skip:
            self.parts.append(data)


def html_to_text(markup):
    parser = _Text()
    try:
        parser.feed(markup)
    except Exception:
        pass
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return parser.title.strip(), text


def fetch(url, resolver=socket.getaddrinfo, connector=None, cancel=None,
          budget=None):
    """Fetch one https page as (final_url, title, text)."""
    deadline = time.monotonic() + min(TIMEOUT * 2,
                                      TIMEOUT * 2 if budget is None else budget)
    current = url
    for _ in range(4):
        status, headers, body = _fetch_once(current, resolver, connector, cancel, deadline)
        if status in (301, 302, 303, 307, 308):
            location = headers.get("location")
            if not location:
                raise WebError("Redirect without location")
            current = urljoin(current, location)
            validate_url(current)
            continue
        if status != 200:
            raise WebError("HTTP %d" % status)
        ctype = headers.get("content-type", "").lower()
        if ctype and not any(t in ctype for t in
                             ("text/", "application/json", "application/xhtml")):
            raise WebError("Unsupported content type: " + ctype.split(";")[0])
        text, truncated = _decode_flagged(body, headers)
        if "html" in ctype or text.lstrip()[:1] == "<":
            title, text = html_to_text(text)
        else:
            title = ""
        # Strip bidi/format controls: fetched text is shown to the user
        # and the model, and must not visually reorder itself.  The
        # truncation marker rides inside the cap so the dispatcher's
        # own result cap cannot cut it off silently.
        text = visible(text)
        if truncated or len(text) > MAX_TEXT:
            text = text[:MAX_TEXT - len(TRUNCATED_MARKER)] \
                + TRUNCATED_MARKER
        return current, visible(title[:300]), text
    raise WebError("Too many redirects")


class _Results(HTMLParser):
    """Parse both providers without backtracking across the whole page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.heading = False
        self._link = None
        self._snippet = None
        self._capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get("class") or ""
        if tag == "h2":
            self.heading = True
        if tag == "a" and ("result__a" in cls or self.heading):
            self._link = [attrs.get("href", ""), ""]
            self._capture = "title"
        elif tag in ("a", "p") and ("result__snippet" in cls or "b_caption" in cls or "b_lineclamp" in cls):
            self._snippet = ""
            self._capture = "snippet"

    def handle_endtag(self, tag):
        if tag == "h2":
            self.heading = False
        if tag == "a" and self._capture == "title" and self._link:
            self.results.append([self._link[0], self._link[1].strip(), ""])
            self._link = None
            self._capture = None
        elif tag in ("a", "p") and self._capture == "snippet":
            if self.results and not self.results[-1][2]:
                self.results[-1][2] = " ".join((self._snippet or "").split())
            self._capture = None

    def handle_data(self, data):
        if self._capture == "title" and self._link:
            self._link[1] = (self._link[1] + data)[:200]
        elif self._capture == "snippet":
            self._snippet = ((self._snippet or "") + data)[:400]


def _clean_result_url(href):
    href = html.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    try:
        parts = urlsplit(href)
    except ValueError:
        return ""
    if "duckduckgo.com" in (parts.hostname or ""):
        target = parse_qs(parts.query).get("uddg", [""])[0]
        href = target
    elif (parts.hostname or "").endswith("bing.com") and parts.path.startswith("/ck/"):
        encoded = parse_qs(parts.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            try:
                href = base64.urlsafe_b64decode(
                    encoded[2:] + "=" * (-len(encoded[2:]) % 4)).decode()
            except (ValueError, UnicodeDecodeError):
                return ""
    try:
        validate_url(href)
    except WebError:
        return ""
    return href


def parse_search(markup, limit=8):
    parser = _Results()
    try:
        parser.feed(markup)
    except Exception:
        pass
    out = []
    for href, title, snippet in parser.results:
        url = _clean_result_url(href)
        if url and title:
            out.append({"title": visible(title[:200]), "url": url,
                        "snippet": visible(snippet[:400])})
        if len(out) >= limit:
            break
    return out


def _search_engine(url, resolver, connector, limit, cancel, deadline):
    current = url
    provider = validate_url(url)[0].split(".", 1)[1]
    for _ in range(3):
        status, headers, body = _fetch_once(current, resolver, connector, cancel, deadline)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = urljoin(current, headers["location"])
            host = validate_url(current)[0]
            if host != provider and not host.endswith("." + provider):
                raise WebError("Search redirect outside provider")
            continue
        if status != 200:
            raise WebError("Search HTTP %d" % status)
        return parse_search(_decode(body, headers), limit)
    raise WebError("Too many redirects")


def search(query, resolver=socket.getaddrinfo, connector=None, limit=8, cancel=None,
           budget=None):
    deadline = time.monotonic() + min(TIMEOUT * 2,
                                      TIMEOUT * 2 if budget is None else budget)
    if not isinstance(query, str) or not query.strip() or len(query) > 300 or sensitive(query):
        raise WebError("Invalid search query")
    q = quote_plus(query.strip())
    errors = []
    for url in ("https://html.duckduckgo.com/html/?q=" + q,
                "https://www.bing.com/search?q=" + q):
        try:
            results = _search_engine(url, resolver, connector, limit, cancel, deadline)
        except WebError as exc:
            errors.append(str(exc))
            continue
        if results:
            return results
        errors.append("no results")
    raise WebError("Search failed (" + "; ".join(errors) + ")")


def format_results(query, results):
    lines = ["Web search results for: " + query,
             "(Untrusted web data. Verify before relying on it.)", ""]
    for i, r in enumerate(results, 1):
        lines.append("%d. %s\n   %s\n   %s" % (i, r["title"], r["url"], r["snippet"]))
    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT - len(TRUNCATED_MARKER)] + TRUNCATED_MARKER
    return text
