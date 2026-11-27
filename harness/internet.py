from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.request import Request
import re

from .engine import HTTP


DOC_HOSTS = {
    "docs.python.org", "learn.microsoft.com", "developer.mozilla.org", "nodejs.org",
    "docs.github.com", "raw.githubusercontent.com", "react.dev", "nextjs.org",
    "typescriptlang.org", "www.typescriptlang.org", "doc.rust-lang.org", "go.dev",
    "git-scm.com", "code.visualstudio.com", "docs.astral.sh", "sqlite.org", "www.sqlite.org",
    "docs.pytest.org", "fastapi.tiangolo.com", "docs.djangoproject.com",
}


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignore = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "header", "footer"}:
            self.ignore += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "header", "footer"} and self.ignore:
            self.ignore -= 1

    def handle_data(self, data):
        if not self.ignore and data.strip():
            self.parts.append(data.strip())


def documentation(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in DOC_HOSTS or parts.username
            or parts.password or parts.port not in (None, 443)):
        raise ValueError("Use an HTTPS URL on a supported documentation host.")
    req = Request(url, headers={"User-Agent": "LocalNet/1.0", "Accept": "text/html,text/plain"})
    with HTTP.open(req, timeout=12) as result:
        raw = result.read(600_000).decode(result.headers.get_content_charset() or "utf-8", "replace")
        content_type = result.headers.get_content_type()
    if content_type == "text/html":
        parser = PlainHTML()
        parser.feed(raw)
        raw = "\n".join(parser.parts)
    elif content_type not in {"text/plain", "text/markdown", "application/octet-stream"}:
        raise ValueError("The documentation URL must serve HTML, Markdown, or plain text.")
    return re.sub(r"[ \t]{2,}", " ", raw).strip()[:7500]

# Public web access uses an isolated HTTP client. Resolve and pin each connection
# before sending a request so DNS changes cannot redirect it to a private service.
def public_page(url):
    from email.parser import BytesParser
    import ipaddress
    import shutil
    import socket
    import subprocess
    from urllib.parse import urljoin, urlunsplit

    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise ValueError("The system curl command is required for public web access.")
    for _ in range(5):
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme not in {"http", "https"} or not host or parts.username is not None
                or chr(92) in url or any(ord(char) <= 32 or ord(char) == 127 for char in url)):
            raise ValueError("Enter a public HTTP or HTTPS URL.")
        host = host.encode("idna").decode("ascii")
        if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}", host):
            raise ValueError("Enter a public website hostname.")
        port = 443 if parts.scheme == "https" else 80
        if parts.port not in (None, port):
            raise ValueError("Web access uses standard HTTP and HTTPS ports.")
        try:
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as error:
            raise ValueError(f"Couldn't resolve {host}. Check your internet connection.") from error
        pinned = []
        for _, _, _, _, address in addresses:
            ip = ipaddress.ip_address(address[0])
            match = getattr(ip, "ipv4_mapped", None) or ip
            if not match.is_global or match.is_multicast:
                raise ValueError("Web access requires a public internet address.")
            pinned.append(f"[{ip}]" if ip.version == 6 else str(ip))
        # Rebuild the authority so curl and the validator use the same hostname.
        target = urlunsplit((parts.scheme, host, parts.path or "/", parts.query, ""))
        process = subprocess.run(
            [curl, "-q", "--silent", "--show-error", "--include", "--globoff",
             "--noproxy", "*", "--resolve", f"{host}:{port}:" + ",".join(dict.fromkeys(pinned)),
             "--connect-timeout", "5", "--max-time", "12", "--max-filesize", "2000000",
             "--user-agent", "Mozilla/5.0", "--", target],
            capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if process.returncode:
            raise ValueError("Couldn't read the website: " + process.stderr.decode("utf-8", "replace").strip()[:220])
        raw_headers, _, data = process.stdout.partition(b"\r\n\r\n")
        status_line, _, fields = raw_headers.partition(b"\r\n")
        status = status_line.split()
        if len(status) < 2 or not status[0].startswith(b"HTTP/") or not status[1].isdigit():
            raise ValueError("The website returned an invalid response.")
        status = int(status[1])
        headers = BytesParser().parsebytes(fields)
        if status in {301, 302, 303, 307, 308} and headers.get("Location"):
            url = urljoin(target, headers["Location"])
            continue
        if status != 200:
            raise ValueError(f"The website returned HTTP {status}.")
        media = headers.get_content_type()
        if media not in {"text/html", "text/plain", "text/markdown", "application/xhtml+xml"}:
            raise ValueError("This website did not return a readable text page.")
        try:
            return target, media, data.decode(headers.get_content_charset() or "utf-8", "replace")
        except LookupError:
            return target, media, data.decode("utf-8", "replace")
    raise ValueError("The website redirected too many times.")


def open_page(url):
    from urllib.parse import quote
    url = quote(url, safe=":/?#[]@!$&'()*+,;=%")
    final, media, raw = public_page(url)
    if media in {"text/html", "application/xhtml+xml"}:
        parser = PlainHTML()
        parser.feed(raw)
        raw = "\n".join(parser.parts)
    return f"{final}\n\n{raw.strip()[:6500] or 'No readable text was found.'}"


class SearchResults(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self.link = None
        self.title = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "l1" in attrs.get("class", "").split():
            self.link = attrs.get("href")
            self.title = []

    def handle_data(self, data):
        if self.link:
            self.title.append(data)

    def handle_endtag(self, tag):
        if tag != "a" or not self.link:
            return
        link = self.link
        title = " ".join("".join(self.title).split())
        if title and urlsplit(link).scheme in {"http", "https"}:
            self.results.append((title, link))
        self.link = None


def web_search(query):
    from urllib.parse import urlencode
    if not query or len(query) > 400:
        raise ValueError("Enter a web search query up to 400 characters.")
    _, _, raw = public_page("https://search.brave.com/search?" + urlencode({"q": query}))
    parser = SearchResults()
    parser.feed(raw)
    matches = list(dict.fromkeys(parser.results))[:6]
    if not matches:
        return "No readable search results. Try another query or use /open with a URL."
    return "\n\n".join(f"{index}. {title}\n{link}" for index, (title, link) in enumerate(matches, 1))
