"""Allowlisted, DNS-pinned HTTP(S) source fetches without ambient credentials."""
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
import http.client
import ipaddress
import os
import socket
import ssl
import tempfile
import time

from execution_lease import ExecutionBusy, FileLock, atomic_json
from ._common import inside, read_json, sha256

DEFAULT_ALLOWLIST = frozenset((
    "doi.org", "dx.doi.org", "api.crossref.org", "api.unpaywall.org", "api.openalex.org",
    "arxiv.org", "export.arxiv.org", "europepmc.org", "pmc.ncbi.nlm.nih.gov",
    "eutils.ncbi.nlm.nih.gov", "openstd.samr.gov.cn", "std.samr.gov.cn", "www.mee.gov.cn",
    "www.stats.gov.cn", "data.stats.gov.cn",
))
MAX_BYTES = 20 * 1024 * 1024


class FetchError(ValueError):
    pass


def _validate_url(url, allowlist, resolver):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except (ValueError, UnicodeError) as exc:
        raise FetchError("Malformed source URL") from exc
    if parsed.scheme not in ("http", "https") or not host or parsed.username is not None or parsed.password is not None:
        raise FetchError("Only HTTP(S) URLs without embedded credentials are allowed")
    if port not in (80, 443):
        raise FetchError("Only standard HTTP(S) ports are allowed")
    if host not in allowlist and not any(entry.startswith("*.") and host.endswith(entry[1:]) for entry in allowlist):
        raise FetchError("Source domain is not allowlisted")
    try:
        addresses = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError("Source DNS resolution failed") from exc
    if not addresses:
        raise FetchError("Source DNS returned no addresses")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address[4][0])
        except (ValueError, IndexError, TypeError) as exc:
            raise FetchError("Invalid resolved address") from exc
        # ipv4_mapped prevents IPv6 wrappers bypassing IPv4 private-IP checks.
        effective = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
        if not effective.is_global:
            raise FetchError("Unsafe private, loopback, link-local or reserved address")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, "")), addresses


class _Response:
    def __init__(self, response, connection):
        self.response, self.connection = response, connection
        self.status, self.headers = response.status, response.headers

    def read(self, size):
        return self.response.read(size)

    def close(self):
        self.response.close()
        self.connection.close()


def _transport(url, addresses, *, timeout, headers):
    """Connect only to a validated numeric IP; HTTPS still verifies host/SNI."""
    parsed = urlsplit(url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection = http.client.HTTPConnection(host, port=port, timeout=timeout)
    sock = None
    try:
        last_error = None
        for address in addresses:
            try:
                sock = socket.socket(address[0], address[1], address[2])
                sock.settimeout(timeout)
                sock.connect(address[4])
                break
            except OSError as exc:
                if sock is not None:
                    sock.close()
                sock = None
                last_error = exc
        if sock is None:
            raise FetchError("Could not connect to validated source") from last_error
        if parsed.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        connection.sock = sock
        target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        connection.request("GET", target, headers=headers)
        return _Response(connection.getresponse(), connection)
    except Exception:
        if sock is not None:
            sock.close()
        connection.close()
        raise


def fetch_pdf(url: str, work_dir: Path, *, allowlist=None, max_bytes=MAX_BYTES,
              resolver=socket.getaddrinfo, transport=None, timeout_s=30, max_redirects=5) -> dict:
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 0 < max_bytes <= MAX_BYTES:
        raise FetchError("Source byte cap must be between 1 and 20 MiB")
    if timeout_s <= 0 or max_redirects < 0:
        raise FetchError("Invalid source timeout or redirect limit")
    allowlist = DEFAULT_ALLOWLIST if allowlist is None else frozenset(entry.lower().rstrip(".") for entry in allowlist)
    work_dir = Path(work_dir).resolve()
    sources = inside(work_dir, work_dir / "sources")
    transport = transport or _transport
    current = url
    headers = {"User-Agent": "TianGong-SourceFetcher/1", "Accept": "application/pdf, text/html, application/xhtml+xml",
               "Accept-Encoding": "identity"}
    for hop in range(max_redirects + 1):
        current, addresses = _validate_url(current, allowlist, resolver)
        response = transport(current, addresses, timeout=timeout_s, headers=dict(headers))
        try:
            response_headers = {key.lower(): value for key, value in response.headers.items()}
            if response.status in (301, 302, 303, 307, 308):
                if hop == max_redirects or not response_headers.get("location"):
                    raise FetchError("Source redirect limit or missing Location")
                current = urljoin(current, response_headers["location"])
                continue
            if response.status != 200:
                raise FetchError(f"Source returned HTTP {response.status}")
            content_type = response_headers.get("content-type", "").split(";", 1)[0].lower().strip()
            is_pdf = content_type == "application/pdf" or (content_type == "application/octet-stream" and urlsplit(current).path.lower().endswith(".pdf"))
            if not is_pdf and content_type not in ("text/html", "application/xhtml+xml"):
                raise FetchError("Source must be PDF or HTML")
            if response_headers.get("content-encoding", "identity").lower() not in ("identity", ""):
                raise FetchError("Encoded source bodies are not accepted")
            try:
                length = int(response_headers.get("content-length", "0"))
            except ValueError as exc:
                raise FetchError("Invalid Content-Length") from exc
            if length < 0 or length > max_bytes:
                raise FetchError("Source exceeds byte cap")
            body = bytearray()
            while True:
                chunk = response.read(min(65536, max_bytes + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise FetchError("Source exceeds byte cap")
            if not body or (length and len(body) != length):
                raise FetchError("Empty or incomplete source response")
        finally:
            response.close()
        break
    sources.mkdir(parents=True, exist_ok=True)
    digest = sha256(body)
    destination = inside(sources, sources / (digest + (".pdf" if is_pdf else ".html")))
    record = {"sha256": digest, "url": url, "final_url": current, "content_type": content_type,
              "bytes": len(body), "file": destination.name}
    lock = FileLock(work_dir, ["source-manifest"], directory=sources)
    deadline = time.monotonic() + 30
    while True:
        try:
            lock.__enter__()
            break
        except ExecutionBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
    try:
        manifest_path = inside(sources, sources / "sources-manifest.json")
        manifest = read_json(manifest_path) if manifest_path.exists() else {"sources": []}
        fd, name = tempfile.mkstemp(prefix=".source-", dir=sources)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        if record not in manifest["sources"]:
            manifest["sources"].append(record)
        atomic_json(manifest_path, manifest)
    finally:
        lock.__exit__(None, None, None)
    return {**record, "path": str(destination), "manifest": str(manifest_path)}
