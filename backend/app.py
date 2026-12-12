"""SOGo Files: fixed-upstream Nextcloud adapter. Run one worker."""
import json
import os
import re
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from tempfile import TemporaryFile
from typing import Annotated, BinaryIO, Literal, NotRequired, TypedDict
from urllib.parse import SplitResult, quote, unquote, urlsplit
from xml.etree.ElementTree import Element, ParseError
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.sogo_session import DEFAULT_INTERNAL_ORIGIN, active_mailbox, validate_internal_origin
from backend.store import AccountStore, Credential, StoreError

DAV = '{DAV:}'
OC = '{http://owncloud.org/ns}'
NC = '{http://nextcloud.org/ns}'
NAMESPACES = 'xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns"'
FILE_PROPERTIES = ('<d:resourcetype/><d:getcontentlength/><d:getlastmodified/>'
                   '<d:getcontenttype/><oc:permissions/>')
FILE_PROPFIND = f'<d:propfind {NAMESPACES}><d:prop>{FILE_PROPERTIES}</d:prop></d:propfind>'.encode()
FILE_ID_PROPFIND = f'<d:propfind {NAMESPACES}><d:prop><oc:fileid/></d:prop></d:propfind>'.encode()
MOUNT_PROPFIND = (
    f'<d:propfind {NAMESPACES}><d:prop>{FILE_PROPERTIES}'
    '<oc:owner-id/><nc:mount-type/></d:prop></d:propfind>'
).encode()
TAG_PROPFIND = (
    f'<d:propfind {NAMESPACES}><d:prop><oc:display-name/><oc:user-visible/></d:prop></d:propfind>'
).encode()
TEAM_PROPFIND = (
    f'<d:propfind {NAMESPACES}><d:prop>{FILE_PROPERTIES}'
    '<d:displayname/><nc:mount-point/></d:prop></d:propfind>'
).encode()
XML_HEADERS = {'Content-Type': 'application/xml; charset=utf-8'}
RECENT_LIMIT = 100
SEARCH_PAGE_SIZE = 50
# Keep the offset and lookahead within signed 32-bit database limits.
MAX_SEARCH_PAGE = (2**31 - 2) // SEARCH_PAGE_SIZE
SEARCHDAV_NS = 'https://github.com/icewind1991/SearchDAV/ns'
TAG_ID_PATTERN = r'[1-9][0-9]{0,18}'
SHARED_MOUNTS = {'group', 'shared'}
MAX_METADATA = 8 * 1024 * 1024
FILE_CHUNK_BYTES = 64 * 1024
ATTACHMENT_BUFFER_BUDGET = 320 * 1024 * 1024
ATTACHMENT_MAX_CONCURRENT = 8
UPLOAD_LIMIT = 100 * 1024 * 1024
UPLOAD_MAX_CONCURRENT = 4
UPLOAD_TOO_LARGE = 'File exceeds the upload size limit'
UPLOAD_OUTCOME_UNKNOWN = 'Nextcloud may have received the file. Refresh the folder before retrying.'
FOLDER_OUTCOME_UNKNOWN = 'Nextcloud may have created the folder. Refresh the listing before retrying.'
THUMBNAIL_ENDPOINT = '/index.php/core/preview.png'
THUMBNAIL_LIMIT = 512 * 1024
THUMBNAIL_MAX_CONCURRENT = 12
THUMBNAIL_TIMEOUT = httpx.Timeout(10, connect=5)
THUMBNAIL_SIZE = {'x': '384', 'y': '256'}
THUMBNAIL_UNAVAILABLE = 'A thumbnail is unavailable for this file'
THUMBNAIL_SIGNATURES = {
    'image/png': (b'\x89PNG\r\n\x1a\n',),
    'image/jpeg': (b'\xff\xd8\xff',),
    'image/gif': (b'GIF87a', b'GIF89a'),
}
THUMBNAIL_TYPES = {*THUMBNAIL_SIGNATURES, 'image/webp'}
SHARES_ENDPOINT = '/ocs/v2.php/apps/files_sharing/api/v1/shares'
REMOTE_SHARES_ENDPOINT = '/ocs/v2.php/apps/files_sharing/api/v1/remote_shares'
DAV_ENDPOINT = '/remote.php/dav/'
SHARE_OUTCOME_UNKNOWN = 'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.'
API_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; sandbox",
}


def fail(code, message):
    raise HTTPException(code, message)


def read_bounded_file(
    response: httpx.Response,
    limit: int,
    *,
    size_error: str,
    encoding_error: str,
) -> bytearray:
    """Buffer an unencoded Nextcloud file up to the caller's byte limit.

    Args:
        response: An open response from the configured Nextcloud server.
        limit: Maximum body size in bytes.
        size_error: Detail for an oversized body.
        encoding_error: Detail for a body with unsupported content encoding.

    Returns:
        Buffered file bytes.
    """
    # A content decoder could expand the body before the byte check.
    if response.headers.get('content-encoding', '').strip().lower() not in ('', 'identity'):
        fail(502, encoding_error)
    length = response.headers.get('content-length', '').lstrip('0')
    if length.isascii() and length.isdecimal() and (len(length) > 20 or int(length) > limit):
        fail(413, size_error)
    data = bytearray()
    for chunk in response.iter_bytes(chunk_size=FILE_CHUNK_BYTES):
        if len(data) + len(chunk) > limit:
            fail(413, size_error)
        data.extend(chunk)
    return data


def matches_thumbnail_type(data: bytearray, media_type: str) -> bool:
    """Recognize the raster signature corresponding to a thumbnail's MIME type.

    Args:
        data: Buffered Nextcloud response bytes.
        media_type: Lowercase MIME type without parameters.

    Returns:
        True when the declared type and file signature agree.
    """
    if media_type == 'image/webp':
        return data.startswith(b'RIFF') and data[8:12] == b'WEBP'
    return data.startswith(THUMBNAIL_SIGNATURES.get(media_type, ()))


class FileView(StrEnum):
    """Select the listing behind a sidebar entry."""

    ALL = 'all'
    PERSONAL = 'personal'
    RECENT = 'recent'
    FAVORITES = 'favorites'
    SHARED_WITH_YOU = 'shared-with-you'
    SHARED_BY_YOU = 'shared-by-you'
    SHARED_BY_LINK = 'shared-by-link'
    TEAM_FOLDERS = 'team-folders'
    TAGS = 'tags'


