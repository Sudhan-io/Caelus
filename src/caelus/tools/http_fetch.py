"""SSRF-guarded http_fetch tool with DNS-rebinding pinning and provenance trust tiers."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import socket
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpcore
import httpx

from caelus.protocols import CaelusError, PermissionDeniedError
from caelus.security.log_scrubber import scrub_secrets_from_string

_BLOCKED_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::/96"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("::ffff:0:0/96"),
    ipaddress.ip_network("::ffff:0:0:0/96"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fec0::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("2001::/23"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("2002::/16"),
)


def validate_public_ip(ip_str: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Validates an IP literal is globally routable (unwrapping IPv4-mapped IPv6)."""
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    for net in _BLOCKED_NETS:
        if ip in net:
            raise PermissionDeniedError(f"SSRF blocked: target IP {ip} is in restricted range {net}.")
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise PermissionDeniedError(f"SSRF blocked: target IP {ip} is not globally routable.")
    return ip


def validate_http_url(url: str, allowed_domains: Optional[Iterable[str]] = None) -> Tuple[str, int]:
    """Strictly validates HTTP(S) URL syntax and domain allowlist (if configured)."""
    if not isinstance(url, str) or not url.strip():
        raise PermissionDeniedError("URL must be a non-empty string.")
    if any(ord(c) < 0x20 or ord(c) == 0x7F or c in ("\\", " ") for c in url):
        raise PermissionDeniedError("URL contains prohibited whitespace or control characters.")
    try:
        parsed = urlparse(url.strip())
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise PermissionDeniedError(f"Unsupported URL scheme '{parsed.scheme}': only http/https allowed.")
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            raise PermissionDeniedError("Embedded credentials in URL are prohibited.")
        host = parsed.hostname
        raw_port = parsed.port
    except PermissionDeniedError:
        raise
    except ValueError as exc:
        raise PermissionDeniedError(f"Invalid URL syntax: {exc}") from exc
    if not host:
        raise PermissionDeniedError("URL is missing a hostname.")
    h_norm = host.rstrip(".").lower()
    if (
        h_norm in ("localhost", "localhost.localdomain")
        or h_norm.endswith(".localhost")
        or h_norm.endswith(".local")
        or h_norm.endswith(".internal")
    ):
        raise PermissionDeniedError(f"SSRF blocked: local hostname '{host}' is prohibited.")
    port = (443 if scheme == "https" else 80) if raw_port is None else raw_port
    if port not in (80, 443):
        raise PermissionDeniedError(f"Port {port} is not permitted for http_fetch (only 80/443).")

    if allowed_domains is not None:
        allowed = [d.rstrip(".").lower().lstrip(".") for d in allowed_domains if d]
        if not any(h_norm == d or h_norm.endswith(f".{d}") for d in allowed):
            raise PermissionDeniedError(f"Domain '{host}' is not in http_fetch_allowed_domains.")
    return h_norm, port


def resolve_and_validate_host(host: str, port: int) -> str:
    """Resolves host via getaddrinfo, rejects if ANY returned IP is non-public, and returns pinned IP."""
    try:
        # Handle decimal/hex/octal/short IPv4 literals or standard IP literals
        ip = validate_public_ip(host)
        return str(ip)
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise CaelusError(f"DNS resolution failed for '{host}': {exc}") from exc

    validated_ips: List[str] = []
    for _fam, _type, _proto, _canon, sockaddr in infos:
        raw_ip = sockaddr[0].split("%")[0]
        ip_obj = validate_public_ip(raw_ip)
        validated_ips.append(str(ip_obj))

    if not validated_ips:
        raise CaelusError(f"No public IP addresses resolved for '{host}'.")
    return validated_ips[0]


