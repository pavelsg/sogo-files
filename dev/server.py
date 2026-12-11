"""Serve the local SOGo Files preview from fixed loopback upstreams."""

import http.client
import mimetypes
import os
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import copyfileobj
from urllib.parse import unquote, urlsplit


PORT = 8784
HOST = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{HOST}"
BRIDGE_ORIGIN = f"https://{HOST}"
BRIDGE_PREFIX = "/SOGo/files-api/"
STATIC_PREFIX = "/SOGo.woa/WebServerResources/"
PACKAGED_STATIC = Path("/usr/share/GNUstep/SOGo/WebServerResources")
DEBIAN_JAVASCRIPT = Path("/usr/share/javascript")
FRONTEND = Path("/source/frontend")
LIVE_ASSETS = {
    "js/sogo-files/files.js": "files.js",
    "js/sogo-files/files.css": "files.css",
}
MAX_BODY_BYTES = 32 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
REQUEST_HEADERS = (
    "Accept", "Accept-Language", "Content-Type", "Cookie", "If-Match", "If-None-Match",
    "Origin", "Range", "Referer", "Sec-Fetch-Site", "User-Agent", "X-Requested-With",
    "X-SOGo-Files", "X-XSRF-TOKEN",
)
RESPONSE_HEADERS_TO_DROP = {
    "connection", "date", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "proxy-connection", "server", "te", "trailer", "transfer-encoding", "upgrade",
}


class PreviewHandler(BaseHTTPRequestHandler):
    """Route preview requests without exposing the fixture's internal ports."""

    def handle_preview(self) -> None:
        """Serve the local shell, Files API, and static assets."""
        if self.headers.get("Host") != HOST:
            self.send_error(HTTPStatus.BAD_REQUEST, f"Use {ORIGIN}")
            return
        try:
            target = urlsplit(self.path)
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid request path")
            return
        if target.scheme or target.netloc or not target.path.startswith("/"):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid request path")
            return

        if self.command in ("GET", "HEAD") and target.path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/SOGo/")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.command in ("GET", "HEAD") and target.path == "/_health":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
        elif target.path.startswith(STATIC_PREFIX):
            self.serve_asset(target.path.removeprefix(STATIC_PREFIX))
        elif target.path.startswith(BRIDGE_PREFIX):
            bridge_path = "/" + target.path.removeprefix(BRIDGE_PREFIX)
            self.relay(8000, target._replace(path=bridge_path).geturl(), bridge=True)
        elif target.path == "/SOGo" or target.path.startswith("/SOGo/"):
            self.relay(20000, target.geturl(), bridge=False)
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def serve_asset(self, asset: str) -> None:
        """Serve packaged resources or the current checkout's two Files assets."""
        if self.command not in ("GET", "HEAD"):
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)
            return
        try:
            relative = unquote(asset, errors="strict")
            segments = relative.split("/")
            if "\\" in relative or any(part in ("", ".", "..") for part in segments):
                raise ValueError("Invalid asset path")
            live_name = LIVE_ASSETS.get(relative)
            if live_name:
                target = (FRONTEND / live_name).resolve(strict=True)
                roots = (FRONTEND,)
            else:
                target = (PACKAGED_STATIC / relative).resolve(strict=True)
                # The SOGo package links Angular and Lodash into Debian's JavaScript directory.
                roots = (PACKAGED_STATIC, DEBIAN_JAVASCRIPT)
            if not any(target.is_relative_to(root) for root in roots) or not target.is_file():
                raise ValueError("Asset outside the served directories")
            handle = target.open("rb")
        except (OSError, ValueError):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        with handle:
            content_type = mimetypes.guess_type(relative)[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(os.fstat(handle.fileno()).st_size))
            if live_name:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                copyfileobj(handle, self.wfile, CHUNK_SIZE)

    def read_body(self) -> bytes | None:
        """Return a bounded body, or send an error and return None."""
        sizes = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers:
            self.send_error(HTTPStatus.NOT_IMPLEMENTED, "Chunked requests are unsupported")
            return None
        if not sizes:
            return b""
        if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdecimal():
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid content length")
            return None
        if len(sizes[0]) > 10 or int(sizes[0]) > MAX_BODY_BYTES:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        size = int(sizes[0])
        body = self.rfile.read(size)
        if len(body) != size:
            self.send_error(HTTPStatus.BAD_REQUEST, "Incomplete request body")
            return None
        return body

    def relay(self, port: int, path: str, *, bridge: bool) -> None:
        """Forward a request and its response to a single configured service."""
        body = self.read_body()
        if body is None:
            return
        headers = {name: self.headers[name] for name in REQUEST_HEADERS if name in self.headers}
        headers["Host"] = HOST
        if bridge:
            # The live bridge expects an HTTPS public origin. Translate only the
            # fixture's exact HTTP origin so all other origins remain untrusted.
            if headers.get("Origin") == ORIGIN:
                headers["Origin"] = BRIDGE_ORIGIN
        else:
            headers.update({
                "X-WebObjects-Server-Name": "127.0.0.1",
                "X-WebObjects-Server-Port": str(PORT),
                "X-WebObjects-Server-Protocol": "HTTP/1.1",
                "X-WebObjects-Server-URL": ORIGIN,
                "X-Forwarded-Host": HOST,
                "X-Forwarded-Port": str(PORT),
                "X-Forwarded-Proto": "http",
            })

        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=30)) as connection:
            try:
                connection.request(self.command, path, body=body or None, headers=headers)
                response = connection.getresponse()
            except (OSError, http.client.HTTPException):
                self.send_error(HTTPStatus.BAD_GATEWAY, "The preview service is unavailable")
                return

            connection_options = {
                name.strip().lower()
                for value in response.headers.get_all("Connection", [])
                for name in value.split(",")
            }
            self.send_response(response.status)
            for name, value in response.getheaders():
                if name.lower() not in RESPONSE_HEADERS_TO_DROP | connection_options:
                    self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    copyfileobj(response, self.wfile, CHUNK_SIZE)
                except (OSError, http.client.HTTPException):
                    self.close_connection = True

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Keep file paths and query strings out of the preview logs."""

    do_GET = handle_preview
    do_HEAD = handle_preview
    do_POST = handle_preview
    do_PUT = handle_preview
    do_DELETE = handle_preview
    do_PATCH = handle_preview
    do_OPTIONS = handle_preview


def main() -> None:
    """Start the proxy inside Docker's loopback-published service."""
    with ThreadingHTTPServer(("0.0.0.0", PORT), PreviewHandler) as server:
        print(f"SOGo Files preview is available at {ORIGIN}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
