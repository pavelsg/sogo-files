"""Provide a disposable Nextcloud account and sample files for local UI preview."""

import base64
import hashlib
import struct
import time
import zlib
from dataclasses import dataclass
from email.utils import formatdate
from pathlib import PurePosixPath
from urllib.parse import parse_qs, quote
from xml.etree import ElementTree as ET

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from backend.app import create_app
from backend.store import AccountStore, Credential

CLOUD_ORIGIN = 'https://nextcloud.preview.invalid'
CLOUD_UID = 'demo'
CLOUD_PASSWORD = 'sample-app-password'
MAILBOX = 'alex@one.test'
MYSQL_DSN = 'mysql://sogo_files:local-fixture-only@127.0.0.1:3306/sogo_files?tls=disabled'
DAV = '{DAV:}'
OC = '{http://owncloud.org/ns}'
NC = '{http://nextcloud.org/ns}'
DAV_FILES = f'/remote.php/dav/files/{CLOUD_UID}'
DAV_TEAMS = f'/remote.php/dav/groupfolders/{CLOUD_UID}'
TAG_ROOT = '/remote.php/dav/systemtags'
SHARES = '/ocs/v2.php/apps/files_sharing/api/v1'
AUTH = 'Basic ' + base64.b64encode(f'{CLOUD_UID}:{CLOUD_PASSWORD}'.encode()).decode()
IMAGE_WIDTH = 480
IMAGE_HEIGHT = 240


@dataclass(frozen=True)
class SampleFile:
    """Keep the original file bytes, MIME type and optional preview separate."""

    content: bytes
    media_type: str
    preview: bytes | None = None