SHARE_VIEWS = {FileView.SHARED_WITH_YOU, FileView.SHARED_BY_YOU, FileView.SHARED_BY_LINK}


class FileItem(TypedDict):
    """A file or directory reachable through the linked account's file root."""

    name: str
    path: str
    type: Literal['directory', 'file']
    size: int | None
    modified: str | None
    permissions: str | None


class TagItem(TypedDict):
    """A visible Nextcloud system tag."""

    id: str
    name: str


def parts(path: str) -> list[str]:
    """Split a decoded logical path into safe Nextcloud file names."""
    # Input is already decoded once by HTTP framework. Encode each component once.
    if not isinstance(path, str) or not path.startswith('/') or path.startswith('//') or len(path) > 4096:
        raise HTTPException(400, 'Invalid absolute file path')
    p = path[1:].removesuffix('/')
    names = p.split('/') if p else []
    if any(not n or n in ('.', '..') or '\\' in n or any(ord(c) < 32 or ord(c) == 127 for c in n) for n in names):
        raise HTTPException(400, 'Invalid file path component')
    return names


def encoded(names: list[str]) -> str:
    """Encode each name without encoding the separating slashes."""
    return '/'.join(quote(n, safe='') for n in names)


def canonical(path: str) -> str:
    """Return a validated absolute logical path without trailing slashes."""
    return '/' + '/'.join(parts(path))


async def spool_upload(request: Request, file: BinaryIO, limit: int) -> int:
    """Stage an unencoded request to disk before making any upstream write.

    Args:
        request: Authenticated binary upload request.
        file: Temporary file owned by the caller.
        limit: Maximum accepted bytes in the request body.

    Returns:
        The validated body length in bytes, with the file ready to read.
    """
    if (request.headers.get('content-type', '').lower() != 'application/octet-stream'
            or request.headers.get('content-encoding', '').strip().lower() not in ('', 'identity')):
        fail(415, 'Upload an unencoded binary file')

    declared = request.headers.getlist('content-length')
    expected = None
    if declared:
        if len(declared) != 1 or not re.fullmatch(r'[0-9]+', declared[0]):
            fail(400, 'Invalid upload content length')
        digits = declared[0].lstrip('0')
        if len(digits) > len(str(limit)) or (expected := int(digits or '0')) > limit:
            fail(413, UPLOAD_TOO_LARGE)

    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            fail(413, UPLOAD_TOO_LARGE)
        if expected is not None and received > expected:
            fail(400, 'Upload content length does not match the body')
        if chunk:
            await run_in_threadpool(file.write, chunk)
    if expected is not None and received != expected:
        fail(400, 'Upload content length does not match the body')
    await run_in_threadpool(file.seek, 0)
    return received


def filter_report(tag_id: int | None = None) -> bytes:
    """Build the report for favorites or files bearing a system tag ID."""
    if tag_id is None:
        rule = '<oc:favorite>1</oc:favorite>'
    else:
        if type(tag_id) is not int or not re.fullmatch(TAG_ID_PATTERN, str(tag_id)):
            raise HTTPException(400, 'Invalid system tag ID')
        rule = f'<oc:systemtag>{tag_id}</oc:systemtag>'
    return (
        f'<oc:filter-files {NAMESPACES}><d:prop>{FILE_PROPERTIES}</d:prop>'
        f'<oc:filter-rules>{rule}</oc:filter-rules></oc:filter-files>'
    ).encode()


def filename_search(uid: str, path: str, query: str, page: int = 1) -> bytes:
    """Build a bounded recursive DAV query for a literal filename fragment.

    Args:
        uid: Linked Nextcloud internal account ID.
        path: Decoded absolute folder path relative to the account root.
        query: Nonblank filename fragment up to 255 characters.
        page: One-based page number. SearchDAV uses a zero-based offset.

    Returns:
        UTF-8 encoded WebDAV SEARCH request body.

    Raises:
        HTTPException: The account, path, query or page is invalid.
    """
    scope = encoded([check_segment(uid), *parts(path)])
    if type(page) is not int or not 1 <= page <= MAX_SEARCH_PAGE:
        fail(400, 'Invalid search page')
    offset = (page - 1) * SEARCH_PAGE_SIZE
    if (not isinstance(query, str) or not 1 <= len(query) <= 255 or not query.strip()
            or re.search(r'[/\\\x00-\x1f\x7f\ud800-\udfff\ufffe\uffff]', query)):
        fail(400, 'Enter a filename fragment of 1–255 characters without path separators or controls')
    # DAV LIKE and XML have independent escaping rules. Only our outer % may match broadly.
    literal = escape(query.strip().replace('%', r'\%').replace('_', r'\_'))
    # File IDs cannot be sorted in Nextcloud DAV. Use sortable metadata to break name ties.
    return f'''<d:searchrequest {NAMESPACES} xmlns:s="{SEARCHDAV_NS}">
      <d:basicsearch>
        <d:select><d:prop>{FILE_PROPERTIES}</d:prop></d:select>
        <d:from><d:scope><d:href>/files/{scope}/</d:href><d:depth>infinity</d:depth></d:scope></d:from>
        <d:where><d:and>
          <d:like d:caseless="yes"><d:prop><d:displayname/></d:prop><d:literal>%{literal}%</d:literal></d:like>
          <d:not><d:eq><d:prop><d:getcontenttype/></d:prop><d:literal>httpd/unix-directory</d:literal></d:eq></d:not>
        </d:and></d:where>
        <d:orderby>
          <d:order><d:prop><d:displayname/></d:prop><d:ascending/></d:order>
          <d:order><d:prop><d:creationdate/></d:prop><d:ascending/></d:order>
          <d:order><d:prop><d:getlastmodified/></d:prop><d:ascending/></d:order>
          <d:order><d:prop><oc:size/></d:prop><d:ascending/></d:order>
        </d:orderby>
        <d:limit>
          <d:nresults>{SEARCH_PAGE_SIZE + 1}</d:nresults>
          <s:firstresult>{offset}</s:firstresult>
        </d:limit>
      </d:basicsearch>
    </d:searchrequest>'''.encode()


