"""Identify the mailbox through the native SOGo web session."""

import re
from hashlib import sha256
from ipaddress import ip_address
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import HTTPException, Request

DEFAULT_INTERNAL_ORIGIN = "http://127.0.0.1:20000"
SESSION_ROUTE = "/SOGo/so/"
SESSION_COOKIE = "0xHIGHFLYxSOGo"
_ORIGIN = re.compile(r"https?://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:.]+\])(?::[0-9]{1,5})?/?")
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
MAILBOX = re.compile(
    r"[a-z0-9][a-z0-9._-]{0,63}@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.ASCII,
)
COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,8192}")


def validate_internal_origin(value: str) -> str:
    """Validate the operator-configured destination for native SOGo cookies.

    Args:
        value: HTTPS origin or an HTTP origin on a literal loopback address.

    Returns:
        The origin without its optional trailing slash.

    Raises:
        ValueError: If the origin is malformed or permits plaintext off loopback.
    """
    error = "SOGO_INTERNAL_ORIGIN must be an HTTPS origin or an HTTP origin on a loopback IP"
    if not isinstance(value, str) or not _ORIGIN.fullmatch(value):
        raise ValueError(error)
    try:
        origin = urlsplit(value)
        port = origin.port
    except ValueError:
        raise ValueError(error) from None
    if port == 0:
        raise ValueError(error)

    host = origin.hostname or ""
    try:
        address = ip_address(host)
    except ValueError:
        address = None
        if len(host) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError(error) from None

    # A hostname can resolve off-host, so only a literal loopback IP may use HTTP.
    if origin.scheme == "http" and (address is None or not address.is_loopback):
        raise ValueError(error)
    return value.removesuffix("/")


def active_mailbox(
    request: Request,
    public_origin: str,
    transport: httpx.BaseTransport | None = None,
    *,
    internal_origin: str = DEFAULT_INTERNAL_ORIGIN,
) -> tuple[str, bytes]:
    """Resolve the primary mailbox and a flow-binding fingerprint.

    Args:
        request: Files request proxied by the local SOGo frontend.
        public_origin: Canonical browser origin used by SOGo to build URLs.
        transport: Optional HTTP transport for tests.
        internal_origin: Operator-configured origin for the SOGo session probe.

    Returns:
        The primary full mailbox address and a fingerprint of its session cookie.

    Raises:
        HTTPException: The session is absent or invalid, or SOGo is unavailable.
        ValueError: The internal origin is invalid.
    """
    probe_url = validate_internal_origin(internal_origin) + SESSION_ROUTE
    cookies = []
    for header in request.headers.getlist("cookie"):
        for field in header.split(";"):
            name, separator, value = field.strip().partition("=")
            if separator and name == SESSION_COOKIE:
                cookies.append(value)
    if len(cookies) != 1 or not COOKIE_VALUE.fullmatch(cookies[0]):
        raise HTTPException(401, "Sign in to SOGo to use Files")
    cookie = cookies[0]

    origin = urlsplit(public_origin)
    try:
        # SOGo constructs the redirect from its own activeUser at this fixed
        # route. A user-specific path could instead reflect the request target.
        with httpx.Client(
            transport=transport, verify=True, trust_env=False, follow_redirects=False, timeout=3.0
        ) as client, client.stream(
            "GET",
            probe_url,
            headers={
                "Cookie": f"{SESSION_COOKIE}={cookie}",
                "Host": origin.netloc,
                "x-webobjects-server-name": origin.hostname,
                "x-webobjects-server-port": str(origin.port or 443),
                "x-webobjects-server-url": public_origin,
                "x-webobjects-server-protocol": "HTTP/1.1",
            },
        ) as response:
            locations = response.headers.get_list("location")
            if response.status_code >= 500:
                raise HTTPException(503, "SOGo session check is unavailable")
            if response.status_code != 302 or len(locations) != 1:
                raise HTTPException(401, "Sign in to SOGo to use Files")
            location = urlsplit(locations[0])
            if (
                (location.scheme, location.netloc) not in {
                    ("", ""), (origin.scheme, origin.netloc)
                }
                or location.query
                or location.fragment
                or not location.path.startswith(SESSION_ROUTE)
            ):
                raise ValueError("Unexpected SOGo redirect")
            owner = unquote(location.path[len(SESSION_ROUTE):].removesuffix("/"), errors="strict")
            if len(owner) > 254 or not MAILBOX.fullmatch(owner) or ".." in owner or ".@" in owner:
                raise ValueError("Unexpected SOGo mailbox")
    except httpx.HTTPError as error:
        raise HTTPException(503, "SOGo session check is unavailable") from error
    except ValueError as error:
        raise HTTPException(401, "Sign in to SOGo to use Files") from error

    return owner, sha256(cookie.encode("ascii")).digest()
