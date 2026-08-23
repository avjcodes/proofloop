"""fetch_url: HTTP GET for text, with scheme, target, redirect, size, and timeout limits."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from proofloop.tools.registry import RegisteredTool, ToolContext, ToolError

MAX_BODY_BYTES = 1_048_576
REQUEST_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 3
ALLOWED_SCHEMES = ("http", "https")
TEXT_CONTENT_TYPES = ("text/", "application/json", "application/xml")


class FetchUrlArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(description="An http or https URL returning text or JSON.")


def _reject_address(address: str) -> str | None:
    """Return why an IP is off limits, or None if it is allowed."""
    ip = ipaddress.ip_address(address)
    # Ordered most specific first, because the ranges overlap. Link-local is also
    # private, so checking private first would report 169.254.169.254 as merely private.
    checks = (
        ("loopback", ip.is_loopback),
        ("link-local", ip.is_link_local),
        ("unspecified", ip.is_unspecified),
        ("multicast", ip.is_multicast),
        ("reserved", ip.is_reserved),
        ("private", ip.is_private),
    )
    return next((label for label, hit in checks if hit), None)


def resolve(host: str, port: int) -> list[str]:
    """Every address a host resolves to. The one place DNS is touched."""
    try:
        infos = socket.getaddrinfo(host, port)
    except socket.gaierror:
        raise ToolError(f"could not resolve host {host!r}") from None
    return [info[4][0] for info in infos]


def check_target(url: str) -> str:
    """Validate one URL and return it normalized, or raise ToolError.

    This runs on the original URL and again on every redirect target. It resolves the
    hostname and rejects the request if any address it resolves to is loopback, private,
    link-local, reserved, unspecified, or multicast, which covers 169.254.169.254 and
    the rest of the link-local metadata range.

    This is not a network sandbox. The name is resolved here and resolved again by the
    HTTP client, so a name that changes between the two lookups is not caught.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ToolError(
            f"scheme {parsed.scheme or '(none)'!r} is not allowed. "
            f"fetch_url accepts {' and '.join(ALLOWED_SCHEMES)} only"
        )
    if parsed.username or parsed.password:
        raise ToolError("URLs with embedded credentials are rejected")
    host = parsed.hostname
    if not host:
        raise ToolError("the URL has no host")

    for address in resolve(host, parsed.port or (443 if parsed.scheme == "https" else 80)):
        reason = _reject_address(address)
        if reason is not None:
            raise ToolError(f"{host!r} resolves to a {reason} address and was rejected")

    return urlunparse(parsed)


def _check_content_type(content_type: str) -> None:
    base = content_type.split(";", 1)[0].strip().lower()
    if base and not base.startswith(TEXT_CONTENT_TYPES):
        raise ToolError(f"content type {base!r} is not text. fetch_url returns text only")


def _read_capped(response: httpx.Response) -> str:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise ToolError(f"response body exceeded the {MAX_BODY_BYTES} byte cap")
        chunks.append(chunk)
    return b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")


def build_client(timeout: float) -> httpx.Client:
    """The single place an HTTP client is built, so tests can supply a transport."""
    return httpx.Client(follow_redirects=False, timeout=timeout)


def fetch_url(args: FetchUrlArgs, context: ToolContext) -> str:
    """GET a text document. Redirects are followed by hand so each hop is checked again."""
    url = check_target(args.url)
    timeout = REQUEST_TIMEOUT_SECONDS
    if context.deadline_seconds is not None:
        timeout = min(timeout, context.deadline_seconds)
        if timeout <= 0:
            raise ToolError("no wall clock allowance left for a network request")
    with build_client(timeout) as client:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise ToolError("redirect response had no location header")
                        url = check_target(str(response.next_request.url))
                        continue
                    if response.status_code >= 400:
                        raise ToolError(f"GET {url} returned HTTP {response.status_code}")
                    _check_content_type(response.headers.get("content-type", ""))
                    return _read_capped(response)
            except httpx.HTTPError as exc:
                raise ToolError(f"request failed: {type(exc).__name__}") from None
    raise ToolError(f"more than {MAX_REDIRECTS} redirects")


TOOL = RegisteredTool(
    name="fetch_url",
    description="HTTP GET a public http or https URL and return the response text.",
    args_model=FetchUrlArgs,
    run=fetch_url,
)
