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
import zlib
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlsplit

MAX_BYTES = 512 * 1024
MAX_TEXT = 12000
TIMEOUT = 15
USER_AGENT = "LocalAgentDesktop/0.5 (+https://github.com/zihengyin5/LocalAgent-Desktop)"


class WebError(ValueError):
    pass


def _public_ip(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    # 198.18.0.0/15 is the benchmarking range; fake-IP proxies (common on
    # user machines) resolve public names into it. It is not a LAN range.
    if ip in ipaddress.ip_network("198.18.0.0/15"):
        return True
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified
    )


def validate_url(url):
    """Return (host, port, path) for an https URL with a public host."""
    if (not isinstance(url, str) or len(url) > 2048
            or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url)):
        raise WebError("Invalid URL")
    parts = urlsplit(url.strip())
    if parts.scheme != "https":
        raise WebError("Only https URLs are allowed")
    if parts.username or parts.password:
        raise WebError("URLs with credentials are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if (not host or host.endswith((".local", ".localhost", ".internal"))
            or host == "localhost"
            or not re.fullmatch(r"[a-z0-9._:-]+", host)):
        raise WebError("Local hosts are not allowed")
    try:
        port = parts.port or 443
    except ValueError:
        raise WebError("Invalid port")
    if port != 443:
        raise WebError("Only port 443 is allowed")
    # Literal IPs must be public; names are checked after resolution.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not _public_ip(host):
            raise WebError("Non-public IP address")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, port, path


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
    if not ips or not all(_public_ip(ip) for ip in ips):
        raise WebError("Host resolves to a non-public address")
    return ips


def _fetch_once(url, resolver=socket.getaddrinfo, connector=None):
    host, port, path = validate_url(url)
    ips = resolve_public(host, port, resolver)
    last = None
    for ip in ips[:4]:
        try:
            if connector is not None:
                status, headers, body = connector(ip, host, port, path)
            else:
                status, headers, body = _pinned_get(ip, host, port, path)
            return status, headers, body
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            last = exc
    raise WebError("Connection failed: " + str(last))


def _pinned_get(ip, host, port, path):
    raw = socket.create_connection((ip, port), timeout=TIMEOUT)
    try:
        context = ssl.create_default_context()
        tls = context.wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise
    conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
    conn.sock = tls
    try:
        conn.request("GET", path, headers={
            "Host": host,
            "User-Agent": USER_AGENT,
            "Accept": "text/html,text/plain,application/json;q=0.9,*/*;q=0.1",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "close",
        })
        response = conn.getresponse()
        body = response.read(MAX_BYTES + 1)
        headers = {k.lower(): v for k, v in response.getheaders()}
        return response.status, headers, body
    finally:
        conn.close()


def _decode(body, headers):
    if len(body) > MAX_BYTES:
        body = body[:MAX_BYTES]
    encoding = headers.get("content-encoding", "").lower()
    # Cap decompression output while decoding: a small gzip body must not
    # expand into an unbounded allocation (decompression bomb).
    cap = MAX_BYTES * 4
    try:
        if "gzip" in encoding:
            body = zlib.decompressobj(31).decompress(body, cap + 1)
        elif "deflate" in encoding:
            body = zlib.decompressobj().decompress(body, cap + 1)
    except (OSError, zlib.error):
        raise WebError("Could not decode response")
    body = body[:cap]
    charset = "utf-8"
    match = re.search(r"charset=([\w-]+)", headers.get("content-type", ""))
    if match:
        charset = match.group(1)
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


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
            self.title += data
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


def fetch(url, resolver=socket.getaddrinfo, connector=None):
    """Fetch one https page as (final_url, title, text)."""
    current = url
    for _ in range(4):
        status, headers, body = _fetch_once(current, resolver, connector)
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
        text = _decode(body, headers)
        if "html" in ctype or text.lstrip()[:1] == "<":
            title, text = html_to_text(text)
        else:
            title = ""
        return current, title, text[:MAX_TEXT]
    raise WebError("Too many redirects")


class _Results(HTMLParser):
    """DuckDuckGo html + Bing result extraction."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self._link = None
        self._snippet = None
        self._capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get("class", "")
        if tag == "a" and ("result__a" in cls or self._in_bing_title(attrs)):
            self._link = [attrs.get("href", ""), ""]
            self._capture = "title"
        elif tag in ("a", "p") and ("result__snippet" in cls or "b_caption" in cls):
            self._snippet = ""
            self._capture = "snippet"

    def _in_bing_title(self, attrs):
        return False

    def handle_endtag(self, tag):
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
            self._link[1] += data
        elif self._capture == "snippet":
            self._snippet = (self._snippet or "") + data


def _clean_result_url(href):
    href = html.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    parts = urlsplit(href)
    if "duckduckgo.com" in (parts.hostname or ""):
        target = parse_qs(parts.query).get("uddg", [""])[0]
        href = unquote(target)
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


def _parse_bing(markup, limit):
    titles = re.findall(r'<h2[^>]*><a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                        markup, re.S)
    snippets = re.findall(r'<p[^>]*class="b_lineclamp[^"]*"[^>]*>(.*?)</p>',
                          markup, re.S)
    out = []
    for i, (href, title) in enumerate(titles):
        url = _clean_result_url(href)
        title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        snippet = ""
        if i < len(snippets):
            snippet = html.unescape(
                re.sub(r"<[^>]+>", "", snippets[i])).strip()
        if url and title:
            out.append({"title": title[:200], "url": url,
                        "snippet": snippet[:400]})
        if len(out) >= limit:
            break
    return out


def parse_search(markup, limit=8):
    bing = _parse_bing(markup, limit)
    if bing:
        return bing
    parser = _Results()
    try:
        parser.feed(markup)
    except Exception:
        pass
    out = []
    for href, title, snippet in parser.results:
        url = _clean_result_url(href)
        if url and title:
            out.append({"title": title[:200], "url": url,
                        "snippet": snippet[:400]})
        if len(out) >= limit:
            break
    return out


def _search_engine(url, resolver, connector, limit):
    current = url
    for _ in range(3):
        status, headers, body = _fetch_once(current, resolver, connector)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = urljoin(current, headers["location"])
            validate_url(current)
            continue
        if status != 200:
            raise WebError("Search HTTP %d" % status)
        return parse_search(_decode(body, headers), limit)
    raise WebError("Too many redirects")


def search(query, resolver=socket.getaddrinfo, connector=None, limit=8):
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        raise WebError("Invalid search query")
    q = quote_plus(query.strip())
    errors = []
    for url in ("https://html.duckduckgo.com/html/?q=" + q,
                "https://www.bing.com/search?q=" + q):
        try:
            results = _search_engine(url, resolver, connector, limit)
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
    return "\n".join(lines)[:MAX_TEXT]
