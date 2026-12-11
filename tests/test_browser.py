"""Optional offline Chromium smoke test. Host fixture, not real SOGo/Angular."""
from pathlib import Path
import json
import os
import shutil
from urllib.parse import urlsplit, parse_qs
import pytest

playwright = pytest.importorskip('playwright.sync_api')
CHROMIUM = os.getenv('CHROMIUM_PATH') or shutil.which('chromium')
pytestmark = pytest.mark.skipif(not CHROMIUM or os.getenv('RUN_BROWSER_TESTS') != '1', reason='Opt in with RUN_BROWSER_TESTS=1 and a local Chromium executable')
FRONT = Path(__file__).resolve().parents[1] / 'frontend'
BASE = 'http://localhost:8765'
HTML = '''<!doctype html><html><head><meta charset="utf-8"><title>SOGo fixture</title></head><body>
<md-toolbar><div class="sg-toolbar-group-last"><button><md-icon>email</md-icon></button></div></md-toolbar>
<main>Mail fixture</main><md-dialog id="mailEditor" style="display:none;width:900px;height:650px;position:relative;">
<div class="sg-mail-editor-attachments"><input type="file" id="fileInput" nv-file-select="nv-file-select" uploader="editor.uploader"></div>
<div id="attached"></div></md-dialog>
<script src="/fixture.js"></script><script src="/static/files.js"></script></body></html>'''
FIXTURE = '''document.querySelector('#fileInput').addEventListener('change', e => {
  document.querySelector('#attached').textContent = e.target.files[0].name + ':' + e.target.files[0].size;
});'''


@pytest.mark.parametrize('share_failure', ['connection-reset', 'gateway-html'])
def test_browser_workflow(share_failure: str):
    """Verify an uncertain share result, a successful share, and the draft handoff."""
    state = {'connected': False, 'share': None, 'path': None}
    errors = []
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROMIUM, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1200, 'height': 850})
        page.on('pageerror', lambda e: errors.append(str(e)))
        def route(r):
            u = urlsplit(r.request.url)
            if u.path == '/':
                return r.fulfill(body=HTML, content_type='text/html', headers={'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'"})
            if u.path == '/fixture.js':
                return r.fulfill(body=FIXTURE, content_type='application/javascript')
            if u.path.startswith('/static/'):
                p = FRONT / u.path.split('/')[-1]
                return r.fulfill(body=p.read_text(), content_type='text/css' if p.suffix == '.css' else 'application/javascript')
            ep = u.path.removeprefix('/SOGo/files-api')
            path = parse_qs(u.query).get('path', ['/'])[0]
            if ep == '/status':
                data = {'connected':state['connected'],'account':'alice','attachmentMaxBytes':1024}
            elif ep == '/connect':
                data = {'loginUrl':'https://cloud.example.test/login/v2/flow/123','expiresIn':30}
            elif ep == '/connect/poll':
                state['connected'] = True
                data = {'connected':True}
            elif ep == '/list':
                state['path'] = path
                data = {'path':path,'items':([{'name':'Documents','path':'/Documents','type':'directory','size':None,'modified':None}] if path=='/' else [{'name':'hello & world.txt','path':'/Documents/hello & world.txt','type':'file','size':7,'modified':'Thu, 10 Dec 2026 10:00:00 GMT'}])}
            elif ep == '/share':
                state['share'] = json.loads(r.request.post_data)
                data = {'url':'https://cloud.example.test/s/share','id':'123'}
            elif ep in ('/attachment','/download'):
                return r.fulfill(body=b'example', content_type='application/octet-stream', headers={'Content-Disposition': 'attachment; filename="hello.txt"'})
            else:
                return r.fulfill(status=404, body='Not found')
            return r.fulfill(body=json.dumps(data), content_type='application/json')
        page.route(BASE+'/**', route)
        page.goto(BASE+'/')
        page.get_by_role('button',name='Files',exact=True).click()
        page.get_by_role('button',name='Connect Nextcloud').click()
        page.get_by_text('Open Nextcloud authorization').wait_for()
        # Mock poll completion (no actual remote authorization in this harness).
        page.get_by_role('button',name='Documents').click(timeout=10000)
        page.get_by_text('hello & world.txt', exact=True).wait_for()
        assert state['path'] == '/Documents'
        with page.expect_download() as downloaded:
            page.get_by_role('link',name='Download').click()
        assert downloaded.value.suggested_filename
        page.get_by_role('button',name='Share link').click()
        def fail_share_once(route):
            """Simulate a lost confirmation after the browser submits a share."""
            if share_failure == 'connection-reset':
                route.abort('connectionreset')
            else:
                route.fulfill(status=502, content_type='text/html', body='<h1>Bad Gateway</h1>')

        page.route(BASE + '/SOGo/files-api/share', fail_share_once, times=1)
        page.get_by_role('button',name='Create link').click()
        playwright.expect(page.get_by_role('status')).to_have_text(
            'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.'
        )
        page.get_by_role('button',name='Create link').click()
        playwright.expect(page.locator('.sf-share input[type=text]')).to_have_value('https://cloud.example.test/s/share')
        assert state['share']['days'] == 7
        page.get_by_role('button',name='All files').click()
        playwright.expect(page.get_by_role('button',name='Documents')).to_have_count(1)
        page.get_by_role('button',name='Close').click()
        page.locator('#mailEditor').evaluate("el => el.style.display='block'")
        page.get_by_role('button',name='Attach from Files').click()
        page.get_by_role('button',name='Documents').click()
        page.get_by_role('button',name='Attach',exact=True).click()
        playwright.expect(page.locator('#attached')).to_have_text('hello & world.txt:7')
        assert page.locator('.sf-picker').count() == 0
        assert not errors, errors
        browser.close()