def recent_search(uid: str, since: int, *, use_upload_time: bool) -> bytes:
    """Query the linked file root for recent uploads and modifications."""
    if parts('/' + uid) != [uid] or type(since) is not int:
        raise HTTPException(400, 'Invalid recent file search')
    modified = f'<d:gt><d:prop><d:getlastmodified/></d:prop><d:literal>{since}</d:literal></d:gt>'
    date_filter = modified
    order_property = '<d:getlastmodified/>'
    if use_upload_time:
        uploaded = f'<d:gt><d:prop><nc:upload_time/></d:prop><d:literal>{since}</d:literal></d:gt>'
        date_filter = f'<d:or>{modified}{uploaded}</d:or>'
        order_property = '<nc:last_activity/>'
    # Match the Files app by including files and empty folders, avoiding
    # populated folders that only changed as a side effect of a child update.
    return f'''<d:searchrequest {NAMESPACES}>
      <d:basicsearch>
        <d:select><d:prop>{FILE_PROPERTIES}</d:prop></d:select>
        <d:from><d:scope><d:href>/files/{encoded([uid])}/</d:href><d:depth>infinity</d:depth></d:scope></d:from>
        <d:where><d:and>
          <d:or>
            <d:not><d:eq><d:prop><d:getcontenttype/></d:prop><d:literal>httpd/unix-directory</d:literal></d:eq></d:not>
            <d:eq><d:prop><oc:size/></d:prop><d:literal>0</d:literal></d:eq>
          </d:or>
          {date_filter}
        </d:and></d:where>
        <d:orderby><d:order><d:prop>{order_property}</d:prop><d:descending/></d:order></d:orderby>
        <d:limit><d:nresults>{RECENT_LIMIT}</d:nresults></d:limit>
      </d:basicsearch>
    </d:searchrequest>'''.encode()


def relative_names(href: str, base: SplitResult, prefix: str) -> list[str] | None:
    """Accept only paths within the requested same-origin DAV collection."""
    if '?' in href or '#' in href or any(ord(char) < 32 or ord(char) == 127 for char in href):
        return None
    try:
        target = urlsplit(href)
    except ValueError:
        return None
    if ((target.scheme or target.netloc)
            and (target.scheme, target.netloc) != (base.scheme, base.netloc)):
        return None
    if target.path == prefix.removesuffix('/'):
        return []
    if not target.path.startswith(prefix):
        return None
    remainder = target.path[len(prefix):]
    segments = remainder.removesuffix('/').split('/') if remainder else []
    try:
        names = [unquote(segment, errors='strict') for segment in segments]
        if any('/' in name for name in names) or parts('/' + '/'.join(names)) != names:
            return None
    except (HTTPException, UnicodeDecodeError):
        return None
    return names


def read_properties(xml: bytes, dav_root: str) -> Iterator[tuple[list[str], dict[str, Element]]]:
    """Yield only successful property sets for validated DAV resources."""
    try:
        root = ET.fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, LookupError, ValueError):
        raise HTTPException(502, 'Invalid WebDAV XML response') from None
    if root.tag != DAV + 'multistatus':
        raise HTTPException(502, 'Unexpected WebDAV response')
    base = urlsplit(dav_root)
    prefix = base.path.removesuffix('/') + '/'
    for entry in root.findall(DAV + 'response'):
        names = relative_names(entry.findtext(DAV + 'href', ''), base, prefix)
        if names is None:
            continue
        props = {}
        for propstat in entry.findall(DAV + 'propstat'):
            if re.search(r'\s200(?:\s|$)', propstat.findtext(DAV + 'status', '')):
                prop = propstat.find(DAV + 'prop')
                if prop is not None:
                    props.update({child.tag: child for child in prop})
        yield names, props


def property_text(props: dict[str, Element], key: str) -> str | None:
    """Return a property value, allowing unreported or empty properties."""
    element = props.get(key)
    return element.text if element is not None else None


def file_item(names: list[str], props: dict[str, Element], *, folder: bool) -> FileItem:
    """Normalize DAV file metadata for the sidebar and file actions."""
    size = property_text(props, DAV + 'getcontentlength')
    return {
        'name': names[-1],
        'path': '/' + '/'.join(names),
        'type': 'directory' if folder else 'file',
        'size': int(size) if not folder and size and size.isdecimal() and len(size) <= 19 else None,
        'modified': property_text(props, DAV + 'getlastmodified'),
        'permissions': property_text(props, OC + 'permissions'),
    }


def sorted_items(items: list[FileItem]) -> list[FileItem]:
    """Order folders first and names case-insensitively within each kind."""
    return sorted(items, key=lambda item: (item['type'] != 'directory', item['name'].casefold()))


def parse_listing(
    xml: bytes, requested: str, dav_root: str, *,
    personal_owner: str | None = None, team_folders: bool = False,
) -> list[FileItem]:
    """Read direct children and optionally filter by ownership or team mount."""
    parent = parts(requested)
    found_folder = False
    items = []
    for names, props in read_properties(xml, dav_root):
        resource_type = props.get(DAV + 'resourcetype')
        if resource_type is None:
            continue
        folder = resource_type.find(DAV + 'collection') is not None
        if names == parent:
            found_folder = folder
            continue
        if not names or names[:-1] != parent:
            continue
        mount = property_text(props, NC + 'mount-type')
        if personal_owner is not None:
            if property_text(props, OC + 'owner-id') != personal_owner or mount in SHARED_MOUNTS:
                continue
        if team_folders and (not folder or mount != 'group'):
            continue
        items.append(file_item(names, props, folder=folder))
    if not found_folder:
        raise HTTPException(404, 'Directory not found or inaccessible')
    return sorted_items(items)


def parse_search_results(xml: bytes, dav_root: str) -> list[FileItem]:
    """Read files at any depth in the linked root, preserving search order."""
    items: dict[str, FileItem] = {}
    for names, props in read_properties(xml, dav_root):
        resource_type = props.get(DAV + 'resourcetype')
        if names and resource_type is not None:
            item = file_item(names, props, folder=resource_type.find(DAV + 'collection') is not None)
            items.setdefault(item['path'], item)
    return list(items.values())


def parse_tags(xml: bytes, dav_root: str) -> list[TagItem]:
    """Read visible system tags and ignore unrelated DAV resources."""
    tags: dict[int, TagItem] = {}
    for names, props in read_properties(xml, dav_root):
        if len(names) != 1 or not re.fullmatch(TAG_ID_PATTERN, names[0]):
            continue
        name = property_text(props, OC + 'display-name')
        if name and property_text(props, OC + 'user-visible') in ('true', '1'):
            tag_id = int(names[0])
            # Keep large IDs lossless when the browser reads the JSON.
            tags[tag_id] = {'id': names[0], 'name': name}
    return sorted(tags.values(), key=lambda tag: (tag['name'].casefold(), int(tag['id'])))


