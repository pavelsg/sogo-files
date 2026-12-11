import http.client
from http.cookies import SimpleCookie
import json
import subprocess
import time

from fastapi import HTTPException, Request

from backend.sogo_session import active_mailbox

HOST = "mail.example.test"
ORIGIN = "https://" + HOST
ROOTS = ("/SOGo/", "/SOGo/so", "/SOGo/so/")
AUTH_COOKIE = "0xHIGHFLYxSOGo"


def request(method, path, *, payload=None, cookie=None):
    """Call the WebObjects TCP backend with the project's pinned origin headers."""
    client = http.client.HTTPConnection("127.0.0.1", 20000, timeout=5)
    request_headers = {
        "Host": HOST,
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": HOST,
        "X-Forwarded-Port": "443",
        "x-webobjects-server-port": "443",
        "x-webobjects-server-name": HOST,
        "x-webobjects-server-url": ORIGIN,
        "x-webobjects-server-protocol": "HTTP/1.1",
    }
    if cookie:
        request_headers["Cookie"] = cookie
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    try:
        client.request(method, path, json.dumps(payload) if payload is not None else None, request_headers)
        response = client.getresponse()
        body = response.read()
        return response.status, response.headers, body
    finally:
        client.close()


def login(mailbox):
    """Obtain the opaque mailbox cookie through the normal native login action."""
    status, headers, body = request(
        "POST",
        "/SOGo/connect",
        payload={"userName": mailbox, "password": "testPasswordForDocker", "rememberLogin": False},
    )
    assert status == 200, (mailbox, status, body[:300])
    jar = SimpleCookie()
    for header in headers.get_all("Set-Cookie", []):
        jar.load(header)
    assert jar[AUTH_COOKIE]["path"] == "/SOGo/"
    return AUTH_COOKIE + "=" + jar[AUTH_COOKIE].coded_value


def read_roots(state, cookie=None):
    """Record redirect metadata without exposing session cookies or user pages."""
    results = {}
    for path in ROOTS:
        status, headers, body = request("GET", path, cookie=cookie)
        location = headers.get("Location")
        print(state, path, status, repr(location), "login" if b"SOGo.MainUI" in body else "", flush=True)
        results[path] = status, location
    return results


def assert_bridge_owner(cookie, owner=None):
    """Check the application session adapter against the real packaged listener."""
    headers = [] if cookie is None else [(b"cookie", cookie.encode("ascii"))]
    request_from_browser = Request({"type": "http", "headers": headers})
    try:
        actual, _ = active_mailbox(request_from_browser, ORIGIN)
    except HTTPException as error:
        assert owner is None and error.status_code == 401
    else:
        assert owner == actual


def main():
    """Verify mailbox selection and rejection of anonymous and logged-out sessions."""
    root = "/SOGo/so/"
    assert read_roots("anonymous")[root] == (200, None)
    assert_bridge_owner(None)
    cookies = {mailbox: login(mailbox) for mailbox in ("alex@one.test", "alex@two.test")}
    for mailbox, cookie in cookies.items():
        assert read_roots(mailbox, cookie)[root] == (302, root + mailbox)
        assert_bridge_owner(cookie, mailbox)
    mailbox = "alex@one.test"
    second_cookie = login(mailbox)
    assert second_cookie != cookies[mailbox], "Re-login reused the opaque cookie"
    print("second login created a distinct opaque cookie", flush=True)
    assert read_roots("second-login", second_cookie)[root] == (302, root + mailbox)
    status, headers, _ = request("GET", "/SOGo/so/" + mailbox + "/logoff", cookie=cookies[mailbox])
    print("logout", status, repr(headers.get("Location")), flush=True)
    assert (status, headers.get("Location")) == (302, root)
    assert read_roots("after-logout", cookies[mailbox])[root] == (200, None)
    assert_bridge_owner(cookies[mailbox])
    assert_bridge_owner(second_cookie, mailbox)
    assert read_roots("new-session-after-first-logout", second_cookie)[root] == (302, root + mailbox)
    assert read_roots("other-session", cookies["alex@two.test"])[root] == (302, root + "alex@two.test")
    time.sleep(2)
    subprocess.run(
        ["runuser", "-u", "sogo", "--", "/usr/sbin/sogo-tool", "expire-sessions", "0"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert read_roots("expired-session", cookies["alex@two.test"])[root] == (200, None)
    assert_bridge_owner(cookies["alex@two.test"])


if __name__ == "__main__":
    main()