def sample_pixels() -> bytes:
    """Create a small landscape as RGB pixels for the sample image and PDF."""
    pixels = bytearray()
    for y in range(IMAGE_HEIGHT):
        for x in range(IMAGE_WIDTH):
            if (x - 360) ** 2 + (y - 65) ** 2 < 27 ** 2:
                color = (251, 199, 110)
            elif y > 172 + abs(x - 270) // 6:
                color = (53, 107, 105)
            elif y > 91 + abs(x - 155) // 2:
                color = (105, 149, 144)
            else:
                color = (196 - y // 6, 221 - y // 8, 226 - y // 10)
            pixels.extend(color)
    return bytes(pixels)


def sample_image(pixels: bytes) -> bytes:
    """Encode the fixture pixels as PNG for the image and PDF preview."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        """Encode a PNG chunk with its length and checksum."""
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))

    stride = IMAGE_WIDTH * 3
    rows = b''.join(b'\0' + pixels[offset:offset + stride] for offset in range(0, len(pixels), stride))
    header = struct.pack('!2I5B', IMAGE_WIDTH, IMAGE_HEIGHT, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def sample_pdf(pixels: bytes) -> bytes:
    """Build a one-page fixture PDF containing the same image as its preview."""
    content = b'q %d 0 0 %d 0 0 cm /Figure Do Q' % (IMAGE_WIDTH, IMAGE_HEIGHT)
    compressed = zlib.compress(pixels)
    objects = (
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        (b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R '
         b'/Resources << /XObject << /Figure 5 0 R >> >> >>') % (IMAGE_WIDTH, IMAGE_HEIGHT),
        b'<< /Length %d >>\nstream\n%s\nendstream' % (len(content), content),
        (b'<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB '
         b'/BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream')
        % (IMAGE_WIDTH, IMAGE_HEIGHT, len(compressed), compressed),
    )
    document = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document.extend(b'%d 0 obj\n%s\nendobj\n' % (number, body))
    start = len(document)
    document.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets:
        document.extend(b'%010d 00000 n \n' % offset)
    document.extend(b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % start)
    return bytes(document)


PIXELS = sample_pixels()
PHOTO = sample_image(PIXELS)
FILES = {
    '/Read me.txt': SampleFile(
        b'SOGo Files local preview\n\nOpen Documents for a sample note and PDF.\n'
        b'Select a filename to preview it before downloading or attaching it.\n',
        'text/plain',
    ),
    '/Project photo.png': SampleFile(PHOTO, 'image/png', PHOTO),
    '/Documents/Meeting notes.txt': SampleFile(
        b'Meeting notes\n\n- Review the updated timeline.\n- Attach the final copy to the draft.\n',
        'text/plain',
    ),
    '/Documents/Project brief.pdf': SampleFile(sample_pdf(PIXELS), 'application/pdf', PHOTO),
    '/Team space/Team checklist.txt': SampleFile(
        b'Team checklist\n\n- Review the project brief.\n- Confirm the next meeting.\n', 'text/plain',
    ),
    '/Sample archive.bin': SampleFile(b'Sample file without a preview.\n', 'application/octet-stream'),
}
DIRECTORIES = ('/', '/Documents', '/Team space')
TEAM_PATH = '/Team space'
MODIFIED = formatdate(time.time(), usegmt=True)


def dav_entry(root: ET.Element, href: str) -> ET.Element:
    """Append one successful DAV response and return its property element."""
    entry = ET.SubElement(root, DAV + 'response')
    ET.SubElement(entry, DAV + 'href').text = quote(href, safe='/')
    propstat = ET.SubElement(entry, DAV + 'propstat')
    ET.SubElement(propstat, DAV + 'status').text = 'HTTP/1.1 200 OK'
    return ET.SubElement(propstat, DAV + 'prop')


def file_listing(paths: list[str], *, team_home: bool = False) -> httpx.Response:
    """Return one DAV multistatus with the requested sample paths."""
    root = ET.Element(DAV + 'multistatus')
    for path in paths:
        href = (DAV_TEAMS if team_home else DAV_FILES) + path
        is_directory = path in DIRECTORIES
        if is_directory and not href.endswith('/'):
            href += '/'
        prop = dav_entry(root, href)
        resource_type = ET.SubElement(prop, DAV + 'resourcetype')
        ET.SubElement(prop, DAV + 'getlastmodified').text = MODIFIED
        ET.SubElement(prop, OC + 'permissions').text = 'RGDNVW'
        ET.SubElement(prop, OC + 'owner-id').text = CLOUD_UID
        if path == TEAM_PATH or path.startswith(TEAM_PATH + '/'):
            ET.SubElement(prop, NC + 'mount-type').text = 'group'
        if is_directory:
            ET.SubElement(resource_type, DAV + 'collection')
        else:
            sample = FILES[path]
            ET.SubElement(prop, DAV + 'getcontenttype').text = sample.media_type
            ET.SubElement(prop, DAV + 'getcontentlength').text = str(len(sample.content))
        if team_home and path == TEAM_PATH:
            ET.SubElement(prop, NC + 'mount-point').text = TEAM_PATH
            ET.SubElement(prop, DAV + 'displayname').text = 'Team space'
    return httpx.Response(207, content=ET.tostring(root), headers={'Content-Type': 'application/xml'})


def ocs(data: object) -> httpx.Response:
    """Wrap sample data in the Nextcloud OCS success envelope."""
    return httpx.Response(200, json={'ocs': {'meta': {'statuscode': 200}, 'data': data}})


def mock_request(request: httpx.Request) -> httpx.Response:
    """Answer Nextcloud protocol requests without opening any cloud connection."""
    if request.url.scheme != 'https' or request.url.host != 'nextcloud.preview.invalid':
        return httpx.Response(404)
    if request.headers.get('authorization') != AUTH:
        return httpx.Response(401)
    method = request.method
    path = request.url.path.removesuffix('/')
    if method == 'GET' and path == '/index.php/core/preview.png':
        sample = FILES.get(request.url.params.get('file', ''))
        if sample and sample.preview:
            return httpx.Response(200, content=sample.preview, headers={'Content-Type': 'image/png'})
    if method == 'SEARCH' and path == '/remote.php/dav':
        return file_listing(list(FILES))
    if method == 'PROPFIND' and path == TAG_ROOT:
        root = ET.Element(DAV + 'multistatus')
        prop = dav_entry(root, TAG_ROOT + '/1')
        ET.SubElement(prop, OC + 'display-name').text = 'Project planning'
        ET.SubElement(prop, OC + 'user-visible').text = 'true'
        return httpx.Response(207, content=ET.tostring(root), headers={'Content-Type': 'application/xml'})
    if method == 'PROPFIND' and path == DAV_TEAMS:
        return file_listing(['/', TEAM_PATH], team_home=True)
    if method == 'REPORT' and path == DAV_FILES:
        if b'<oc:favorite>' in request.content:
            return file_listing(['/Read me.txt', '/Project photo.png'])
        if b'<oc:systemtag>1</oc:systemtag>' in request.content:
            return file_listing(['/Documents/Meeting notes.txt', '/Documents/Project brief.pdf'])
        return file_listing([])
    if path == DAV_FILES or path.startswith(DAV_FILES + '/'):
        file_path = path.removeprefix(DAV_FILES) or '/'
        if method == 'GET' and file_path in FILES:
            sample = FILES[file_path]
            return httpx.Response(200, content=sample.content, headers={'Content-Type': sample.media_type})
        if method == 'PROPFIND' and file_path in DIRECTORIES:
            parent = PurePosixPath(file_path)
            children = [name for name in (*DIRECTORIES, *FILES)
                        if name != file_path and PurePosixPath(name).parent == parent]
            return file_listing([file_path, *children])
    if method == 'GET' and path == SHARES + '/remote_shares':
        return ocs([])
    if path == SHARES + '/shares':
        if method == 'GET':
            if request.url.params.get('shared_with_me') == 'true':
                return ocs([{'path': '/Team space/Team checklist.txt', 'item_type': 'file',
                             'share_type': 0, 'permissions': 1}])
            return ocs([{'path': '/Documents/Project brief.pdf', 'item_type': 'file', 'share_type': 3}])
        if method == 'POST':
            expiry = parse_qs(request.content.decode()).get('expireDate', [None])[0]
            return ocs({'id': 42, 'url': CLOUD_ORIGIN + '/s/sample-preview', 'expiration': expiry})
    if method == 'DELETE' and path == '/ocs/v2.php/core/apppassword':
        return ocs([])
    return httpx.Response(404)


def create_preview_app() -> FastAPI:
    """Seed the disposable account and start the real Files API with a mock cloud."""
    key = base64.urlsafe_b64encode(hashlib.sha256(b'SOGo Files disposable preview').digest()).decode()
    store = AccountStore(MYSQL_DSN, key)
    store.initialize()
    store.put(MAILBOX, Credential(login=CLOUD_UID, uid=CLOUD_UID, password=SecretStr(CLOUD_PASSWORD)))
    return create_app({
        'NEXTCLOUD_URL': CLOUD_ORIGIN,
        'PUBLIC_ORIGIN': 'https://127.0.0.1:8784',
        'SOGO_INTERNAL_ORIGIN': 'http://127.0.0.1:20000',
        'MYSQL_DSN': MYSQL_DSN,
        'CREDENTIAL_KEY': key,
    }, transport=httpx.MockTransport(mock_request))