def parse_team_folders(xml: bytes, dav_root: str) -> list[FileItem]:
    """Translate Team folder resources into mount paths under All files."""
    items: dict[str, FileItem] = {}
    for names, props in read_properties(xml, dav_root):
        resource_type = props.get(DAV + 'resourcetype')
        mount_point = property_text(props, NC + 'mount-point')
        if len(names) != 1 or resource_type is None or resource_type.find(DAV + 'collection') is None or not mount_point:
            continue
        try:
            mount = parts(mount_point)
        except HTTPException:
            continue
        item = file_item(mount or names, props, folder=True)
        item['path'] = '/' + '/'.join(mount)
        item['name'] = property_text(props, DAV + 'displayname') or item['name']
        items.setdefault(item['path'], item)
    return sorted_items(list(items.values()))


def check_segment(uid):
    if not isinstance(uid, str) or not uid or parts('/' + uid) != [uid]:
        fail(502, 'Nextcloud returned an invalid user ID')
    return uid


def base_url(value, *, origin=False):
    v = value.rstrip('/')
    u = urlsplit(v)
    if u.scheme != 'https' or not u.hostname or u.username or u.password or u.query or u.fragment or (origin and u.path):
        raise ValueError('Use a fixed HTTPS URL (PUBLIC_ORIGIN must not have a path)')
    if u.path and any(x in ('.', '..') for x in u.path.split('/')):
        raise ValueError('Invalid base path')
    return v


def safe_url(url, base, allowed):
    # Never send app passwords or poll tokens to a URL chosen by the browser or a redirect.
    if not isinstance(url, str):
        fail(502, 'Invalid Nextcloud URL')
    u, b = urlsplit(url), urlsplit(base)
    if (u.scheme, u.netloc) != (b.scheme, b.netloc) or u.username or u.password or u.query or u.fragment:
        fail(502, 'Unexpected Nextcloud URL origin')
    relative = u.path[len(b.path):] if u.path.startswith(b.path + '/') else None
    if relative is None or not any(relative.startswith(p) if p.endswith('/') else relative == p for p in allowed):
        fail(502, 'Unexpected Nextcloud URL path')
    if any(n in ('.', '..') for n in unquote(u.path).split('/')):
        fail(502, 'Unexpected Nextcloud URL path')
    return url


class FileListing(TypedDict):
    """Return file items and, for the Tags index, selectable tags."""

    path: str
    items: list[FileItem]
    tags: NotRequired[list[TagItem]]


class SearchPage(TypedDict):
    """Return one page of filename matches without assuming a total count."""

    path: str
    items: list[FileItem]
    page: int
    hasNext: bool


def share_items(records: object, view: FileView, *, federated: bool = False) -> list[FileItem]:
    """Map available OCS shares to logical file paths without exposing tokens."""
    if not isinstance(records, list):
        fail(502, 'Invalid Nextcloud share list')
    incoming = view == FileView.SHARED_WITH_YOU
    items: dict[str, FileItem] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        if view == FileView.SHARED_BY_LINK and str(record.get('share_type')) != '3':
            continue
        if incoming:
            state = record.get('state', record.get('accepted', 1))
            if str(state) != '1' or str(record.get('permissions')) == '0':
                continue
        if federated:
            path_value = record.get('mountpoint')
            item_type = record.get('type')
            mime_type = record.get('mimetype')
            if item_type == 'dir' or mime_type == 'httpd/unix-directory':
                item_type = 'folder'
            elif item_type is None and isinstance(mime_type, str) and mime_type:
                item_type = 'file'
        else:
            path_value = record.get('path')
            if incoming and path_value is None:
                path_value = record.get('file_target')
            item_type = record.get('item_type')
        if item_type not in ('file', 'folder') or not isinstance(path_value, str):
            continue
        try:
            path = canonical(path_value)
        except HTTPException:
            continue
        if path == '/' or path in items:
            continue
        size = record.get('item_size')
        timestamp = record.get('mtime' if federated else 'item_mtime')
        modified = None
        if type(timestamp) is int:
            try:
                modified = datetime.fromtimestamp(timestamp, UTC).isoformat()
            except (OverflowError, OSError, ValueError):
                pass  # The file remains reachable even with an out-of-range timestamp.
        items[path] = {
            'name': path.rsplit('/', 1)[-1],
            'path': path,
            'type': 'directory' if item_type == 'folder' else 'file',
            'size': size if item_type == 'file' and type(size) is int and 0 <= size < (1 << 63) else None,
            'modified': modified,
            'permissions': None,
        }
    return sorted_items(list(items.values()))


class Share(BaseModel):
    """Describe a request to create a read-only public Nextcloud link."""

    path: str = Field(max_length=4096)
    days: int = Field(default=7, ge=1, le=30)
    password: SecretStr | None = None


class NewFolder(BaseModel):
    """Create one named directory inside an existing parent directory."""

    parent: str = Field(max_length=4096)
    name: str = Field(min_length=1, max_length=255)


