from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
from ipaddress import ip_address
import os
import socket
import ssl
import subprocess
import sys
from urllib.parse import unquote, urljoin, urlsplit


class PageText(HTMLParser):
    ignored = {"script", "style", "noscript", "svg", "template", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored:
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


class PublicConnection(HTTPSConnection):
    def connect(self):
        # Resolve once and connect only to a public address. TLS still checks the publisher's hostname.
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        proxy = urlsplit(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "")
        if proxy.hostname and proxy.port:
            host = self.host.casefold().rstrip(".")
            try:
                literal = ip_address(host)
            except ValueError:
                literal = None
            if host == "localhost" or host.endswith((".local", ".internal")) or (
                    literal is not None and not literal.is_global):
                raise OSError("The source has no reachable public HTTPS address")
        else:
            public = [address for _, _, _, _, address in addresses
                      if (ip := ip_address(address[0])).is_global and not ip.is_multicast
                      and not ip.is_reserved and not ip.is_loopback and not ip.is_link_local]
            if not public:
                raise OSError("The source has no reachable public HTTPS address")
        if proxy.hostname and proxy.port:
            raw = socket.create_connection((proxy.hostname, proxy.port), timeout=self.timeout)
            try:
                auth = ""
                if proxy.username:
                    import base64

                    token = f"{unquote(proxy.username)}:{unquote(proxy.password or '')}".encode()
                    auth = "Proxy-Authorization: Basic " + base64.b64encode(token).decode() + "\r\n"
                raw.sendall(f"CONNECT {self.host}:{self.port} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\n{auth}\r\n".encode())
                response = b""
                while b"\r\n\r\n" not in response:
                    chunk = raw.recv(4096)
                    if not chunk:
                        raise OSError("The proxy closed the source connection")
                    response += chunk
                if b" 200 " not in response.split(b"\r\n", 1)[0]:
                    raise OSError("The proxy refused the source connection")
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError:
                raw.close()
                raise
        last_error = None
        for family, kind, proto, _, address in addresses:
            ip = ip_address(address[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
                continue
            raw = socket.socket(family, kind, proto)
            try:
                raw.settimeout(self.timeout)
                raw.connect(address)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError as error:
                raw.close()
                last_error = error
        raise OSError("The source has no reachable public HTTPS address") from last_error


@lru_cache(maxsize=1)
def publisher_tls():
    context = ssl.create_default_context()
    if sys.platform == "darwin" and not context.get_ca_certs():
        # A standalone macOS Python may have no bundled OpenSSL trust store.
        roots = subprocess.check_output([
            "/usr/bin/security", "find-certificate", "-a", "-p",
            "/System/Library/Keychains/SystemRootCertificates.keychain",
        ], timeout=5)
        context.load_verify_locations(cadata=roots.decode("ascii"))
    return context


def read_source(url):
    for _ in range(3):
        location = urlsplit(url)
        if (location.scheme != "https" or not location.hostname or location.username is not None
                or location.port not in (None, 443) or len(url) > 1000):
            return None
        path = location.path or "/"
        if location.query:
            path += "?" + location.query
        connection = PublicConnection(location.hostname, timeout=10, context=publisher_tls())
        try:
            connection.request("GET", path, headers={"Accept": "text/html, text/plain", "User-Agent": "Babu/1.0"})
            response = connection.getresponse()
            redirect = response.getheader("Location")
            if response.status in (301, 302, 303, 307, 308) and redirect:
                url = urljoin(url, redirect)
                continue
            if response.status != 200:
                return None
            content_type = response.headers.get_content_type()
            if content_type not in ("text/html", "text/plain"):
                return None
            data = response.read(300_000).decode(response.headers.get_content_charset() or "utf-8", errors="replace")
            if content_type == "text/html":
                parser = PageText()
                parser.feed(data)
                data = " ".join(parser.parts)
            excerpt = " ".join(data.split())[:4500]
            if excerpt:
                return {"url": url, "excerpt": excerpt}
            return None
        finally:
            connection.close()
    return None


def read_sources(urls):
    sources = []
    hosts = set()
    for url in dict.fromkeys(urls):
        try:
            source = read_source(url)
        except (OSError, HTTPException, LookupError, UnicodeError, ValueError, subprocess.SubprocessError):
            continue
        if source:
            host = urlsplit(source["url"]).hostname
            if host not in hosts:
                hosts.add(host)
                sources.append(source)
    return sources
