"""Identify the mailbox through the native SOGo web session."""

import re
from hashlib import sha256
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import HTTPException, Request

SESSION_COOKIE = "0xHIGHFLYxSOGo"
MAILBOX = re.compile(
    r"[a-z0-9][a-z0-9._-]{0,63}@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.ASCII,
)
COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,8192}")


def active_mailbox(
    request: Request,
    public_origin: str,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, bytes]:
    """Resolve the primary mailbox and a flow-binding fingerprint.

    Args:
        request: Files request proxied by the local SOGo frontend.
        public_origin: Canonical browser origin used by SOGo to build URLs.
        transport: Optional HTTP transport for tests.

    Returns:
        The primary full mailbox address and a fingerprint of its session cookie.

    Raises:
        HTTPException: The session is absent or invalid, or SOGo is unavailable.
    """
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
            transport=transport, trust_env=False, follow_redirects=False, timeout=3.0
        ) as client, client.stream(
            "GET",
            "http://127.0.0.1:20000/SOGo/so/",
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
            prefix = "/SOGo/so/"
            if (
                (location.scheme, location.netloc) not in {
                    ("", ""), (origin.scheme, origin.netloc)
                }
                or location.query
                or location.fragment
                or not location.path.startswith(prefix)
            ):
                raise ValueError("Unexpected SOGo redirect")
            owner = unquote(location.path[len(prefix):].removesuffix("/"), errors="strict")
            if len(owner) > 254 or not MAILBOX.fullmatch(owner) or ".." in owner or ".@" in owner:
                raise ValueError("Unexpected SOGo mailbox")
    except httpx.HTTPError as error:
        raise HTTPException(503, "SOGo session check is unavailable") from error
    except ValueError as error:
        raise HTTPException(401, "Sign in to SOGo to use Files") from error

    return owner, sha256(cookie.encode("ascii")).digest()