class FileCapacityMiddleware:
    """Reserve buffer capacity for each file operation through the response send."""

    def __init__(self, app: ASGIApp, *, max_attachments: int) -> None:
        """Allocate separate capacity for each bounded transfer.

        Args:
            app: Downstream Files API application.
            max_attachments: Maximum number of in-flight attachment responses.
        """
        self.app = app
        self.operations = {
            ('GET', '/attachment'): ('Attachment', threading.BoundedSemaphore(max_attachments)),
            ('GET', '/thumbnail'): ('Thumbnail', threading.BoundedSemaphore(THUMBNAIL_MAX_CONCURRENT)),
            ('PUT', '/upload'): ('Upload', threading.BoundedSemaphore(UPLOAD_MAX_CONCURRENT)),
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply backpressure to buffered file requests without queueing them.

        Args:
            scope: ASGI connection scope.
            receive: Callback for receiving ASGI messages.
            send: Callback for sending ASGI messages.
        """
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        path = scope['path']
        root_path = scope.get('root_path', '').rstrip('/')
        if root_path and path.startswith(root_path + '/'):
            path = path.removeprefix(root_path)
        operation = self.operations.get((scope['method'], path))
        if operation is None:
            await self.app(scope, receive, send)
            return
        label, slots = operation
        if not slots.acquire(blocking=False):
            response = JSONResponse(
                {'detail': f'{label} capacity is busy. Try again shortly.'},
                status_code=503,
                headers=API_HEADERS,
            )
            await response(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            slots.release()


def create_app(
    config=None,
    transport: httpx.BaseTransport | None = None,
    *,
    sogo_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Build the Files API for one configured SOGo instance.

    Args:
        config: Configuration mapping. Defaults to the service environment.
        transport: Optional Nextcloud transport for tests.
        sogo_transport: Optional SOGo transport for tests.

    Returns:
        The FastAPI application.
    """
    cfg = os.environ if config is None else config
    nc = base_url(cfg['NEXTCLOUD_URL'])
    origin = base_url(cfg['PUBLIC_ORIGIN'], origin=True)
    sogo_origin = validate_internal_origin(cfg.get('SOGO_INTERNAL_ORIGIN', DEFAULT_INTERNAL_ORIGIN))
    store = AccountStore(cfg['MYSQL_DSN'], cfg['CREDENTIAL_KEY'])
    limit = int(cfg.get('ATTACHMENT_MAX_BYTES', 15 * 1024 * 1024))
    if not 0 < limit <= 100 * 1024 * 1024:
        raise ValueError('Attachment limit must be between 1 byte and 100 MiB')
    upload_limit = int(cfg.get('UPLOAD_MAX_BYTES', UPLOAD_LIMIT))
    if not 0 < upload_limit <= UPLOAD_LIMIT:
        raise ValueError('Upload limit must be between 1 byte and 100 MiB')
    attachment_debug_notice = cfg.get('ATTACHMENT_DEBUG_NOTICE') == '1'

    @asynccontextmanager
    async def lifespan(_app):
        """Check storage and initialize the application schema before serving."""
        await run_in_threadpool(store.initialize)
        yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    pending = {}
    guard = threading.RLock()  # Single worker; serialize one-time grant consumption.

    @app.exception_handler(StoreError)
    async def storage_unavailable(_request, _error):
        """Report a storage failure without exposing database connection details."""
        return JSONResponse(status_code=503, content={'detail': 'Files storage is unavailable'})

    @app.middleware('http')
    async def no_cache(request, call_next):
        """Apply privacy and content headers to Files API responses."""
        response = await call_next(request)
        response.headers.update(API_HEADERS)
        return response

    # Reserve headroom for bytearray growth and transfer overhead.
    # Register outside the HTTP middleware so the slot covers downstream sends.
    max_concurrent = min(ATTACHMENT_MAX_CONCURRENT, ATTACHMENT_BUFFER_BUDGET // (3 * limit))
    app.add_middleware(FileCapacityMiddleware, max_attachments=max_concurrent)

    def session(request: Request) -> tuple[str, bytes]:
        """Validate browser request policy and resolve the native SOGo session."""
        if request.headers.get('sec-fetch-site') == 'cross-site':
            fail(403, 'Cross-site request denied')
        if request.method != 'GET':
            if request.headers.get('origin') != origin or request.headers.get('x-sogo-files') != '1':
                fail(403, 'Invalid request origin or CSRF header')
        return active_mailbox(request, origin, sogo_transport, internal_origin=sogo_origin)

    def identity(session_info: tuple[str, bytes] = Depends(session)) -> str:
        """Return the primary SOGo mailbox for an authenticated request."""
        return session_info[0]

    def client(cred: Credential | None = None):
        return httpx.Client(auth=(cred.login, cred.password.get_secret_value()) if cred else None,
                            timeout=httpx.Timeout(30, connect=10), follow_redirects=False,
                            trust_env=False, transport=transport,
                            headers={'User-Agent': 'SOGo Files/0.1', 'Accept-Encoding': 'identity'})

    def check(response, expected):
        if response.status_code in expected:
            return
        if response.status_code == 401:
            fail(401, 'Nextcloud authorization expired or was revoked. Disconnect and reconnect.')
        if response.status_code in (403, 404, 409, 413, 429):
            fail(response.status_code, 'Nextcloud refused the operation or the item is unavailable')
        fail(502, 'Unexpected response from Nextcloud')

    def request(method, url, cred=None, expected=(200,), **kw):
        try:
            with client(cred) as c, c.stream(method, url, **kw) as r:
                check(r, expected)
                content = bytearray()
                for chunk in r.iter_bytes(chunk_size=65536):
                    if len(content) + len(chunk) > MAX_METADATA:
                        fail(502, 'Nextcloud metadata response too large')
                    content.extend(chunk)
                return r.status_code, bytes(content)
        except httpx.HTTPError:
            fail(502, 'Could not communicate with Nextcloud')

    def decode_json(raw):
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeDecodeError):
            fail(502, 'Invalid JSON from Nextcloud')

    def ocs(method, endpoint, cred, *, params: dict[str, str] | None = None, **kw):
        """Return OCS response data and distinguish rejection from upstream failure."""
        _, raw = request(method, nc + endpoint, cred,
                         headers={'OCS-APIRequest': 'true', 'Accept': 'application/json'},
                         params={**(params or {}), 'format': 'json'}, **kw)
        data = decode_json(raw).get('ocs')
        if not isinstance(data, dict) or not isinstance(data.get('meta'), dict):
            fail(502, 'Invalid Nextcloud OCS response')
        status = str(data['meta'].get('statuscode'))
        if not re.fullmatch(r'[1-4][0-9]{2}', status):
            fail(502, 'Unexpected Nextcloud OCS status')
        if status not in ('100', '200'):
            fail(403, 'Nextcloud policy rejected this operation')
        return data.get('data', {})

    def account(user):
        cred = store.get(user)
        if not cred:
            fail(409, 'Connect your Nextcloud account first')
        return cred

    def root(cred):
        return nc + DAV_ENDPOINT + 'files/' + quote(cred.uid, safe='') + '/'

    def dav_url(cred, path):
        return root(cred) + encoded(parts(path))

    @app.get('/status')
    def status(user: str = Depends(identity)):
        """Return the account connection and attachment settings for this mailbox."""
        cred = store.get(user)
        return {
            'connected': bool(cred),
            'account': cred.uid if cred else None,
            'attachmentMaxBytes': limit,
            'attachmentDebugNotice': attachment_debug_notice,
            'uploadMaxBytes': upload_limit,
        }

    @app.post('/connect')
    def connect(session_info: tuple[str, bytes] = Depends(session)):
        """Begin or resume an authorization for the verified browser session."""
        user, session_key = session_info
        with guard:
            if store.get(user):
                fail(409, 'Disconnect before linking another account')
            now = time.monotonic()
            for k in list(pending):
                if pending[k]['expires'] <= now:
                    del pending[k]
            if user in pending and pending[user]['session'] == session_key:
                return {'loginUrl': pending[user]['login'], 'expiresIn': max(0, int(pending[user]['expires'] - now))}
            if user not in pending and len(pending) >= 500:
                fail(503, 'Too many active login flows; retry later')
            _, raw = request('POST', nc + '/index.php/login/v2')
            data = decode_json(raw)
            try:
                endpoint = safe_url(data['poll']['endpoint'], nc, ['/login/v2/poll', '/index.php/login/v2/poll'])
                login = safe_url(data['login'], nc, ['/login/v2/flow/', '/index.php/login/v2/flow/'])
                token = data['poll']['token']
                if not isinstance(token, str) or not token or len(token) > 4096:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                fail(502, 'Invalid login flow response')
            pending[user] = dict(endpoint=endpoint, login=login, token=token, expires=now + 1200, last=0, session=session_key)
            return {'loginUrl': login, 'expiresIn': 1200}

    @app.post('/connect/poll')
    def poll(session_info: tuple[str, bytes] = Depends(session)):
        """Claim a one-time grant for the browser session that started it."""
        user, session_key = session_info
        with guard:
            if store.get(user):
                return {'connected': True}
            flow = pending.get(user)
            now = time.monotonic()
            if not flow or flow['expires'] <= now:
                pending.pop(user, None)
                fail(410, 'Login flow expired. Start a new connection.')
            if flow['session'] != session_key:
                fail(410, 'Login flow belongs to a different SOGo session. Start a new connection.')
            if now - flow['last'] < 2:
                return {'connected': False}
            flow['last'] = now
            code, raw = request('POST', flow['endpoint'], expected=(200, 404), data={'token': flow['token']})
            if code == 404:
                return {'connected': False}
            pending.pop(user, None)  # Nextcloud returns credentials only once.
            data = decode_json(raw)
            try:
                login, password = data['loginName'], data['appPassword']
                if (
                    not isinstance(login, str) or not 1 <= len(login) <= 512
                    or ':' in login or not isinstance(password, str) or not 1 <= len(password) <= 4096
                ):
                    raise ValueError()
                if data['server'].rstrip('/') != nc:
                    raise ValueError()
            except (KeyError, TypeError, ValueError, AttributeError):
                fail(502, 'Nextcloud returned unexpected account details; revoke the grant and retry')
            # The login name can differ from both the DAV ID and the SOGo mailbox.
            granted = Credential(login=login, password=SecretStr(password), uid=login)
            try:
                info = ocs('GET', '/ocs/v2.php/cloud/user', granted)
                if not isinstance(info, dict):
                    fail(502, 'Invalid Nextcloud account response')
                cred = Credential(login=login, password=granted.password, uid=check_segment(info.get('id')))
                if not store.put(user, cred):
                    fail(409, 'A Nextcloud account is already connected')
            except (HTTPException, StoreError):
                revoke(granted)
                raise
            return {'connected': True}

    def revoke(cred: Credential) -> bool:
        """Best-effort revoke the Nextcloud app password through its own grant."""
        try:
            ocs('DELETE', '/ocs/v2.php/core/apppassword', cred)
        except HTTPException:
            return False
        return True

    @app.post('/connect/cancel')
    def cancel(session_info: tuple[str, bytes] = Depends(session)):
        """Cancel only the pending flow owned by this browser session."""
        user, session_key = session_info
        with guard:
            flow = pending.get(user)
            if flow is not None and flow['session'] == session_key:
                del pending[user]
        return {'cancelled': True}

    @app.post('/disconnect')
    def disconnect(user: str = Depends(identity)):
        """Unlink the mailbox and report whether upstream revocation succeeded."""
        with guard:
            pending.pop(user, None)
            cred = store.get(user)
            store.delete(user)
            revoked = revoke(cred) if cred else None
        return {'connected': False, 'revokedInNextcloud': revoked}

    def list_directory(cred: Credential, path: str, view: FileView) -> list[FileItem]:
        """List direct file children using the metadata required by the view."""
        url = dav_url(cred, path).rstrip('/') + '/'
        with_mounts = view in (FileView.PERSONAL, FileView.TEAM_FOLDERS)
        _, content = request('PROPFIND', url, cred, expected=(207,), headers={**XML_HEADERS, 'Depth': '1'},
                             content=MOUNT_PROPFIND if with_mounts else FILE_PROPFIND)
        return parse_listing(content, path, root(cred),
                             personal_owner=cred.uid if view == FileView.PERSONAL else None,
                             team_folders=view == FileView.TEAM_FOLDERS)

    def list_recent(cred: Credential) -> list[FileItem]:
        """Get the most recent files, with a fallback for older DAV search."""
        since = int(time.time()) - 14 * 24 * 60 * 60
        url = nc + DAV_ENDPOINT
        status, content = request('SEARCH', url, cred, expected=(207, 400, 422, 501), headers=XML_HEADERS,
                                  content=recent_search(cred.uid, since, use_upload_time=True))
        if status != 207:
            _, content = request('SEARCH', url, cred, expected=(207,), headers=XML_HEADERS,
                                 content=recent_search(cred.uid, since, use_upload_time=False))
        return parse_search_results(content, root(cred))[:RECENT_LIMIT]

    def list_shares(cred: Credential, view: FileView) -> list[FileItem]:
        """List local shares and add accepted federation mounts for received shares."""
        incoming = view == FileView.SHARED_WITH_YOU
        params = {'shared_with_me': 'true'} if incoming else None
        items = share_items(ocs('GET', SHARES_ENDPOINT, cred, params=params), view)
        if not incoming:
            return items
        try:
            remote = ocs('GET', REMOTE_SHARES_ENDPOINT, cred)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            return items
        by_path = {item['path']: item for item in share_items(remote, view, federated=True)}
        by_path.update({item['path']: item for item in items})
        return sorted_items(list(by_path.values()))

    def list_team_folders(cred: Credential) -> list[FileItem]:
        """List team mounts, including mounts below the user's file root."""
        url = nc + DAV_ENDPOINT + 'groupfolders/' + quote(cred.uid, safe='') + '/'
        status, content = request('PROPFIND', url, cred, expected=(207, 404),
                                  headers={**XML_HEADERS, 'Depth': '1'}, content=TEAM_PROPFIND)
        if status == 404:
            # Older versions of the optional app expose mounts through Files alone.
            return list_directory(cred, '/', FileView.TEAM_FOLDERS)
        return parse_team_folders(content, url)

    @app.get('/search')
    def search(
        q: str,
        path: str = '/',
        page: Annotated[int, Query(ge=1, le=MAX_SEARCH_PAGE)] = 1,
        user: str = Depends(identity),
    ) -> SearchPage:
        """Return a page of matching files and check for a subsequent page."""
        path = canonical(path)
        cred = account(user)
        body = filename_search(cred.uid, path, q, page)
        _, content = request('SEARCH', nc + DAV_ENDPOINT, cred, expected=(207,),
                             headers=XML_HEADERS, content=body)
        # Some servers apply different LIKE semantics or return extra entries.
        prefix = path.rstrip('/') + '/'
        fragment = q.strip().casefold()
        items = [item for item in parse_search_results(content, root(cred))
                 if item['type'] == 'file' and item['path'].startswith(prefix)
                 and fragment in item['name'].casefold()]
        return {
            'path': path,
            'items': items[:SEARCH_PAGE_SIZE],
            'page': page,
            'hasNext': page < MAX_SEARCH_PAGE and len(items) > SEARCH_PAGE_SIZE,
        }

    @app.get('/list')
    def listing(
        path: str = '/',
        view: FileView = FileView.ALL,
        tag: Annotated[str | None, Query(pattern=f'^{TAG_ID_PATTERN}$')] = None,
        user: str = Depends(identity),
    ) -> FileListing:
        """List the linked account's files for the requested sidebar view."""
        path = canonical(path)
        navigable = view in (FileView.ALL, FileView.PERSONAL)
        if not navigable and path != '/':
            fail(400, 'This view uses the file root')
        if tag is not None and view != FileView.TAGS:
            fail(400, 'Select Tags to use a tag filter')
        cred = account(user)
        if navigable:
            return {'path': path, 'items': list_directory(cred, path, view)}
        if view == FileView.TEAM_FOLDERS:
            return {'path': path, 'items': list_team_folders(cred)}
        if view == FileView.RECENT:
            return {'path': path, 'items': list_recent(cred)}
        if view in SHARE_VIEWS:
            return {'path': path, 'items': list_shares(cred, view)}
        if view == FileView.TAGS and tag is None:
            url = nc + DAV_ENDPOINT + 'systemtags/'
            _, content = request('PROPFIND', url, cred, expected=(207,),
                                 headers={**XML_HEADERS, 'Depth': '1'}, content=TAG_PROPFIND)
            return {'path': path, 'items': [], 'tags': parse_tags(content, url)}
        _, content = request('REPORT', root(cred), cred, expected=(207,), headers=XML_HEADERS,
                             content=filter_report(int(tag) if tag is not None else None))
        return {'path': path, 'items': sorted_items(parse_search_results(content, root(cred)))}

    def check_creation(
        response: httpx.Response, *, name_conflicts: tuple[int, ...], unknown: str,
    ) -> None:
        """Report DAV creation failures without exposing the upstream body."""
        status = response.status_code
        if status in name_conflicts:
            fail(409, 'A file or folder with that name already exists')
        if status == 409:
            fail(409, 'The destination folder is unavailable')
        if status == 507:
            fail(507, 'Nextcloud does not have enough storage')
        if status == 423:
            fail(423, 'The destination is locked in Nextcloud. Try again shortly.')
        if status >= 500 or (200 <= status < 300 and status != 201):
            fail(502, unknown)
        check(response, (201,))

    @app.post('/folders', status_code=201)
    def create_folder(folder: NewFolder, user: str = Depends(identity)) -> dict[str, str]:
        """Create a single directory without changing existing items."""
        name = folder.name
        if not name.strip() or '/' in name or parts('/' + name) != [name]:
            fail(400, 'Enter a single folder name')
        path = canonical(folder.parent).rstrip('/') + '/' + name
        cred = account(user)
        try:
            with client(cred) as c, c.stream('MKCOL', dav_url(cred, path)) as response:
                if response.status_code == 400:
                    fail(400, 'Nextcloud rejected the folder name')
                check_creation(response, name_conflicts=(405, 412), unknown=FOLDER_OUTCOME_UNKNOWN)
        except httpx.HTTPError:
            fail(502, FOLDER_OUTCOME_UNKNOWN)
        return {'path': path}

    def create_file(cred: Credential, path: str, file: BinaryIO, length: int) -> None:
        """Send a create-only WebDAV PUT for the validated file and destination."""
        headers = {
            'Content-Type': 'application/octet-stream',
            'Content-Length': str(length),
            'If-None-Match': '*',
        }
        try:
            with client(cred) as c, c.stream(
                'PUT', dav_url(cred, path), headers=headers,
                content=iter(lambda: file.read(FILE_CHUNK_BYTES), b''),
            ) as response:
                check_creation(response, name_conflicts=(412,), unknown=UPLOAD_OUTCOME_UNKNOWN)
        except httpx.HTTPError:
            fail(502, UPLOAD_OUTCOME_UNKNOWN)

    @app.put('/upload', status_code=201)
    async def upload(request: Request, path: str, user: str = Depends(identity)) -> dict[str, str]:
        """Create a new file inside the linked account's existing file tree."""
        if not parts(path) or path.endswith('/'):
            fail(400, 'Select a destination filename')
        cred = await run_in_threadpool(account, user)
        try:
            with TemporaryFile() as file:
                length = await spool_upload(request, file, upload_limit)
                await run_in_threadpool(create_file, cred, path, file, length)
        except ClientDisconnect:
            fail(400, 'The upload was interrupted')
        except OSError:
            fail(503, 'Temporary upload storage is unavailable')
        return {'path': path}

    @app.get('/open')
    def open_in_nextcloud(path: str, user: str = Depends(identity)) -> RedirectResponse:
        """Resolve the selected file or folder to a private Nextcloud web link.

        Args:
            path: Absolute path within the linked user's file root.
            user: Primary mailbox authenticated by the SOGo session.

        Returns:
            A redirect requiring the browser's own Nextcloud session.

        Raises:
            HTTPException: The selection is invalid or its ID cannot be verified.
        """
        target = parts(path)
        if not target:
            fail(400, 'Select a file or subdirectory to open')
        cred = account(user)
        _, content = request('PROPFIND', dav_url(cred, path), cred, expected=(207,),
                             headers={**XML_HEADERS, 'Depth': '0'}, content=FILE_ID_PROPFIND)
        # Never use the DAV href itself as a browser redirect target.
        matches = [props.get(OC + 'fileid') for names, props in read_properties(content, root(cred))
                   if names == target]
        element = matches[0] if len(matches) == 1 else None
        file_id = element.text if element is not None and not len(element) else None
        if not file_id or not re.fullmatch(r'[1-9][0-9]{0,18}', file_id):
            fail(502, 'Nextcloud returned an invalid file ID')
        return RedirectResponse(f'{nc}/index.php/f/{file_id}', status_code=303)

    def open_file(path, user):
        names = parts(path)
        if not names:
            fail(400, 'Select a file, not the root directory')
        cred = account(user)
        c = client(cred)
        try:
            r = c.send(c.build_request('GET', dav_url(cred, path)), stream=True)
            check(r, (200,))
        except BaseException as exc:
            c.close()
            if isinstance(exc, httpx.HTTPError):
                fail(502, 'Could not download from Nextcloud')
            raise
        disposition = "attachment; filename*=UTF-8''" + quote(names[-1], safe='')
        return c, r, {'Content-Disposition': disposition, 'X-Content-Type-Options': 'nosniff'}

    @app.get('/download')
    def download(path: str, user: str = Depends(identity)):
        c, r, headers = open_file(path, user)
        def stream():
            try:
                yield from r.iter_bytes(chunk_size=65536)
            finally:
                r.close()
                c.close()
        return StreamingResponse(stream(), media_type='application/octet-stream', headers=headers)

    @app.get('/attachment')
    def attachment(path: str, user: str = Depends(identity)):
        """Buffer a complete attachment after enforcing the configured size limit."""
        c, r, headers = open_file(path, user)
        try:
            data = read_bounded_file(
                r, limit,
                size_error='File exceeds the attachment limit; share a link instead',
                encoding_error='Nextcloud returned an unsupported attachment encoding',
            )
        except httpx.HTTPError:
            fail(502, 'Could not download the attachment')
        finally:
            r.close()
            c.close()

        async def chunks() -> AsyncIterator[bytes]:
            """Send bounded chunks so slow recipients apply backpressure."""
            for offset in range(0, len(data), FILE_CHUNK_BYTES):
                yield bytes(data[offset:offset + FILE_CHUNK_BYTES])

        headers['Content-Length'] = str(len(data))
        return StreamingResponse(chunks(), media_type='application/octet-stream', headers=headers)

    @app.get('/thumbnail')
    def thumbnail(path: str, user: str = Depends(identity)) -> Response:
        """Return a generated gallery thumbnail for a readable Nextcloud file.

        Args:
            path: Logical file path in the linked account.
            user: Authenticated SOGo mailbox.

        Returns:
            A bounded raster image that can render on the SOGo origin.
        """
        path = canonical(path)
        if path == '/':
            fail(400, 'Select a file, not the root directory')
        cred = account(user)
        params = {
            'file': path, **THUMBNAIL_SIZE, 'a': '1',
            'mode': 'fill', 'forceIcon': '0', 'mimeFallback': '0',
        }
        try:
            with client(cred) as c, c.stream(
                'GET', nc + THUMBNAIL_ENDPOINT, params=params, timeout=THUMBNAIL_TIMEOUT,
            ) as response:
                # Nextcloud can report a disabled or unsupported preview as either status.
                if response.status_code in (400, 404):
                    fail(404, THUMBNAIL_UNAVAILABLE)
                check(response, (200,))
                media_type = response.headers.get('content-type', '').partition(';')[0].strip().lower()
                if media_type not in THUMBNAIL_TYPES:
                    fail(404, THUMBNAIL_UNAVAILABLE)
                data = read_bounded_file(
                    response, THUMBNAIL_LIMIT,
                    size_error='Nextcloud thumbnail exceeds the size limit',
                    encoding_error='Nextcloud returned an unsupported thumbnail encoding',
                )
        except httpx.HTTPError:
            fail(502, 'Could not load a thumbnail from Nextcloud')

        if not matches_thumbnail_type(data, media_type):
            fail(404, THUMBNAIL_UNAVAILABLE)
        return Response(bytes(data), media_type=media_type, headers={'Cross-Origin-Resource-Policy': 'same-origin'})

    @app.post('/share')
    def share(item: Share, user: str = Depends(identity)):
        """Create a public link and resolve or surface uncertain outcomes."""
        path = canonical(item.path)
        if path == '/':
            fail(400, 'Select a file or subdirectory to share')
        cred = account(user)
        fields = {'path': path, 'shareType': '3', 'permissions': '1',
                  'expireDate': (date.today() + timedelta(days=item.days)).isoformat()}
        if item.password:
            password = item.password.get_secret_value()
            if len(password) > 256:
                fail(400, 'Share password too long')
            if password:
                fields['password'] = password
        try:
            data = ocs('POST', SHARES_ENDPOINT, cred, data=fields)
        except HTTPException as error:
            if error.status_code != 502:
                raise
            fail(502, SHARE_OUTCOME_UNKNOWN)
        if not isinstance(data, dict):
            fail(502, SHARE_OUTCOME_UNKNOWN)
        share_id = data.get('id')
        try:
            url = safe_url(data.get('url'), nc, ['/s/', '/index.php/s/'])
            if url.endswith('/s/'):
                fail(502, 'Nextcloud returned a share URL without a token')
        except (HTTPException, ValueError):
            # A successful create response identifies its new share. Only a
            # validated numeric ID can be used to address it for cleanup.
            if not re.fullmatch(r'[1-9][0-9]{0,19}', str(share_id)):
                fail(502, SHARE_OUTCOME_UNKNOWN)
            try:
                ocs('DELETE', f'{SHARES_ENDPOINT}/{share_id}', cred)
            except HTTPException:
                fail(502, SHARE_OUTCOME_UNKNOWN)
            fail(502, 'Nextcloud returned an unusable link. The new share was revoked.')
        return {'url': url, 'expires': data.get('expiration'), 'id': share_id}

    return app