class _PinnedSSRFBackend(httpcore.AsyncNetworkBackend):
    """Pins validated public IP during connect_tcp to defeat DNS-rebinding TOCTOU."""

    def __init__(self, inner: Optional[httpcore.AsyncNetworkBackend] = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        pinned_ip = await asyncio.to_thread(resolve_and_validate_host, host, port)
        return await self._inner.connect_tcp(
            pinned_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(self, path: str, timeout: Optional[float] = None, socket_options: Any = None):
        raise PermissionDeniedError("Unix domain sockets are prohibited by SSRF policy.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


async def http_fetch(
    url: str,
    max_bytes: int = 262_144,
    timeout_sec: float = 15.0,
    max_redirects: int = 5,
    allowed_domains: Optional[Iterable[str]] = None,
    allow_cross_host_redirects: bool = True,
) -> str:
    """Fetches a public HTTP(S) URL with SSRF/DNS-rebinding protection and returns cited provenance JSON."""
    if not isinstance(max_bytes, int) or max_bytes < 1 or max_bytes > 1_048_576:
        raise PermissionDeniedError("max_bytes must be between 1 and 1048576.")
    current_url = url.strip()
    transport = httpx.AsyncHTTPTransport()
    old_pool = getattr(transport, "_pool", None)
    if old_pool is not None:
        await old_pool.aclose()
    transport._pool = httpcore.AsyncConnectionPool(network_backend=_PinnedSSRFBackend())  # type: ignore[attr-defined]

    try:
        initial_host, initial_port = validate_http_url(current_url, allowed_domains=allowed_domains)
        initial_scheme = urlparse(current_url).scheme.lower()
        seen_https = initial_scheme == "https"
        async with httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=timeout_sec,
        ) as client:
            for _hop in range(max_redirects + 1):
                hop_host, hop_port = validate_http_url(current_url, allowed_domains=allowed_domains)
                hop_scheme = urlparse(current_url).scheme.lower()
                if seen_https and hop_scheme == "http":
                    raise PermissionDeniedError("HTTPS-to-HTTP downgrade redirect is prohibited.")
                if hop_scheme == "https":
                    seen_https = True
                if not allow_cross_host_redirects and (hop_host != initial_host or hop_port != initial_port):
                    raise PermissionDeniedError(
                        f"Cross-host redirect from '{initial_host}:{initial_port}' to '{hop_host}:{hop_port}' is blocked by per-host approval policy."
                    )
                async with client.stream(
                    "GET",
                    current_url,
                    headers={
                        "Accept": "text/plain,text/html,application/json",
                        "Accept-Encoding": "identity",
                        "User-Agent": "CAELUS/1.0 (+https://github.com/sudhan-io/CAELUS)",
                    },
                    cookies={},
                ) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location")
                        if not loc:
                            raise CaelusError(f"Redirect ({resp.status_code}) missing Location header.")
                        current_url = urljoin(current_url, loc)
                        continue
                    if resp.status_code >= 400:
                        raise CaelusError(
                            f"http_fetch returned HTTP {resp.status_code} for {scrub_secrets_from_string(current_url)}"
                        )
                    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                    if ctype and not (
                        ctype.startswith("text/")
                        or ctype in {
                            "application/json",
                            "application/xml",
                            "application/xhtml+xml",
                            "application/rss+xml",
                            "application/atom+xml",
                            "application/javascript",
                            "application/x-javascript",
                        }
                        or ctype.endswith("+json")
                        or ctype.endswith("+xml")
                    ):
                        raise CaelusError(f"http_fetch blocked unsupported binary Content-Type '{ctype}'.")

                    chunks: List[bytes] = []
                    total = 0
                    truncated = False
                    async for chunk in resp.aiter_raw():
                        remaining = max_bytes - total
                        if remaining <= 0:
                            truncated = True
                            break
                        if len(chunk) > remaining:
                            chunks.append(chunk[:remaining])
                            total += remaining
                            truncated = True
                            break
                        chunks.append(chunk)
                        total += len(chunk)

                    body_bytes = b"".join(chunks)
                    sha = hashlib.sha256(body_bytes).hexdigest()
                    text = body_bytes.decode("utf-8", errors="replace")
                    return json.dumps(
                        {
                            "url": scrub_secrets_from_string(current_url),
                            "status_code": resp.status_code,
                            "trust_tier": "web_cited",
                            "content_sha256": sha,
                            "fetched_at": round(time.time(), 3),
                            "truncated": truncated,
                            "content": text,
                        },
                        ensure_ascii=False,
                    )
            raise CaelusError(f"Exceeded max_redirects ({max_redirects}) for {scrub_secrets_from_string(url)}")
    finally:
        await transport.aclose()
