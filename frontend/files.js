/* SOGo Files: no build step, no framework dependency beyond the host UI. */
(() => {
  'use strict';
  if (window.__sogoFilesLoaded) return;
  window.__sogoFilesLoaded = true;
  const API = '/SOGo/files-api';
  const SHARE_OUTCOME_UNKNOWN = 'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.';
  // SOGo loads this script from its static WebServerResources directory.
  const script = document.currentScript;
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = new URL('files.css', script?.src || location.href).href;
  document.head.append(css);

  const NAV = '.sg-toolbar-group-last';
  const INPUT = '#mailEditor input#fileInput[type="file"]';
  let active = null;

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function button(text, fn, cls = '') {
    const b = el('button', text, `md-button sf-button ${cls}`);
    b.type = 'button';
    b.addEventListener('click', event => { event.preventDefault(); event.stopPropagation(); fn(event); });
    return b;
  }
  function url(endpoint, path) {
    return API + endpoint + (path === undefined ? '' : '?' + new URLSearchParams({path}));
  }
  async function call(endpoint, method = 'GET', body) {
    const res = await fetch(API + endpoint, {
      method, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      headers: {'X-SOGo-Files': '1', ...(body !== undefined ? {'Content-Type':'application/json'} : {})},
      ...(body !== undefined ? {body: JSON.stringify(body)} : {})
    });
    if (!res.ok) {
      let detail;
      try { detail = (await res.json()).detail; } catch (_) { /* gateway may return HTML */ }
      if (typeof detail === 'string') throw new Error(detail);
      if (endpoint === '/share' && res.status >= 500) throw new Error(SHARE_OUTCOME_UNKNOWN);
      throw new Error(`Request failed (${res.status}). Check your SOGo session.`);
    }
    return res.json();
  }
  function size(bytes) {
    if (bytes == null) return '';
    if (bytes < 1024) return `${bytes} B`;
    const u = Math.min(3, Math.floor(Math.log(bytes) / Math.log(1024)));
    return `${(bytes / 1024 ** u).toFixed(1)} ${['B','KiB','MiB','GiB'][u]}`;
  }
  function humanDate(value) {
    const d = new Date(value || '');
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString();
  }
  function valid(s) { return active === s && s.root.isConnected; }
  function tell(s, message, error = false) {
    if (!valid(s)) return;
    s.status.textContent = message;
    s.status.classList.toggle('sf-error', error);
  }
  function close() {
    if (!active) return;
    const s = active;
    active = null;
    s.root.remove();
    s.trigger?.setAttribute('aria-expanded', 'false');
    if (s.trigger?.isConnected) s.trigger.focus();
  }
  function layout(s) {
    if (!valid(s) || s.input) return;
    const toolbar = s.trigger.closest('md-toolbar') || s.trigger.closest(NAV);
    if (toolbar) s.root.style.top = `${Math.max(0, toolbar.getBoundingClientRect().bottom)}px`;
  }
  function open(trigger, input = null) {
    if (active && active.trigger === trigger) { close(); return; }
    close();
    const root = el('section', undefined, 'sf-panel' + (input ? ' sf-picker' : ''));
    root.setAttribute('role', input ? 'dialog' : 'region');
    root.setAttribute('aria-label', input ? 'Attach from Nextcloud' : 'Nextcloud files');
    const header = el('header', undefined, 'sf-header');
    const title = el('h2', input ? 'Attach from Files' : 'Files');
    const account = el('span', '', 'sf-account');
    const closeButton = button('Close', close);
    header.append(title, account, closeButton);
    const controls = el('div', undefined, 'sf-controls');
    const crumbs = el('nav', undefined, 'sf-crumbs');
    crumbs.setAttribute('aria-label', 'File path');
    const status = el('div', '', 'sf-status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const body = el('div', undefined, 'sf-body');
    const shareBox = el('div', undefined, 'sf-share');
    shareBox.hidden = true;
    root.append(header, controls, crumbs, status, shareBox, body);
    const composer = input?.closest('#mailEditor');
    if (input && !composer) return;
    (composer || document.body).append(root);
    const s = {root, trigger, input, account, controls, crumbs, status, body, shareBox, path:'/', seq:0, busy:false, limit:0, flow:0};
    active = s;
    trigger.setAttribute('aria-expanded', 'true');
    layout(s);
    closeButton.focus();
    refresh(s);
  }
  async function refresh(s) {
    const version = ++s.seq;
    tell(s, 'Checking connection…');
    try {
      const st = await call('/status');
      if (!valid(s) || version !== s.seq) return;
      s.limit = st.attachmentMaxBytes;
      s.account.textContent = st.connected ? `Connected as ${st.account}` : '';
      s.controls.replaceChildren();
      s.body.replaceChildren();
      s.crumbs.replaceChildren();
      s.shareBox.hidden = true;
      if (!st.connected) {
        tell(s, 'Connect your Nextcloud account to browse files.');
        s.controls.append(button('Connect Nextcloud', () => connect(s), 'sf-primary'));
        return;
      }
      s.controls.append(button('Refresh', () => browse(s, s.path)), button('Disconnect', () => disconnect(s)));
      if (s.input) s.controls.append(el('span', `Attachment limit: ${size(s.limit)} per file`, 'sf-muted'));
      await browse(s, s.path);
    } catch (e) { tell(s, e.message, true); }
  }
  async function disconnect(s) {
    if (!confirm('Disconnect this Nextcloud account?')) return;
    try {
      ++s.flow;
      const result = await call('/disconnect', 'POST');
      if (valid(s)) {
        s.path = '/';
        await refresh(s);
        if (result.revokedInNextcloud === false) {
          tell(s, 'Disconnected. Revoke the app password in Nextcloud security settings.', true);
        }
      }
    } catch (e) { tell(s, e.message, true); }
  }
  async function connect(s) {
    if (!valid(s) || s.busy) return;
    s.busy = true;
    const flow = ++s.flow;
    try {
      const info = await call('/connect', 'POST');
      if (!valid(s) || s.flow !== flow) return;
      s.controls.replaceChildren();
      const a = el('a', 'Open Nextcloud authorization', 'md-button sf-button sf-primary');
      a.href = info.loginUrl; a.target = '_blank'; a.rel = 'noopener noreferrer';
      s.controls.append(a, button('Cancel', async () => { ++s.flow; s.busy = false; try { await call('/connect/cancel', 'POST'); } catch (e) { tell(s, e.message, true); return; } await refresh(s); }));
      tell(s, 'Open the authorization page, grant access, then return here.');
      const deadline = Date.now() + info.expiresIn * 1000;
      while (valid(s) && flow === s.flow && Date.now() < deadline) {
        await new Promise(resolve => setTimeout(resolve, 2500));
        if (!valid(s) || flow !== s.flow) return;
        const response = await call('/connect/poll', 'POST');
        if (response.connected) { await refresh(s); return; }
      }
      if (valid(s) && flow === s.flow) { await refresh(s); tell(s, 'Authorization timed out. Connect again.', true); }
    } catch (e) {
      if (valid(s) && flow === s.flow) { await refresh(s); tell(s, e.message, true); }
    } finally { if (flow === s.flow) s.busy = false; }
  }
  function breadcrumbs(s, path) {
    s.crumbs.replaceChildren(button('All files', () => browse(s, '/')));
    let full = '';
    for (const piece of path.split('/').filter(Boolean)) {
      full += '/' + piece;
      const target = full;
      s.crumbs.append(el('span', '›'), button(piece, () => browse(s, target)));
    }
  }
  async function browse(s, path) {
    if (!valid(s)) return;
    const version = ++s.seq;
    s.shareBox.hidden = true;
    s.body.replaceChildren();
    tell(s, 'Loading files…');
    try {
      const data = await call('/list?' + new URLSearchParams({path}));
      if (!valid(s) || s.seq !== version) return;
      s.path = data.path;
      breadcrumbs(s, s.path);
      render(s, data.items);
      tell(s, `${data.items.length} item${data.items.length === 1 ? '' : 's'}`);
    } catch (e) {
      if (valid(s) && s.seq === version) tell(s, e.message, true);
    }
  }
  function downloadLink(item, text='Download') {
    const a = el('a', text, 'md-button sf-button');
    a.href = url('/download', item.path);
    a.download = item.name; a.rel = 'noreferrer';
    return a;
  }
  function render(s, items) {
    if (!items.length) { s.body.append(el('p', 'This folder is empty.', 'sf-muted')); return; }
    const table = el('table', undefined, 'sf-table');
    const head = el('thead'); const tr = el('tr');
    for (const name of ['Name', 'Size', 'Modified', 'Actions']) tr.append(el('th', name));
    head.append(tr); table.append(head);
    const rows = el('tbody');
    for (const item of items) {
      const row = el('tr'); const name = el('td');
      const dir = item.type === 'directory';
      const icon = el('span', dir ? 'folder' : 'insert_drive_file', 'material-icons sf-icon');
      icon.setAttribute('aria-hidden', 'true');
      name.append(icon);
      if (dir) name.append(button(item.name, () => browse(s, item.path), 'sf-name'));
      else name.append(el('span', item.name, 'sf-filename'));
      const actions = el('td', undefined, 'sf-actions');
      if (!dir) actions.append(downloadLink(item));
      if (!s.input) actions.append(button('Share link', () => shareForm(s, item)));
      if (s.input && !dir) {
        const attach = button('Attach', () => attachFile(s, item, attach), 'sf-primary');
        if (item.size != null && item.size > s.limit) { attach.disabled = true; attach.title = 'File exceeds attachment limit'; }
        actions.append(attach);
      }
      row.append(name, el('td', size(item.size)), el('td', humanDate(item.modified)), actions);
      rows.append(row);
    }
    table.append(rows); s.body.append(table);
  }
  function shareForm(s, item) {
    s.shareBox.hidden = false;
    const box = s.shareBox;
    box.replaceChildren(el('strong', `Create public read-only link for ${item.name}`), el('p', 'Anyone with the link can access the file until expiry, subject to Nextcloud policy. Use a password for sensitive files.'));
    const daysLabel = el('label', 'Expires in days ');
    const days = el('input'); days.type = 'number'; days.min = '1'; days.max = '30'; days.required = true; days.value = '7';
    daysLabel.append(days);
    const pwLabel = el('label', 'Password (optional) ');
    const pw = el('input'); pw.type = 'password'; pw.maxLength = 256; pw.autocomplete = 'new-password';
    pwLabel.append(pw);
    const submit = button('Create link', async () => {
      if (!days.reportValidity() || submit.disabled) return;
      submit.disabled = true;
      try {
        const result = await call('/share', 'POST', {path:item.path, days:Number(days.value), password:pw.value || null});
        if (typeof result?.url !== 'string' || !result.url) throw new Error(SHARE_OUTCOME_UNKNOWN);
        if (!valid(s)) return;
        if (!box.contains(submit)) { tell(s, 'Link created. Manage it in Nextcloud if needed.'); return; }
        const input = el('input'); input.type = 'text'; input.readOnly = true; input.value = result.url;
        const copy = button('Copy link', async () => {
          try { await navigator.clipboard.writeText(input.value); tell(s, 'Link copied.'); }
          catch (_) { input.focus(); input.select(); tell(s, 'Select and copy the link manually.'); }
        });
        box.replaceChildren(el('strong', 'Share link created'), input, copy, button('Done', () => { box.hidden = true; box.replaceChildren(); }));
        tell(s, 'Manage or revoke this link in Nextcloud.');
      } catch (e) {
        const detail = e instanceof TypeError || e instanceof SyntaxError ? SHARE_OUTCOME_UNKNOWN : e.message;
        tell(s, detail, true);
      }
      finally { pw.value = ''; submit.disabled = false; }
    }, 'sf-primary');
    box.append(daysLabel, pwLabel, submit, button('Cancel', () => { pw.value=''; box.hidden=true; box.replaceChildren(); }));
  }
  async function attachFile(s, item, trigger) {
    if (!valid(s) || s.busy) return;
    const input = s.input;
    if (!input?.isConnected || !input.matches(INPUT)) { tell(s, 'The original draft is no longer available.', true); return; }
    if (typeof DataTransfer !== 'function' || typeof File !== 'function') { tell(s, 'Browser cannot inject attachments. Download the file and attach it normally.', true); return; }
    s.busy = true; trigger.disabled = true;
    tell(s, `Downloading ${item.name} for this draft…`);
    try {
      const res = await fetch(url('/attachment', item.path), {credentials:'same-origin', cache:'no-store', redirect:'error', headers:{'X-SOGo-Files':'1'}});
      if (res.status === 503) throw new Error('Attachments are temporarily unavailable. Try again shortly.');
      if (!res.ok) throw new Error(`Attachment fetch failed (${res.status}). Download manually or share a link instead.`);
      const blob = await res.blob();
      if (blob.size > s.limit) throw new Error('Attachment size exceeds limit.');
      if (!valid(s) || !input.isConnected || !input.matches(INPUT)) return;
      const dt = new DataTransfer();
      dt.items.add(new File([blob], item.name, {type:'application/octet-stream'}));
      input.files = dt.files;
      if (input.files.length !== 1 || input.files[0].name !== item.name) throw new Error('Browser rejected the attachment.');
      // Uses SOGo's existing angular-file-upload nv-file-select listener.
      input.dispatchEvent(new Event('change', {bubbles:true}));
      close();
      // Do not infer success from dispatchEvent. SOGo owns upload, progress and errors.
      const editor = input.closest('#mailEditor');
      if (editor) {
        const note = el('p', 'File handed to SOGo. Verify it appears in the attachment list and finishes uploading before sending.', 'sf-attachment-note');
        note.setAttribute('role', 'status');
        editor.querySelector('.sf-attachment-note')?.remove();
        (editor.querySelector('.sg-mail-editor-attachments') || editor).append(note);
        setTimeout(() => note.remove(), 15000);
      }
    } catch (e) { tell(s, `${e.message} You can still download and attach manually.`, true); }
    finally { s.busy = false; trigger.disabled = false; }
  }
  function inject() {
    if (active && (!active.root.isConnected || !active.trigger.isConnected || (active.input && !active.input.isConnected))) close();
    for (const nav of document.querySelectorAll(NAV)) {
      if (nav.querySelector('.sf-nav')) continue;
      const b = button('Files', () => open(b), 'sf-nav');
      b.setAttribute('aria-expanded', 'false');
      const icon = el('span', 'folder', 'material-icons sf-icon');
      icon.setAttribute('aria-hidden', 'true'); b.prepend(icon);
      // Place after the mail icon when available; fallback to beginning of group.
      const mail = [...nav.children].find(n => n.querySelector('md-icon')?.textContent.trim() === 'email');
      if (mail) mail.after(b); else nav.prepend(b);
    }
    for (const input of document.querySelectorAll(INPUT)) {
      const parent = input.parentElement;
      if (parent.querySelector('.sf-attach')) continue;
      const b = button('Attach from Files', () => open(b, input), 'sf-attach');
      b.setAttribute('aria-expanded', 'false');
      parent.append(b);
    }
  }
  // Avoid running on every DOM mutation synchronously; SOGo re-renders Angular views.
  let scheduled = false;
  const observer = new MutationObserver(() => {
    if (!scheduled) { scheduled = true; requestAnimationFrame(() => { scheduled = false; inject(); }); }
  });
  function start() { observer.observe(document.body, {childList:true, subtree:true}); inject(); }
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start, {once:true});
  window.addEventListener('resize', () => { if (active) layout(active); });
  document.addEventListener('keydown', e => {
    if (active && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
  }, true);
  // Close the overlay when choosing a different SOGo module.
  document.addEventListener('click', e => {
    if (active && !active.input && e.target.closest(NAV) && !e.target.closest('.sf-nav')) close();
  }, true);
})();
