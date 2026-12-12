/* SOGo Files: no build step, no framework dependency beyond the host UI. */
(() => {
  'use strict';
  if (window.__sogoFilesLoaded) return;
  window.__sogoFilesLoaded = true;
  const API = '/SOGo/files-api';
  // Nextcloud's mark from nextcloud/server, core/img/logo/logo.svg.
  const NEXTCLOUD_MARK = 'm128 7c-25.871 0-47.817 17.485-54.713 41.209-5.9795-12.461-18.642-21.209-33.287-21.209-20.304 0-37 16.696-37 37s16.696 37 37 37c14.645 0 27.308-8.7481 33.287-21.209 6.8957 23.724 28.842 41.209 54.713 41.209s47.817-17.485 54.713-41.209c5.9795 12.461 18.642 21.209 33.287 21.209 20.304 0 37-16.696 37-37s-16.696-37-37-37c-14.645 0-27.308 8.7481-33.287 21.209-6.8957-23.724-28.842-41.209-54.713-41.209zm0 22c19.46 0 35 15.54 35 35s-15.54 35-35 35-35-15.54-35-35 15.54-35 35-35zm-88 20c8.4146 0 15 6.5854 15 15s-6.5854 15-15 15-15-6.5854-15-15 6.5854-15 15-15zm176 0c8.4146 0 15 6.5854 15 15s-6.5854 15-15 15-15-6.5854-15-15 6.5854-15 15-15z';
  const SHARE_OUTCOME_UNKNOWN = 'Nextcloud may have created the link. Check sharing settings in Nextcloud before retrying.';
  const UPLOAD_OUTCOME_UNKNOWN = 'Nextcloud may have received the file. Refresh the folder before retrying.';
  const FOLDER_OUTCOME_UNKNOWN = 'Nextcloud may have created the folder. Refresh the listing before retrying.';
  // SOGo loads this script from its static WebServerResources directory.
  const script = document.currentScript;
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = new URL('files.css', script?.src || location.href).href;
  document.head.append(css);

  const NAV = '.sg-toolbar-group-last';
  const NATIVE_MODULE_PATH = /\/(?:Mail|Contacts|Calendar)\/?$/;
  const INPUT = '#mailEditor input#fileInput[type="file"]';
  const MESSAGE_ATTACHMENT_CARD = '.msg-body > div > .mailer_mailcontent:is(.msg-attachment-link, .msg-attachment-image) > .sg-mail-part[sg-compile] > md-card';
  const MAIL_DOWNLOAD_PATH = /^\/SOGo\/so\/[^/]+\/Mail\/(?:[^/]+\/)+asAttachment\/[^/]+$/;
  const PREFERENCES_SECTION = 'nextcloud';
  const NARROW = window.matchMedia('(max-width: 760px)');
  const THUMBNAIL_EXTENSIONS = /\.(?:avif|bmp|gif|heic|heif|jpe?g|png|tiff?|webp|pdf|docx?|od[ptsg]|pptx?|xlsx?|mp4|mov|webm)$/i;
  const VIEWS = {
    all: 'All files', personal: 'Personal files', recent: 'Recent', favorites: 'Favorites',
    'shared-with-you': 'Shared with you', 'shared-by-you': 'Shared by you', 'shared-by-link': 'Shared by link',
    'team-folders': 'Team folders', tags: 'Tags', 'folder-tree': 'Folder tree'
  };
  const layoutPreferences = {workspace: 'list', picker: 'list'};
  const FOLDER_VIEWS = ['all', 'personal', 'folder-tree'];
  const fileNames = new Intl.Collator(undefined, {numeric: true, sensitivity: 'base'});
  const listColumns = {
    name: {label: 'Name'},
    size: {label: 'Size', value: item => item.size},
    modified: {label: 'Modified', value: item => Date.parse(item.modified)}
  };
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
  // Filled 24px Material Icons from Google's material-design-icons repository (Apache-2.0).
  const ICONS = {
    email: 'M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z',
    search: 'M15.5 14h-.79l-.28-.27C15.41 12.59 16 11.11 16 9.5 16 5.91 13.09 3 9.5 3S3 5.91 3 9.5 5.91 16 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z',
    arrow_back: 'M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z',
    folder: 'M10 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2h-8l-2-2z',
    insert_drive_file: 'M6 2c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6H6zm7 7V3.5L18.5 9H13z',
    view_list: 'M3,14h4v-4H3V14z M3,19h4v-4H3V19z M3,9h4V5H3V9z M8,14h13v-4H8V14z M8,19h13v-4H8V19z M8,5v4h13V5H8z',
    view_module: 'M14.67,5v6.5H9.33V5H14.67z M15.67,11.5H21V5h-5.33V11.5z M14.67,19v-6.5H9.33V19H14.67z M15.67,12.5V19H21v-6.5H15.67z M8.33,12.5H3V19h5.33V12.5z M8.33,11.5V5H3v6.5H8.33z',
    more_vert: 'M12 8c1.1 0 2-.9 2-2s-.9-2-2-2-2 .9-2 2 .9 2 2 2zm0 2c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2zm0 6c-1.1 0-2 .9-2 2s.9 2 2 2 2-.9 2-2-.9-2-2-2z',
    close: 'M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z',
    file_download: 'M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z',
    open_in_new: 'M19 19H5V5h7V3H5c-1.11 0-2 .9-2 2v14c0 1.1.89 2 2 2h14c1.1 0 2-.9 2-2v-7h-2v7zM14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7z',
    attach_file: 'M16.5 6v11.5c0 2.21-1.79 4-4 4s-4-1.79-4-4V5c0-1.38 1.12-2.5 2.5-2.5s2.5 1.12 2.5 2.5v10.5c0 .55-.45 1-1 1s-1-.45-1-1V6H10v9.5c0 1.38 1.12 2.5 2.5 2.5s2.5-1.12 2.5-2.5V5c0-2.21-1.79-4-4-4S7 2.79 7 5v12.5c0 3.04 2.46 5.5 5.5 5.5s5.5-2.46 5.5-5.5V6h-1.5z',
    link: 'M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1zM8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z',
    person: 'M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z',
    history: 'M13 3c-4.97 0-9 4.03-9 9H1l3.89 3.89.07.14L9 12H6c0-3.87 3.13-7 7-7s7 3.13 7 7-3.13 7-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42C8.27 19.99 10.51 21 13 21c4.97 0 9-4.03 9-9s-4.03-9-9-9zm-1 5v5l4.28 2.54.72-1.21-3.5-2.08V8H12z',
    star: 'M12 17.27 18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z',
    people: 'M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5c-1.66 0-3 1.34-3 3s1.34 3 3 3zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5C6.34 5 5 6.34 5 8s1.34 3 3 3zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5c0-2.33-4.67-3.5-7-3.5zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5z',
    folder_shared: 'M20 6h-8l-2-2H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2zm-5 3c1.1 0 2 .9 2 2s-.9 2-2 2-2-.9-2-2 .9-2 2-2zm4 8h-8v-1c0-1.33 2.67-2 4-2s4 .67 4 2v1z',
    label: 'M17.63 5.84C17.27 5.33 16.67 5 16 5L5 5.01C3.9 5.01 3 5.9 3 7v10c0 1.1.9 1.99 2 1.99L16 19c.67 0 1.27-.33 1.63-.84L22 12l-4.37-6.16z',
    account_tree: 'M22 11V3h-7v3H9V3H2v8h7V8h2v10h4v3h7v-8h-7v3h-2V8h2v3z',
    chevron_left: 'M15.41 7.41L14 6l-6 6 6 6 1.41-1.41L10.83 12z',
    chevron_right: 'M10 6L8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z',
    menu: 'M3 18h18v-2H3v2zm0-5h18v-2H3v2zm0-7v2h18V6H3z',
    refresh: 'M17.65 6.35C16.2 4.9 14.21 4 12 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08c-.82 2.33-3.04 4-5.65 4-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z',
    settings: 'M19.14,12.94c0.04-0.3,0.06-0.61,0.06-0.94c0-0.32-0.02-0.64-0.07-0.94l2.03-1.58c0.18-0.14,0.23-0.41,0.12-0.61 l-1.92-3.32c-0.12-0.22-0.37-0.29-0.59-0.22l-2.39,0.96c-0.5-0.38-1.03-0.7-1.62-0.94L14.4,2.81c-0.04-0.24-0.24-0.41-0.48-0.41 h-3.84c-0.24,0-0.43,0.17-0.47,0.41L9.25,5.35C8.66,5.59,8.12,5.92,7.63,6.29L5.24,5.33c-0.22-0.08-0.47,0-0.59,0.22L2.74,8.87 C2.62,9.08,2.66,9.34,2.86,9.48l2.03,1.58C4.84,11.36,4.8,11.69,4.8,12s0.02,0.64,0.07,0.94l-2.03,1.58 c-0.18,0.14-0.23,0.41-0.12,0.61l1.92,3.32c0.12,0.22,0.37,0.29,0.59,0.22l2.39-0.96c0.5,0.38,1.03,0.7,1.62,0.94l0.36,2.54 c0.05,0.24,0.24,0.41,0.48,0.41h3.84c0.24,0,0.44-0.17,0.47-0.41l0.36-2.54c0.59-0.24,1.13-0.56,1.62-0.94l2.39,0.96 c0.22,0.08,0.47,0,0.59-0.22l1.92-3.32c0.12-0.22,0.07-0.47-0.12-0.61L19.14,12.94z M12,15.6c-1.98,0-3.6-1.62-3.6-3.6 s1.62-3.6,3.6-3.6s3.6,1.62,3.6,3.6S13.98,15.6,12,15.6z'
  };

  /** Create a decorative SVG without requiring an icon font or a network request. */
  function svgIcon(pathData, viewBox, cls) {
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg');
    const path = document.createElementNS(namespace, 'path');
    svg.setAttribute('viewBox', viewBox);
    svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    path.setAttribute('d', pathData);
    svg.append(path);
    return svg;
  }

  /** Create a Material icon using the standard 24 by 24 view box. */
  function materialIcon(name, cls = '') {
    return svgIcon(ICONS[name], '0 0 24 24', `sf-material-icon ${cls}`);
  }

  /** Create a compact toolbar button with a screen-reader label. */
  function iconButton(label, icon, fn, cls = '') {
    const node = button(undefined, fn, `sf-icon-button ${cls}`);
    node.setAttribute('aria-label', label);
    node.title = label;
    node.append(materialIcon(icon));
    return node;
  }

  /** Create an icon button using the Nextcloud mark and an accessible label. */
  function nextcloudButton(label, fn, cls) {
    const node = button(undefined, fn, cls);
    node.setAttribute('aria-label', label);
    node.title = label;
    node.append(svgIcon(NEXTCLOUD_MARK, '0 0 256 128', 'sf-nextcloud-icon'));
    return node;
  }

  function url(endpoint, path) {
    return API + endpoint + (path === undefined ? '' : '?' + new URLSearchParams({path}));
  }
  /** Call the authenticated Files bridge with JSON data or a raw file. */
  async function call(endpoint, method = 'GET', body, signal) {
    const binary = body instanceof Blob;
    const res = await fetch(API + endpoint, {
      method, signal, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      headers: {'X-SOGo-Files': '1', ...(body !== undefined
        ? {'Content-Type': binary ? 'application/octet-stream' : 'application/json'} : {})},
      ...(body !== undefined ? {body: binary ? body : JSON.stringify(body)} : {})
    });
    if (!res.ok) {
      let detail;
      try { detail = (await res.json()).detail; } catch (_) { /* gateway may return HTML */ }
      if (typeof detail === 'string') throw new Error(detail);
      if (endpoint === '/share' && res.status >= 500) throw new Error(SHARE_OUTCOME_UNKNOWN);
      if (endpoint === '/folders' && res.status >= 500) throw new Error(FOLDER_OUTCOME_UNKNOWN);
      if (binary && res.status === 413) throw new Error('File exceeds the upload size limit.');
      if (binary && res.status >= 500) throw new Error(UPLOAD_OUTCOME_UNKNOWN);
      throw new Error(`Request failed (${res.status}). Check your SOGo session.`);
    }
    return res.json();
  }

  /** Request a view or folder using the user's existing connection. */
  function list(path, view = 'all', tag = null, signal) {
    const params = new URLSearchParams({path});
    if (view !== 'all' && view !== 'folder-tree') params.set('view', view);
    if (tag) params.set('tag', tag.id);
    return call('/list?' + params, 'GET', undefined, signal);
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
    setStatus(s.status, message, error);
  }

  /** Show a status message in Files or in account settings. */
  function setStatus(status, message, error = false) {
    status.textContent = message;
    status.classList.toggle('sf-error', error);
  }
  /** Close Files and return focus to the control that opened it. */
  function close() {
    if (!active) return;
    const s = active;
    active = null;
    clearTimeout(s.search?.timer);
    closeRowMenu(s);
    closeShareForm(s);
    closeFolderForm(s);
    s.listRequest?.abort();
    s.saveRequest?.abort();
    for (const request of s.treeRequests ?? []) request.abort();
    if (s.save) s.root.close();
    s.root.remove();
    s.trigger?.setAttribute('aria-expanded', 'false');
    s.trigger?.removeAttribute('aria-current');
    if (s.hostModule) {
      const {link, disabled, tabIndex} = s.hostModule;
      link.setAttribute('disabled', disabled);
      if (tabIndex !== null) link.setAttribute('tabindex', tabIndex);
    }
    if (s.nativeSidebar) s.nativeSidebar.inert = s.nativeSidebarWasInert;
    if (s.trigger?.isConnected) s.trigger.focus();
  }
  /** Update the Files workspace or picker's styling from its resized host. */
  function layout(s) {
    if (!valid(s)) return;
    if (s.save) return;
    if (s.input) {
      stylePickerFromComposer(s.root, s.root.parentElement);
      return;
    }
    // Settings extends its toolbar beneath the module row. Files replaces that lower area.
    const rowBottom = s.trigger.closest(NAV)?.getBoundingClientRect().bottom;
    if (rowBottom > 0) s.root.style.top = `${rowBottom}px`;
    else s.root.style.removeProperty('top');
    const width = s.nativeSidebar ? Number.parseFloat(getComputedStyle(s.nativeSidebar).width) : 0;
    // Measure a rendered rail only. Uninitialized host elements can span the whole page.
    if (width > 0 && width < window.innerWidth / 2 && !NARROW.matches) {
      s.root.style.setProperty('--sf-sidebar-width', `${width}px`);
    }
    else s.root.style.removeProperty('--sf-sidebar-width');
  }

  /** Make Files the current module until its underlying SOGo view is restored. */
  function activateWorkspace(s) {
    s.trigger.setAttribute('aria-current', 'page');
    const group = s.trigger.closest(NAV);
    const current = [...group.querySelectorAll(':scope > a.md-icon-button[href][disabled]')].find(link =>
      link.origin === window.location.origin && NATIVE_MODULE_PATH.test(link.pathname));
    if (current) {
      // SOGo disables the link for its selected module. Re-enable it as the way back to that view.
      s.hostModule = {
        link: current,
        disabled: current.getAttribute('disabled'),
        tabIndex: current.getAttribute('tabindex')
      };
      current.removeAttribute('disabled');
      if (current.tabIndex < 0) current.removeAttribute('tabindex');
    }
    if (s.nativeSidebar) {
      s.nativeSidebarWasInert = s.nativeSidebar.inert;
      s.nativeSidebar.inert = true;
    }
  }

  /** Copy visible values from native SOGo elements into the Files theme. */
  function sampleTheme(root, tokens) {
    for (const [source, property, token] of tokens) {
      if (!source) continue;
      const style = window.getComputedStyle(source)[property];
      if (style && style !== 'transparent' && style !== 'rgba(0, 0, 0, 0)') {
        root.style.setProperty(token, style);
      }
    }
  }

  /**
   * Match the picker overlay to the surrounding composer dialog.
   *
   * @param {HTMLElement} root Attachment picker overlay.
   * @param {HTMLElement} composer Native composer containing the picker.
   */
  function stylePickerFromComposer(root, composer) {
    const toolbar = composer.querySelector(':scope > form > md-toolbar, :scope > md-toolbar');
    const tools = toolbar?.querySelector(':scope > .md-toolbar-tools');
    sampleTheme(root, [
      [composer, 'backgroundColor', '--sf-bg'],
      [composer, 'color', '--sf-fg'],
      [toolbar, 'backgroundColor', '--sf-picker-toolbar-bg'],
      [toolbar, 'color', '--sf-picker-toolbar-fg'],
      [toolbar, 'minHeight', '--sf-picker-toolbar-height'],
      [tools, 'paddingInlineStart', '--sf-picker-gutter']
    ]);
    alignPickerClose(root, tools);
  }

  /** Match the native close glyph's inset when it fits inside the composer. */
  function alignPickerClose(root, tools) {
    const icon = tools?.querySelector('[ng-click="editor.cancel()"] md-icon');
    const toolbarBox = tools?.getBoundingClientRect();
    const iconBox = icon?.getBoundingClientRect();
    const token = '--sf-picker-close-center';
    if (toolbarBox?.width && iconBox?.width) {
      const center = iconBox.x + iconBox.width / 2;
      const fromEnd = getComputedStyle(tools).direction === 'rtl'
        ? center - toolbarBox.left : toolbarBox.right - center;
      // The composer may be scaled during its opening animation.
      const inset = fromEnd * tools.clientWidth / toolbarBox.width;
      const hitRadius = parseFloat(getComputedStyle(root).getPropertyValue('--sf-picker-close-size')) / 2;
      if (inset >= hitRadius && inset <= tools.clientWidth / 2) {
        root.style.setProperty(token, `${inset}px`);
        return;
      }
    }
    root.style.removeProperty(token);
  }

  /** Read the active SOGo theme and user identity from its native sidebar. */
  function styleFromHost(s) {
    const native = document.querySelector('md-sidenav.md-sidenav-left');
    const toolbar = native?.querySelector(':scope > md-toolbar');
    const content = native?.querySelector(':scope > md-content');
    const selected = content?.querySelector('md-list-item.sg-selected, md-list-item.md-bg');
    const rightPane = document.querySelector('main .view-list md-content, main md-content.view-list');
    const name = toolbar?.querySelector('.sg-md-title');
    const email = toolbar?.querySelector('.md-caption');
    s.nativeSidebar = native;
    sampleTheme(s.root, [
      [toolbar, 'backgroundColor', '--sf-sidebar-header'],
      [toolbar, 'color', '--sf-sidebar-header-text'],
      [content, 'backgroundColor', '--sf-sidebar-background'],
      [content, 'color', '--sf-sidebar-text'],
      [selected, 'backgroundColor', '--sf-selected'],
      [selected, 'color', '--sf-selected-text'],
      [name, 'fontSize', '--sf-name-size'],
      [name, 'fontWeight', '--sf-name-weight'],
      [name, 'lineHeight', '--sf-name-line-height'],
      [email, 'fontSize', '--sf-email-size'],
      [email, 'fontWeight', '--sf-email-weight'],
      [email, 'lineHeight', '--sf-email-line-height'],
      [rightPane, 'backgroundColor', '--sf-bg'],
      [rightPane, 'color', '--sf-fg']
    ]);

    const displayName = name?.textContent.trim();
    const address = email?.textContent.trim();
    if (displayName) s.identity.textContent = displayName;
    if (address) s.identity.after(el('p', address, 'md-caption sf-sidebar-email'));

    const preferences = toolbar?.querySelector('a.md-icon-button[href]:not(.ng-hide)');
    if (preferences?.origin === window.location.origin) {
      const link = el('a', undefined, 'md-button md-icon-button sf-preferences');
      link.href = preferences.href;
      link.setAttribute('aria-label', 'Preferences');
      link.title = 'Preferences';
      link.append(materialIcon('settings'));
      s.sidebarHeader.append(link);
    }
  }

  /** Open Files, the composer picker, or a destination picker for a received attachment. */
  function open(trigger, {input = null, save = null} = {}) {
    if (active && active.trigger === trigger) { close(); return; }
    close();
    const picker = Boolean(input || save);
    const root = el(save ? 'dialog' : 'section', undefined, picker ? 'sf-panel sf-picker' : 'sf-panel');
    if (save) {
      root.classList.add('sf-save-picker');
      root.setAttribute('aria-modal', 'true');
      root.addEventListener('cancel', event => { event.preventDefault(); close(); });
    }
    root.setAttribute('role', picker ? 'dialog' : 'region');
    root.setAttribute('aria-label', save ? 'Save to Nextcloud' : input ? 'Attach from Nextcloud' : 'Nextcloud files');
    const header = el('header', undefined, picker ? 'sf-header md-toolbar-tools' : 'sf-header');
    const title = el('h2', save ? 'Save to Nextcloud' : input ? 'Attach from Files' : 'Files');
    title.tabIndex = -1;
    const account = el('span', '', 'sf-account');
    const closePicker = picker ? iconButton('Close', 'close', close, 'sf-picker-close') : null;
    const controls = el('div', undefined, 'sf-controls');
    const crumbs = el('nav', undefined, 'sf-crumbs');
    crumbs.setAttribute('aria-label', 'File path');
    const status = el('div', '', 'sf-status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const body = el('div', undefined, 'sf-body');
    const shareDialog = el('dialog', undefined, 'sf-action-dialog');
    shareDialog.setAttribute('aria-labelledby', 'sf-share-dialog-title');
    shareDialog.setAttribute('aria-modal', 'true');
    const layoutContext = input ? 'picker' : 'workspace';
    const s = {
      root, trigger, input, save, account, controls, crumbs, status, body, shareDialog,
      path: '/', view: 'all', tag: null, seq: 0, busy: false, limit: 0, connected: false,
      layoutContext, itemLayout: layoutPreferences[layoutContext], items: null, listSort: null
    };
    body.addEventListener('scroll', () => closeRowMenu(s, true));
    shareDialog.addEventListener('cancel', event => {
      event.preventDefault();
      closeShareForm(s, true);
    });
    s.layoutSwitch = createLayoutSwitch(s);
    if (!save) s.search = searchControls(s);
    if (closePicker) {
      header.append(title, account, closePicker);
      const toolbar = el('md-toolbar', undefined, 'sf-picker-toolbar');
      toolbar.append(header);
      const locationBar = el('div', undefined, 'sf-picker-location');
      s.refreshButton = iconButton('Refresh', 'refresh', () => refresh(s));
      locationBar.append(s.search?.location ?? crumbs);
      if (!save) locationBar.append(s.layoutSwitch);
      locationBar.append(s.refreshButton);
      root.append(toolbar, controls, locationBar, status, body);
      if (save) {
        const footer = el('footer', undefined, 'sf-save-footer');
        s.saveStatus = el('div', undefined, 'sf-save-status');
        s.saveStatus.setAttribute('role', 'status');
        s.saveButton = button('Save here', () => saveAttachment(s), 'sf-primary');
        s.saveButton.disabled = true;
        const filename = el('p', save.name, 'sf-save-filename');
        footer.append(filename, s.saveButton, s.saveStatus);
        root.append(footer);
        const hostToolbar = trigger.closest('.msg-body')?.closest('md-card-content')?.closest('md-card')
          ?.querySelector(':scope > md-toolbar');
        const nativeToolbar = hostToolbar || document.querySelector(NAV)?.closest('md-toolbar');
        sampleTheme(root, [
          [nativeToolbar, 'backgroundColor', '--sf-picker-toolbar-bg'],
          [nativeToolbar, 'color', '--sf-picker-toolbar-fg']
        ]);
      }
    } else {
      const surface = el('div', undefined, 'sf-surface');
      const drawer = iconButton('Browse file views', 'menu', () => setSidebarOpen(s, !s.drawerOpen), 'sf-drawer-button');
      drawer.setAttribute('aria-controls', 'sf-sidebar');
      drawer.setAttribute('aria-expanded', 'false');
      s.drawer = drawer;
      s.uploadStatus = el('div', undefined, 'sf-status sf-upload-status');
      s.uploadStatus.setAttribute('role', 'status');
      composeSidebar(s);
      title.classList.add('sf-screen-reader');
      header.append(drawer, s.search.location, s.layoutSwitch, controls);
      surface.append(header, s.uploadStatus, status, body);
      root.append(title, s.sidebar, surface);
      breadcrumbs(s);
      styleFromHost(s);
    }
    if (s.search) {
      const summary = el('div', undefined, 'sf-summary');
      status.replaceWith(summary);
      summary.append(status, s.search.pager.nav);
    }
    root.append(shareDialog);
    const composer = input?.closest('#mailEditor');
    if (input && !composer) return;
    (composer || document.body).append(root);
    active = s;
    trigger.setAttribute('aria-expanded', 'true');
    if (save) root.showModal();
    else if (!input) activateWorkspace(s);
    layout(s);
    (closePicker ?? title).focus();
    refresh(s);
  }

  /**
   * Create the presentation switch for the currently loaded listing.
   *
   * @param {Object} s Active Files workspace or picker state.
   * @returns {HTMLDivElement} Group of mutually exclusive layout controls.
   */
  function createLayoutSwitch(s) {
    const group = el('div', undefined, 'sf-layout-switch');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'File layout');
    group.hidden = true;
    for (const [mode, label, icon] of [['list', 'List view', 'view_list'], ['gallery', 'Gallery view', 'view_module']]) {
      const control = iconButton(label, icon, () => {
        if (s.itemLayout === mode) return;
        group.querySelector('[aria-pressed="true"]').setAttribute('aria-pressed', 'false');
        control.setAttribute('aria-pressed', 'true');
        s.itemLayout = mode;
        layoutPreferences[s.layoutContext] = mode;
        if (s.items) renderListing(s);
      });
      // These controls supply their own pressed states within the segmented switch.
      control.classList.remove('md-button');
      control.setAttribute('aria-pressed', String(mode === s.itemLayout));
      group.append(control);
    }
    return group;
  }

  /** Swap the folder path for an inline search field, as in SOGo Mail. */
  function searchControls(s) {
    const location = el('div', undefined, 'sf-location');
    const bar = el('div', undefined, 'sf-search');
    bar.id = 'sf-file-search';
    bar.setAttribute('role', 'search');
    bar.hidden = true;
    const field = el('input');
    field.type = 'search';
    field.setAttribute('aria-label', 'Search files');
    field.autocomplete = 'off';
    field.maxLength = 255;
    const scope = el('select');
    scope.setAttribute('aria-label', 'Search scope');
    scope.append(new Option('All files', 'all'), new Option('This folder', 'folder'));
    const toggle = iconButton('Search files', 'search', () => {
      closeRowMenu(s);
      setSearchOpen(s, true);
      field.focus();
    });
    toggle.hidden = true;
    toggle.setAttribute('aria-controls', bar.id);
    toggle.setAttribute('aria-expanded', 'false');
    const back = iconButton('Back to browsing', 'arrow_back', () => exitSearch(s));
    field.addEventListener('input', () => loadListing(s, {debounce: true}));
    field.addEventListener('keydown', event => {
      if (event.key !== 'Enter' || event.isComposing) return;
      event.preventDefault();
      event.stopPropagation();
      loadListing(s);
    });
    scope.addEventListener('change', () => {
      field.placeholder = scope.value === 'folder' ? 'Search this folder by name' : 'Search all files by name';
      if (field.value.trim()) loadListing(s);
    });
    bar.append(back, field, scope);
    location.append(toggle, s.crumbs, bar);
    return {location, toggle, bar, field, scope, timer: null, pager: searchPager(s)};
  }

  /** Navigate from the last successful page so a failed request can be retried. */
  function searchPager(s) {
    const nav = el('nav', undefined, 'sf-pages');
    nav.setAttribute('aria-label', 'Search result pages');
    nav.hidden = true;
    const label = el('span');
    label.setAttribute('aria-live', 'polite');
    const previous = iconButton('Previous page', 'chevron_left', () => loadListing(s, {page: pager.page - 1}));
    const next = iconButton('Next page', 'chevron_right', () => loadListing(s, {page: pager.page + 1}));
    const pager = {nav, label, previous, next, page: 1, hasNext: false};
    nav.append(previous, label, next);
    return pager;
  }

  /** Disable both arrows during a request and hide navigation for a single page. */
  function updatePager(pager, loading = false) {
    pager.nav.hidden = pager.page === 1 && !pager.hasNext;
    pager.label.textContent = `Page ${pager.page}`;
    pager.previous.disabled = loading || pager.page === 1;
    pager.next.disabled = loading || !pager.hasNext;
  }

  /** Keep the search controls and folder navigation mutually exclusive. */
  function setSearchOpen(s, open) {
    const {bar, toggle, field} = s.search;
    bar.hidden = !open;
    toggle.hidden = open || !s.connected;
    toggle.setAttribute('aria-expanded', String(open));
    s.crumbs.hidden = open;
    if (!open) {
      field.value = '';
      s.search.pager.nav.hidden = true;
    }
    updateFolderControls(s);
  }

  /** Restore focus and avoid reloading an unchanged listing for an empty search. */
  function exitSearch(s) {
    const hadQuery = Boolean(s.search.field.value.trim());
    setSearchOpen(s, false);
    s.search.toggle.focus();
    if (hadQuery) loadListing(s);
  }

  /** Update the navigation drawer and its disclosure control together. */
  function setSidebarOpen(s, open) {
    s.drawerOpen = open;
    s.sidebar.classList.toggle('sf-sidebar-open', open);
    s.drawer.setAttribute('aria-expanded', String(open));
  }

  /** Select a sidebar destination and return focus from the narrow drawer. */
  function selectView(s, view, path = '/') {
    if (NARROW.matches && s.drawerOpen) {
      setSidebarOpen(s, false);
      s.drawer.focus();
    }
    browse(s, path, view, null);
  }

  /** Create a sidebar row, optionally displaying a section disclosure. */
  function navigationButton(label, fn, icon, disclosure = false) {
    const row = button(label, fn, 'sf-view');
    if (icon) row.prepend(materialIcon(icon));
    if (disclosure) row.append(materialIcon('chevron_right', 'sf-view-chevron'));
    return row;
  }

  /** Toggle a list's visibility and report its state on the trigger. */
  function toggleGroup(toggle, group) {
    toggle.setAttribute('aria-expanded', String(group.hidden));
    group.hidden = !group.hidden;
    return !group.hidden;
  }

  /** Build the Files navigation with separate disclosure controls for folders. */
  function composeSidebar(s) {
    const sidebar = el('aside', undefined, 'sf-sidebar md-whiteframe-z1');
    sidebar.id = 'sf-sidebar';
    const header = el('div', undefined, 'sf-sidebar-account');
    const identity = el('div', undefined, 'sf-sidebar-identity');
    s.identity = el('p', 'Files', 'sg-md-title sf-sidebar-name');
    identity.append(s.identity);
    header.append(identity);
    s.account.classList.add('sf-sidebar-connection');
    s.account.textContent = 'Nextcloud';
    const views = el('nav', undefined, 'sf-views');
    views.setAttribute('aria-label', 'Files views');
    s.sidebar = sidebar;
    s.sidebarHeader = header;
    s.views = views;

    const addView = (view, icon, container = views) => {
      const control = navigationButton(VIEWS[view], () => selectView(s, view), icon);
      control.dataset.view = view;
      control.disabled = true;
      container.append(control);
    };
    addView('all', 'folder');
    addView('personal', 'person');
    addView('recent', 'history');
    addView('favorites', 'star');

    const shareGroup = el('div', undefined, 'sf-view-group');
    shareGroup.hidden = true;
    shareGroup.id = 'sf-share-views';
    const shares = navigationButton('Shares', () => toggleGroup(shares, shareGroup), 'people', true);
    shares.setAttribute('aria-controls', shareGroup.id);
    shares.setAttribute('aria-expanded', 'false');
    shares.disabled = true;
    for (const view of ['shared-with-you', 'shared-by-you', 'shared-by-link']) addView(view, null, shareGroup);
    views.append(shares, shareGroup);

    addView('team-folders', 'folder_shared');
    addView('tags', 'label');
    const tree = el('ul', undefined, 'sf-tree');
    tree.id = 'sf-folder-tree';
    tree.hidden = true;
    const treeToggle = navigationButton('Folder tree', () => {
      if (toggleGroup(treeToggle, tree)) loadTree(s, tree, '/');
    }, 'account_tree', true);
    treeToggle.setAttribute('aria-controls', tree.id);
    treeToggle.setAttribute('aria-expanded', 'false');
    treeToggle.disabled = true;
    s.tree = tree;
    s.treeRequests = new Set();
    views.append(treeToggle, tree);
    sidebar.append(header, s.account, views);
    updateSelection(s);
  }

  /** Apply the current-page marker to the view or folder actually displayed. */
  function updateSelection(s) {
    if (!s.views) return;
    for (const control of s.views.querySelectorAll('[data-view]')) {
      const selected = control.dataset.view === s.view &&
        (s.view !== 'folder-tree' || control.dataset.path === s.path);
      if (selected) control.setAttribute('aria-current', 'page');
      else control.removeAttribute('aria-current');
    }
  }

  /** Add a lazily expanded directory with independent browse and toggle controls. */
  function treeFolder(s, item) {
    const branch = el('li');
    const row = el('div', undefined, 'sf-tree-row');
    const children = el('ul', undefined, 'sf-tree');
    children.dataset.path = item.path;
    children.hidden = true;
    const toggle = iconButton(`Expand ${item.name}`, 'chevron_right', () => {
      const expanded = toggleGroup(toggle, children);
      const label = `${expanded ? 'Collapse' : 'Expand'} ${item.name}`;
      toggle.setAttribute('aria-label', label);
      toggle.title = label;
      if (expanded) loadTree(s, children, item.path);
    }, 'sf-tree-toggle');
    toggle.setAttribute('aria-expanded', 'false');
    const name = navigationButton(item.name, () => selectView(s, 'folder-tree', item.path), 'folder');
    name.dataset.view = 'folder-tree';
    name.dataset.path = item.path;
    row.append(toggle, name);
    branch.append(row, children);
    return branch;
  }

  /** List child folders on demand and ignore superseded branch requests. */
  async function loadTree(s, branch, path) {
    if (!s.connected || branch.dataset.state === 'loading' || branch.dataset.state === 'loaded') return;
    const loading = el('li', 'Loading folders…', 'sf-tree-message');
    const request = new AbortController();
    s.treeRequests.add(request);
    branch.dataset.state = 'loading';
    branch.replaceChildren(loading);
    const current = () => valid(s) && s.connected && branch.isConnected && branch.contains(loading);
    try {
      const data = await list(path, 'all', null, request.signal);
      if (!current()) return;
      const children = data.items.filter(item => item.type === 'directory');
      branch.replaceChildren(...children.map(item => treeFolder(s, item)));
      if (children.length === 0) branch.append(el('li', 'No subfolders.', 'sf-tree-message'));
      branch.dataset.state = 'loaded';
      updateSelection(s);
    } catch (e) {
      if (!current()) return;
      branch.dataset.state = 'error';
      loading.textContent = e.message;
      loading.classList.add('sf-error');
      loading.setAttribute('role', 'status');
    } finally {
      s.treeRequests.delete(request);
    }
  }

  /** Drop cached branches so refresh reflects folders changed in Nextcloud. */
  function resetTree(s) {
    if (!s.tree) return;
    for (const request of s.treeRequests) request.abort();
    s.treeRequests.clear();
    s.tree.replaceChildren();
    delete s.tree.dataset.state;
    if (!s.tree.hidden) loadTree(s, s.tree, '/');
  }

  /** Refresh a cached parent branch after creating one of its child folders. */
  function reloadTreeBranch(s, path) {
    if (!s.tree) return;
    const branch = path === '/' ? s.tree : Array.from(s.tree.querySelectorAll('ul[data-path]'))
      .find(node => node.dataset.path === path);
    if (!branch?.dataset.state) return;
    delete branch.dataset.state;
    branch.replaceChildren();
    if (!branch.hidden) loadTree(s, branch, path);
  }

  /** Link to Nextcloud settings using the Preferences path supplied by SOGo. */
  function connectionSettingsLink(s) {
    const nativeLink = document.querySelector('md-sidenav a.md-icon-button[href*="/Preferences"]');
    for (const candidate of [window.UserPreferencesPath, nativeLink?.href]) {
      if (typeof candidate !== 'string' || !candidate) continue;
      let destination;
      try { destination = new URL(candidate, document.baseURI); } catch (_) { continue; }
      if (destination.origin !== location.origin || !/\/Preferences\/?$/.test(destination.pathname)) continue;
      destination.hash = `!/${PREFERENCES_SECTION}`;
      const link = el('a', 'Nextcloud settings', 'md-button sf-button sf-primary');
      link.href = destination.href;
      if (s.input || s.save) {
        // Keep the picker open while authorization runs in Preferences.
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
      } else {
        link.addEventListener('click', event => {
          if (!event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) close();
        });
      }
      return link;
    }
    return null;
  }

  /** Load the connection and show either file browsing or a link to account settings. */
  async function refresh(s) {
    if (s.saving) return;
    if (s.search) {
      clearTimeout(s.search.timer);
      setSearchOpen(s, false);
      s.search.toggle.hidden = true;
    }
    closeRowMenu(s);
    closeShareForm(s);
    closeFolderForm(s);
    const version = ++s.seq;
    s.listRequest?.abort();
    s.listRequest = null;
    s.body.removeAttribute('aria-busy');
    s.layoutSwitch.hidden = true;
    s.items = null;
    updateFolderControls(s);
    tell(s, 'Checking connection…');
    try {
      const st = await call('/status');
      if (!valid(s) || version !== s.seq) return;
      s.connected = st.connected;
      s.limit = st.attachmentMaxBytes;
      s.uploadLimit = Number.isSafeInteger(st.uploadMaxBytes) && st.uploadMaxBytes > 0 ? st.uploadMaxBytes : 0;
      s.attachmentDebugNotice = st.attachmentDebugNotice === true;
      s.account.textContent = st.connected ? `Connected as ${st.account}` : (s.input ? '' : 'Nextcloud');
      s.controls.replaceChildren();
      s.uploadButton = null;
      s.newFolderButton = null;
      s.items = null;
      s.body.replaceChildren();
      if (s.views) {
        resetTree(s);
        for (const control of s.views.querySelectorAll('button')) control.disabled = !s.connected;
      }
      if (!st.connected) {
        tell(s, s.input || s.save
          ? 'Connect Nextcloud in Preferences, then refresh here.'
          : 'Connect your account in SOGo Preferences under Nextcloud.');
        const settings = connectionSettingsLink(s);
        if (settings) s.controls.append(settings);
        return;
      }
      if (s.save) {
        s.newFolderButton = button('New folder', () => openFolderForm(s), 'sf-folder-action');
        s.controls.append(s.newFolderButton);
        if (!s.uploadLimit) setStatus(s.saveStatus, 'Uploading to Nextcloud is unavailable.', true);
        else setStatus(s.saveStatus, '');
      } else if (!s.input) {
        s.newFolderButton = button('New folder', () => openFolderForm(s), 'sf-folder-action');
        s.controls.append(s.newFolderButton, iconButton('Refresh', 'refresh', () => refresh(s)));
        if (s.uploadLimit) addUploadControl(s, s.uploadLimit);
      } else if (s.attachmentDebugNotice) {
        s.controls.append(el('span', `Attachment limit: ${size(s.limit)} per file`, 'sf-muted'));
      }
      await browse(s);
    } catch (e) {
      if (valid(s) && version === s.seq) tell(s, e.message, true);
    }
  }

  /** Add the workspace's native file chooser and bind it to the loaded folder. */
  function addUploadControl(s, limit) {
    const chooser = el('input');
    chooser.type = 'file';
    chooser.multiple = true;
    chooser.hidden = true;
    let destination;
    s.uploadButton = button('Upload files', () => {
      destination = {path: s.path, version: s.seq};
      chooser.click();
    }, 'sf-folder-action');
    chooser.addEventListener('change', () => {
      const files = Array.from(chooser.files);
      chooser.value = '';
      if (valid(s) && destination?.version === s.seq && !s.uploadButton.disabled && files.length) {
        uploadFiles(s, destination, files, limit);
      }
    });
    s.controls.prepend(s.uploadButton, chooser);
  }

  /** Offer folder actions only while a directory listing is available. */
  function updateFolderControls(s) {
    const directory = FOLDER_VIEWS.includes(s.view) && (!s.search || s.search.bar.hidden);
    if (s.uploadButton) {
      s.uploadButton.hidden = !directory;
      s.uploadButton.disabled = !s.items || Boolean(s.uploading);
    }
    if (s.newFolderButton) {
      s.newFolderButton.hidden = !directory;
      s.newFolderButton.disabled = !s.items || Boolean(s.creatingFolder || s.saving);
    }
    if (s.save) {
      s.refreshButton.disabled = Boolean(s.saving);
      s.saveButton.disabled = !s.items || !s.uploadLimit || Boolean(s.creatingFolder || s.saving);
    }
  }

  /** Close the folder form and optionally return focus to its toolbar button. */
  function closeFolderForm(s, restoreFocus = false) {
    const {folderDialog} = s;
    if (!folderDialog) return;
    folderDialog.close();
    folderDialog.remove();
    s.folderDialog = null;
    if (restoreFocus) s.newFolderButton?.focus({preventScroll: true});
  }

  /** Ask for one directory name and create it inside the current folder. */
  function openFolderForm(s) {
    if (!valid(s) || s.newFolderButton.disabled || s.folderDialog) return;
    const {path: parent, seq: version} = s;
    const dialog = el('dialog', undefined, 'sf-action-dialog');
    const title = el('h2', 'New folder', 'sf-action-dialog-title');
    title.id = 'sf-new-folder-title';
    dialog.setAttribute('aria-labelledby', title.id);
    dialog.setAttribute('aria-modal', 'true');
    const form = el('form');
    const content = el('div', undefined, 'sf-action-dialog-body');
    const actions = el('div', undefined, 'sf-action-dialog-actions');
    const label = el('label', 'Folder name');
    const name = el('input');
    name.type = 'text';
    name.required = true;
    name.maxLength = 255;
    const feedback = el('p');
    feedback.setAttribute('role', 'status');
    label.append(name);
    content.append(label, feedback);
    const cancel = button('Cancel', () => closeFolderForm(s, true));
    const submit = el('button', 'Create folder', 'md-button sf-button sf-primary');
    submit.type = 'submit';
    actions.append(cancel, submit);
    form.append(content, actions);
    dialog.append(title, form);
    dialog.addEventListener('cancel', event => {
      event.preventDefault();
      closeFolderForm(s, true);
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (s.creatingFolder || version !== s.seq) return;
      const value = name.value;
      if (!value.trim() || value === '.' || value === '..' || /[\/\\\x00-\x1f\x7f]/.test(value)) {
        setStatus(feedback, 'Enter a single folder name.', true);
        name.focus();
        return;
      }
      s.creatingFolder = true;
      updateFolderControls(s);
      name.readOnly = true;
      submit.disabled = true;
      setStatus(feedback, 'Creating folder…');
      let restoreFocus = false;
      try {
        await call('/folders', 'POST', {parent, name: value});
        if (!valid(s)) return;
        reloadTreeBranch(s, parent);
        if (version === s.seq) {
          closeFolderForm(s);
          await browse(s);
          restoreFocus = s.seq === version + 1;
        }
      } catch (e) {
        if (!valid(s) || version !== s.seq) return;
        const detail = e instanceof TypeError || e instanceof SyntaxError ? FOLDER_OUTCOME_UNKNOWN : e.message;
        if (dialog.open) {
          setStatus(feedback, detail, true);
          name.focus();
        } else {
          tell(s, detail, true);
          restoreFocus = true;
        }
      } finally {
        s.creatingFolder = false;
        name.readOnly = false;
        submit.disabled = false;
        updateFolderControls(s);
        if (restoreFocus && valid(s)) s.newFolderButton?.focus({preventScroll: true});
      }
    });
    s.folderDialog = dialog;
    s.root.append(dialog);
    dialog.showModal();
    name.focus();
  }

  /** Upload files independently and refresh the original folder if still open. */
  async function uploadFiles(s, {path, version}, files, limit) {
    const failed = [];
    let uploaded = 0;
    s.uploading = true;
    updateFolderControls(s);
    try {
      for (const [index, file] of files.entries()) {
        if (!valid(s)) return;
        setStatus(s.uploadStatus, `Uploading ${index + 1} of ${files.length} to ${path}…`);
        if (file.size > limit) {
          failed.push(`${file.name}: exceeds the ${size(limit)} upload limit.`);
          continue;
        }
        try {
          await uploadToFolder(path, file.name, file);
          uploaded++;
        } catch (e) {
          failed.push(`${file.name}: ${e instanceof TypeError ? UPLOAD_OUTCOME_UNKNOWN : e.message}`);
        }
      }
      if (!valid(s)) return;
      if (uploaded && s.seq === version) await browse(s);
      if (valid(s)) {
        setStatus(s.uploadStatus, [
          `Uploaded ${uploaded} of ${files.length} to ${path}.`,
          ...failed
        ].join('\n'), failed.length > 0);
      }
    } finally {
      s.uploading = false;
      updateFolderControls(s);
    }
  }

  /** Send a single file through the create-only Nextcloud upload endpoint. */
  function uploadToFolder(folder, name, file, signal) {
    const params = new URLSearchParams({path: folder.replace(/\/$/, '') + '/' + name});
    return call('/upload?' + params, 'PUT', file, signal);
  }
  /** Load the current account and show the available action in Preferences. */
  async function refreshConnection(s, notice = '', error = false) {
    if (s.signal.aborted) return;
    s.controls.replaceChildren();
    setStatus(s.status, 'Checking connection…');
    try {
      const result = await call('/status', 'GET', undefined, s.signal);
      if (s.signal.aborted) return;
      setStatus(s.status, result.connected ? `Connected as ${result.account}` : 'No Nextcloud account connected.');
      setStatus(s.notice, notice, error);
      s.controls.append(result.connected
        ? button('Disconnect', event => disconnect(s, event.currentTarget))
        : button('Connect Nextcloud', event => connect(s, event.currentTarget), 'md-raised md-primary'));
    } catch (e) {
      if (s.signal.aborted) return;
      setStatus(s.status, e.message, true);
      setStatus(s.notice, notice, error);
      s.controls.append(button('Retry', () => refreshConnection(s, notice, error)));
    }
  }

  /** Remove the mailbox's Nextcloud connection after confirmation. */
  async function disconnect(s, trigger) {
    if (!confirm('Disconnect this Nextcloud account?')) return;
    trigger.disabled = true;
    setStatus(s.notice, '');
    try {
      const result = await call('/disconnect', 'POST', undefined, s.signal);
      const warning = result.revokedInNextcloud === false;
      await refreshConnection(s, warning ? 'Disconnected. Revoke the app password in Nextcloud security settings.' : '', warning);
    } catch (e) {
      if (s.signal.aborted) return;
      trigger.disabled = false;
      setStatus(s.notice, e.message, true);
    }
  }

  /** Cancel a pending grant and read the connection state again. */
  async function cancelConnection(s) {
    ++s.flow;
    s.controls.replaceChildren();
    try {
      await call('/connect/cancel', 'POST', undefined, s.signal);
      await refreshConnection(s);
    } catch (e) { await refreshConnection(s, e.message, true); }
  }

  /** Start Nextcloud authorization and poll while its Preferences view is open. */
  async function connect(s, trigger) {
    trigger.disabled = true;
    setStatus(s.notice, '');
    const flow = ++s.flow;
    const current = () => !s.signal.aborted && flow === s.flow;
    try {
      const info = await call('/connect', 'POST', undefined, s.signal);
      if (!current()) return;
      const a = el('a', 'Open Nextcloud authorization', 'md-button md-raised md-primary');
      a.href = info.loginUrl; a.target = '_blank'; a.rel = 'noopener noreferrer';
      s.controls.replaceChildren(a, button('Cancel', () => cancelConnection(s)));
      setStatus(s.notice, 'Open the authorization page, grant access, then return here.');
      const deadline = Date.now() + info.expiresIn * 1000;
      while (current() && Date.now() < deadline) {
        await new Promise(resolve => setTimeout(resolve, Math.min(2500, Math.max(0, deadline - Date.now()))));
        if (!current()) return;
        const response = await call('/connect/poll', 'POST', undefined, s.signal);
        if (!current()) return;
        if (response.connected) { await refreshConnection(s); return; }
      }
      if (current()) await refreshConnection(s, 'Authorization timed out. Connect again.', true);
    } catch (e) {
      if (current()) await refreshConnection(s, e.message, true);
    }
  }

  /** Register the Nextcloud route and use SOGo's native Preferences sidebar navigation. */
  function registerPreferences() {
    const source = document.querySelector('script#preferences\\.html[type="text/ng-template"]');
    if (!source || !window.angular?.module) return;
    const template = document.createElement('template');
    template.innerHTML = source.textContent;
    const list = template.content.querySelector('#left-sidenav > md-content > md-list');
    if (!list?.querySelector('[ui-sref="preferences.general"]')) return;

    let app;
    try { app = window.angular.module('SOGo.PreferencesUI'); } catch (_) { return; }
    app.config(['$stateProvider', provider => {
      provider.state(`preferences.${PREFERENCES_SECTION}`, {
        url: `/${PREFERENCES_SECTION}`,
        views: {module: {template: '<md-content class="md-padding sf-account-settings" sf-nextcloud-preferences></md-content>'}}
      });
    }]);
    app.directive('sfNextcloudPreferences', () => ({restrict: 'A', link: mountConnectionSettings}));

    const entry = el('md-list-item');
    entry.setAttribute('ng-click', "app.go('nextcloud', preferencesForm)");
    entry.setAttribute('ng-disabled', 'preferencesForm.$invalid');
    entry.setAttribute('ui-sref', `preferences.${PREFERENCES_SECTION}`);
    entry.setAttribute('ui-sref-active', 'md-default-theme md-background md-bg md-hue-1');
    const icon = el('md-icon', undefined, 'sf-preferences-icon');
    icon.append(svgIcon(NEXTCLOUD_MARK, '0 0 256 128', 'sf-nextcloud-icon'));
    entry.append(icon, el('p', 'Nextcloud', 'sg-item-name'));
    list.append(entry);
    // The additional script runs before Angular compiles this native template.
    source.textContent = template.innerHTML;
  }

  /** Mount account actions in the routed view and release requests when it closes. */
  function mountConnectionSettings(scope, element) {
    const root = element[0];
    const title = el('h2', 'Nextcloud', 'md-title');
    title.id = 'sf-nextcloud-heading';
    root.setAttribute('role', 'region');
    root.setAttribute('aria-labelledby', title.id);
    const status = el('p');
    status.setAttribute('role', 'status');
    const controls = el('div', undefined, 'sf-account-actions');
    const notice = el('div');
    notice.setAttribute('role', 'status');
    root.append(title, status, controls, notice);
    const requests = new AbortController();
    scope.$on('$destroy', () => requests.abort());
    refreshConnection({status, controls, notice, signal: requests.signal, flow: 0});
  }

  /** Render the current view and ancestry with only usable ancestors as links. */
  function breadcrumbs(s) {
    const rootLabel = VIEWS[s.view];
    const goTo = path => browse(s, path, s.view, null);
    const root = s.input || s.save || s.path !== '/' || s.tag
      ? button(rootLabel, () => goTo('/'))
      : el('span', rootLabel, 'sf-current-crumb');
    s.crumbs.replaceChildren(root);
    const append = (name, path) => {
      s.crumbs.append(materialIcon('chevron_right', 'sf-crumb-chevron'));
      const current = path === s.path;
      const crumb = current ? el('span', name, 'sf-current-crumb') : button(name, () => goTo(path));
      if (current) crumb.setAttribute('aria-current', 'location');
      s.crumbs.append(crumb);
    };
    if (s.tag) append(s.tag.name, s.path);
    let path = '';
    for (const part of s.path.split('/').filter(Boolean)) {
      path += '/' + part;
      append(part, path);
    }
  }

  /** Explicit navigation exits search and establishes the new search scope. */
  function browse(s, path = s.path, view = s.view, tag = s.tag) {
    if (!valid(s) || !s.connected || s.saving) return;
    s.view = view;
    s.path = path;
    s.tag = tag;
    if (s.search) {
      setSearchOpen(s, false);
      s.search.scope.hidden = path === '/';
      s.search.scope.value = 'all';
      s.search.field.placeholder = 'Search all files by name';
    }
    breadcrumbs(s);
    updateSelection(s);
    return loadListing(s);
  }

  /** Invalidate old results immediately, even while waiting for typing to stop. */
  function loadListing(s, {debounce = false, page = null} = {}) {
    if (!valid(s) || !s.connected || s.saving) return;
    clearTimeout(s.search?.timer);
    closeRowMenu(s);
    const version = ++s.seq;
    s.listRequest?.abort();
    // Keep the previous page readable until its replacement arrives.
    s.body.inert = page !== null;
    if (page === null) {
      s.items = null;
      s.body.replaceChildren();
      if (s.search) s.search.pager.nav.hidden = true;
    } else {
      updatePager(s.search.pager, true);
    }
    updateFolderControls(s);
    const q = s.search?.field.value.trim() || '';
    s.layoutSwitch.hidden = !q && s.view === 'tags' && !s.tag;
    closeShareForm(s);
    closeFolderForm(s);
    s.body.setAttribute('aria-busy', 'true');
    tell(s, q ? 'Searching…' : 'Loading files…');
    if (q && debounce) {
      s.search.timer = setTimeout(() => fetchListing(s, q, version), 300);
      return;
    }
    return fetchListing(s, q, version, page);
  }

  /** Fetch results without replacing the location that Back should restore. */
  async function fetchListing(s, q, version, page = null) {
    if (!valid(s) || version !== s.seq) return;
    const request = new AbortController();
    s.listRequest = request;
    const path = s.search?.scope.value === 'folder' ? s.path : '/';
    try {
      const params = new URLSearchParams({q, path});
      if (page > 1) params.set('page', String(page));
      const data = q
        ? await call('/search?' + params, 'GET', undefined, request.signal)
        : await list(s.path, s.view, s.tag, request.signal);
      if (!valid(s) || s.seq !== version) return;
      if (q) {
        const pager = s.search.pager;
        pager.page = data.page;
        pager.hasNext = data.hasNext;
        s.items = data.items;
        renderListing(s);
        const count = s.items.length;
        const suffix = data.page > 1 || data.hasNext ? ' on this page' : '';
        tell(s, count ? `${count} matching file${count === 1 ? '' : 's'}${suffix}` : 'No matching files.');
        return;
      }
      s.path = data.path;
      breadcrumbs(s);
      updateSelection(s);
      const isTagIndex = s.view === 'tags' && !s.tag;
      if (isTagIndex) renderTags(s, data.tags);
      else {
        s.items = s.save ? data.items.filter(item => item.type === 'directory') : data.items;
        renderListing(s);
      }
      const count = isTagIndex ? data.tags.length : s.items.length;
      const unit = s.save ? 'folder' : isTagIndex ? 'tag' : 'item';
      tell(s, `${count} ${unit}${count === 1 ? '' : 's'}`);
    } catch (e) {
      if (valid(s) && s.seq === version) tell(s, e.message, true);
    } finally {
      if (valid(s) && s.seq === version) {
        if (q && s.items) updatePager(s.search.pager);
        s.body.inert = false;
        s.body.removeAttribute('aria-busy');
        s.listRequest = null;
        updateFolderControls(s);
      }
    }
  }

  /** Display system tags as choices for the tagged-files listing. */
  function renderTags(s, tags) {
    if (!tags.length) {
      s.body.append(el('p', 'No tags available.', 'sf-muted'));
      return;
    }
    const rows = el('ul', undefined, 'sf-tag-list');
    for (const tag of tags) {
      const row = el('li');
      const choice = navigationButton(tag.name, () => browse(s, '/', 'tags', tag), 'label');
      row.append(choice);
      rows.append(row);
    }
    s.body.append(rows);
  }

  function downloadLink(item) {
    const a = el('a', 'Download', 'md-button sf-button');
    a.href = url('/download', item.path);
    a.download = item.name; a.rel = 'noreferrer';
    return a;
  }
  /** Render the loaded listing in the selected layout without fetching it again. */
  function renderListing(s) {
    closeRowMenu(s);
    const items = s.items;
    s.body.replaceChildren();
    s.body.scrollTop = 0;
    if (s.save && items.length) {
      const folders = el('ul', undefined, 'sf-tag-list');
      folders.setAttribute('aria-label', 'Destination folders');
      for (const folder of items) {
        const row = el('li');
        row.append(navigationButton(folder.name, () => openFolder(s, folder), 'folder'));
        folders.append(row);
      }
      s.body.append(folders);
    } else if (!items.length) {
      if (s.search?.field.value.trim()) return;
      const folder = FOLDER_VIEWS.includes(s.view);
      s.body.append(el('p', s.save ? 'No subfolders.' : folder ? 'This folder is empty.' : 'No files to show.', 'sf-muted'));
    } else {
      s.body.append(s.itemLayout === 'gallery' ? renderGallery(s, items) : renderTable(s, items));
    }
  }

  /** Open a listed folder, retaining navigation scoped to a file hierarchy. */
  function openFolder(s, item) {
    const view = ['personal', 'folder-tree'].includes(s.view) ? s.view : 'all';
    browse(s, item.path, view, null);
  }

  /** Check the known file size against the bridge's per-attachment limit. */
  function exceedsAttachmentLimit(s, item) {
    return item.size != null && item.size > s.limit;
  }

  /**
   * Bind a double-click shortcut while preserving the entry's buttons and links.
   *
   * @param {HTMLElement} entry Row or card that receives the gesture.
   * @param {Function} action Action to run for a double-click on the entry.
   */
  function bindEntryDoubleClick(entry, action) {
    entry.addEventListener('dblclick', event => {
      if (!(event.target instanceof Element) || event.target.closest('button, a')) return;
      event.preventDefault();
      event.stopPropagation();
      action();
    });
  }

  /**
   * Create the attachment action for a file in the composer.
   *
   * @param {Object} s Active picker state.
   * @param {Object} item File to attach to the draft.
   * @param {boolean} inMenu Whether this action belongs to a List row menu.
   */
  function attachmentButton(s, item, inMenu = false) {
    const exceedsLimit = exceedsAttachmentLimit(s, item);
    const attach = button('Attach', () => {
      if (exceedsLimit || s.busy) return;
      if (inMenu) closeRowMenu(s, true);
      attachFile(s, item, attach);
    }, inMenu ? '' : 'sf-primary');
    if (exceedsLimit) {
      // Menu items remain reachable with arrow keys so their disabled state can be announced.
      if (inMenu) attach.setAttribute('aria-disabled', 'true');
      else attach.disabled = true;
      attach.title = 'File exceeds attachment limit';
    }
    return attach;
  }

  /** Resolve the internal Nextcloud link on demand, leaving the draft or listing in place. */
  function nextcloudLink(item) {
    const link = el('a', 'Open in Nextcloud', 'md-button sf-button');
    link.href = url('/open', item.path);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  }

  /** Keep action order and icons consistent between List menus and Gallery cards. */
  function secondaryActions(s, item, canShare) {
    const actions = [];
    if (item.type !== 'directory') actions.push({control: downloadLink(item), icon: 'file_download'});
    actions.push({control: nextcloudLink(item), icon: 'open_in_new'});
    const dialogAction = (label, icon, email) => {
      const control = button(label, event => {
        const returnFocus = s.rowMenu?.trigger ?? event.currentTarget;
        closeRowMenu(s);
        shareForm(s, item, returnFocus, {email});
      });
      actions.push({control, icon});
    };
    if (canShare) dialogAction('Share link', 'link', false);
    if (!s.input && item.type === 'file') dialogAction('Send by email', 'email', true);
    return actions;
  }

  /** Dismiss the current List actions menu and optionally return focus to its row. */
  function closeRowMenu(s, restoreFocus = false) {
    if (!s.rowMenu) return;
    const {menu, trigger} = s.rowMenu;
    s.rowMenu = null;
    trigger.setAttribute('aria-expanded', 'false');
    trigger.removeAttribute('aria-controls');
    menu.remove();
    if (restoreFocus && trigger.isConnected) trigger.focus({preventScroll: true});
  }

  /** Position the root-level menu inside Files, clear of the scrolling table. */
  function positionRowMenu(root, trigger, menu) {
    const bounds = root.getBoundingClientRect();
    const anchor = trigger.getBoundingClientRect();
    const gap = 4;
    const inset = 8;
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    const below = anchor.bottom - bounds.top + gap;
    const above = anchor.top - bounds.top - height - gap;
    const left = Math.min(anchor.right - bounds.left - width, bounds.width - width - inset);
    const top = below + height <= bounds.height - inset ? below : above;
    menu.style.left = `${Math.max(inset, left)}px`;
    menu.style.top = `${Math.max(inset, top)}px`;
  }

  /**
   * Present the actions outside the scrolling List and move focus into the menu.
   *
   * @param {Object} s Active Files workspace or picker state.
   * @param {Object} item Entry owning the actions.
   * @param {HTMLButtonElement} trigger Button anchoring the menu.
   * @param {boolean} startAtEnd Whether to focus the last item when opened via Up.
   */
  function openRowMenu(s, item, trigger, startAtEnd = false) {
    closeRowMenu(s);
    const menu = el('div', undefined, 'sf-row-menu');
    menu.id = 'sf-row-menu';
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', `Actions for ${item.name}`);
    const entries = secondaryActions(s, item, true);
    if (s.input && item.type !== 'directory') {
      entries.push({control: attachmentButton(s, item, true), icon: 'attach_file'});
    }
    const actions = entries.map(entry => entry.control);
    for (const {control, icon} of entries) {
      control.prepend(materialIcon(icon));
      control.setAttribute('role', 'menuitem');
      control.tabIndex = -1;
      if (control instanceof HTMLAnchorElement) {
        control.addEventListener('click', () => {
          // Let the browser activate the link before removing it from the document.
          setTimeout(() => {
            if (s.rowMenu?.menu === menu) closeRowMenu(s, true);
          }, 0);
        });
      }
      menu.append(control);
    }
    menu.addEventListener('keydown', event => {
      const current = actions.indexOf(document.activeElement);
      if (event.key === 'Tab') {
        closeRowMenu(s, true);
        return;
      }
      let next;
      switch (event.key) {
        case 'ArrowDown': next = (current + 1) % actions.length; break;
        case 'ArrowUp': next = (current + actions.length - 1) % actions.length; break;
        case 'Home': next = 0; break;
        case 'End': next = actions.length - 1; break;
        case ' ':
          event.preventDefault();
          event.stopPropagation();
          actions[current]?.click();
          return;
        default: return;
      }
      event.preventDefault();
      event.stopPropagation();
      actions[next].focus({preventScroll: true});
    });
    menu.addEventListener('focusout', event => {
      const next = event.relatedTarget;
      if (next && next !== trigger && !menu.contains(next) && s.rowMenu?.menu === menu) closeRowMenu(s);
    });
    s.rowMenu = {menu, trigger};
    s.root.append(menu);
    trigger.setAttribute('aria-expanded', 'true');
    trigger.setAttribute('aria-controls', menu.id);
    positionRowMenu(s.root, trigger, menu);
    actions[startAtEnd ? actions.length - 1 : 0].focus({preventScroll: true});
  }

  /** Create the keyboard-accessible three-dot menu button for a List entry. */
  function rowMenuButton(s, item) {
    const trigger = iconButton(`More actions for ${item.name}`, 'more_vert', () => {
      if (s.rowMenu?.trigger === trigger) closeRowMenu(s, true);
      else openRowMenu(s, item, trigger);
    });
    trigger.setAttribute('aria-haspopup', 'menu');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.addEventListener('keydown', event => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      event.stopPropagation();
      openRowMenu(s, item, trigger, event.key === 'ArrowUp');
    });
    return trigger;
  }

  /** Order folders and files separately, with unknown sizes and dates last in each group. */
  function sortListRows(entries, {column, direction}) {
    const multiplier = direction === 'ascending' ? 1 : -1;
    const ranked = entries.map(({item, row}) => ({item, row, value: column.value?.(item)}));
    ranked.sort((left, right) => {
      const byType = Number(left.item.type !== 'directory') - Number(right.item.type !== 'directory');
      if (byType) return byType;

      if (column.value) {
        const leftKnown = Number.isFinite(left.value);
        const rightKnown = Number.isFinite(right.value);
        if (leftKnown !== rightKnown) return leftKnown ? -1 : 1;
        if (leftKnown && left.value !== right.value) return multiplier * (left.value - right.value);
      }

      const byName = fileNames.compare(left.item.name, right.item.name);
      return column === listColumns.name ? multiplier * byName : byName;
    });
    return ranked.map(({row}) => row);
  }

  /** Disambiguate recursive matches with the parent path in either layout. */
  function appendResultPath(s, container, item) {
    if (!s.search?.field.value.trim()) return;
    const parent = item.path.slice(0, item.path.lastIndexOf('/')) || '/';
    container.append(el('div', parent, 'sf-result-path'));
  }

  /** Build a Files table with keyboard accessible sorting in the column headings. */
  function renderTable(s, items) {
    const table = el('table', undefined, 'sf-table');
    const head = el('thead');
    const tr = el('tr');
    const rows = el('tbody');
    const entries = items.map(item => {
      const row = el('tr'); const name = el('td');
      const dir = item.type === 'directory';
      const icon = el('span', dir ? 'folder' : 'insert_drive_file', 'material-icons sf-icon');
      icon.setAttribute('aria-hidden', 'true');
      name.append(icon);
      if (dir) {
        const open = () => openFolder(s, item);
        name.append(button(item.name, open, 'sf-name'));
        bindEntryDoubleClick(row, open);
      } else {
        name.append(el('span', item.name, 'sf-filename'));
        appendResultPath(s, name, item);
        if (s.input) bindEntryDoubleClick(row, () => attachFile(s, item));
      }
      const actions = el('td', undefined, 'sf-actions');
      actions.append(rowMenuButton(s, item));
      row.append(name, el('td', size(item.size)), el('td', humanDate(item.modified)), actions);
      return {item, row};
    });

    let sort = s.listSort ?? (s.view === 'recent'
      ? {column: listColumns.modified, direction: 'descending'}
      : {column: listColumns.name, direction: 'ascending'});
    const headings = Object.values(listColumns).map(column => {
      const cell = el('th');
      cell.scope = 'col';
      const marker = el('span', '', 'sf-sort-marker');
      marker.setAttribute('aria-hidden', 'true');
      const control = button(column.label, () => {
        closeRowMenu(s);
        const direction = sort.column === column && sort.direction === 'ascending' ? 'descending' : 'ascending';
        sort = {column, direction};
        s.listSort = sort;
        applySort();
      }, 'sf-sort-heading');
      control.append(marker);
      cell.append(control);
      tr.append(cell);
      return {column, cell, marker};
    });

    /** Reorder the existing rows so focus stays on the heading used to sort. */
    function applySort() {
      for (const {column, cell, marker} of headings) {
        const selected = sort.column === column;
        if (selected) cell.setAttribute('aria-sort', sort.direction);
        else cell.removeAttribute('aria-sort');
        marker.textContent = selected ? (sort.direction === 'ascending' ? '↑' : '↓') : '';
      }
      const fragment = document.createDocumentFragment();
      for (const row of sortListRows(entries, sort)) fragment.append(row);
      rows.append(fragment);
    }

    const actions = el('th', 'Actions');
    actions.scope = 'col';
    tr.append(actions);
    head.append(tr);
    table.append(head, rows);
    applySort();
    return table;
  }

  /**
   * Create a decorative thumbnail with an icon visible until an image loads.
   *
   * @param {Object} item File listing entry.
   * @returns {HTMLSpanElement} Gallery thumbnail or folder artwork.
   */
  function galleryArt(item) {
    const folder = item.type === 'directory';
    const art = el('span', undefined, 'sf-gallery-art');
    const icon = materialIcon(folder ? 'folder' : 'insert_drive_file');
    art.setAttribute('aria-hidden', 'true');
    art.append(icon);
    if (!folder && THUMBNAIL_EXTENSIONS.test(item.name)) {
      const thumbnail = el('img', undefined, 'sf-gallery-image');
      thumbnail.alt = '';
      thumbnail.loading = 'lazy';
      thumbnail.decoding = 'async';
      thumbnail.addEventListener('load', () => {
        icon.setAttribute('hidden', '');
        thumbnail.classList.add('sf-thumbnail-loaded');
      }, {once: true});
      thumbnail.addEventListener('error', () => thumbnail.remove(), {once: true});
      thumbnail.src = url('/thumbnail', item.path);
      art.append(thumbnail);
    }
    return art;
  }

  /**
   * Build a gallery of the same entries and actions offered in the table.
   *
   * @param {Object} s Active Files workspace or picker state.
   * @param {Array<Object>} items Current file listing.
   * @returns {HTMLUListElement} Grid of gallery cards in listing order.
   */
  function renderGallery(s, items) {
    const gallery = el('ul', undefined, 'sf-gallery');
    gallery.setAttribute('role', 'list');
    gallery.setAttribute('aria-label', 'Files gallery');
    for (const item of items) {
      const card = el('li', undefined, 'sf-gallery-card');
      const art = galleryArt(item);
      const name = el('span', item.name, 'sf-gallery-name');
      if (item.type === 'directory') {
        const folder = button(undefined, () => openFolder(s, item), 'sf-gallery-folder');
        folder.append(art, name);
        card.append(folder);
      } else {
        card.append(art, name);
        appendResultPath(s, card, item);
      }
      const details = [size(item.size), humanDate(item.modified)].filter(Boolean);
      if (details.length) card.append(el('p', details.join(' · '), 'sf-gallery-details'));
      const actions = el('div', undefined, 'sf-gallery-actions');
      for (const {control, icon} of secondaryActions(s, item, !s.input)) {
        const label = control.textContent;
        control.setAttribute('aria-label', label);
        control.title = label;
        control.classList.add('sf-icon-button');
        control.replaceChildren(materialIcon(icon));
        actions.append(control);
      }
      if (actions.hasChildNodes()) card.append(actions);
      if (s.input && item.type !== 'directory') {
        const footer = el('div', undefined, 'sf-gallery-attachment');
        footer.append(attachmentButton(s, item));
        card.append(footer);
        bindEntryDoubleClick(card, () => attachFile(s, item));
      }
      gallery.append(card);
    }
    return gallery;
  }

  /** Find the editable body of the specified native composer. */
  function draftLinkTarget(draft) {
    const plain = draft?.querySelector('textarea.plain-text[name="content"]');
    if (plain && !plain.readOnly && !plain.disabled) return {node: plain};

    const editable = draft?.querySelector('sg-ckeditor .ck-editor__editable');
    const editor = editable?.ckeditorInstance;
    if (editor?.state === 'ready' && !editor.isReadOnly && editable.getClientRects().length) {
      return {node: editable, editor};
    }
    return null;
  }

  /** Insert a link at the draft caret without replacing selected text. */
  function insertDraftLink(draft, target, name, url) {
    const current = draftLinkTarget(draft);
    if (current?.node !== target.node || current.editor !== target.editor) return false;
    const {node, editor} = target;
    if (editor) {
      // Build the link as a DOM node so filenames stay text, including HTML metacharacters.
      const link = el('a', name);
      link.href = url;
      link.title = name;
      const view = editor.data.processor.toView(link.outerHTML);
      const fragment = editor.data.toModel(view);
      editor.model.change(writer => {
        writer.setSelection(editor.model.document.selection.getLastPosition());
        editor.model.insertContent(fragment);
      });
    } else {
      const offset = node.selectionEnd;
      const before = offset > 0 && node.value[offset - 1] !== '\n' ? '\n' : '';
      const after = offset < node.value.length && node.value[offset] !== '\n' ? '\n' : '';
      node.setRangeText(`${before}${name}: ${url}${after}`, offset, offset, 'end');
      node.dispatchEvent(new Event('input', {bubbles: true}));
    }
    return true;
  }

  /** Resolve SOGo's native new-message route without putting file data in the URL. */
  function newMessageURL() {
    const mail = document.querySelector(NAV + ' a[href$="/Mail"]');
    for (const path of [window.UserMailPath, mail?.href]) {
      if (typeof path !== 'string' || !path) continue;
      let base;
      try { base = new URL(path, document.baseURI); } catch (_) { continue; }
      if (base.origin !== location.origin || base.username || base.password || !/\/Mail\/?$/.test(base.pathname)) continue;
      base.pathname = base.pathname.replace(/\/?$/, '/UIxMailPopupView');
      base.search = '';
      base.hash = '!/Mail/0/new';
      return base;
    }
    throw new Error('Open the Mail module and try again.');
  }

  /** Open a fresh composer during the click and wait for its asynchronous editor setup. */
  async function newDraft(asLink, signal) {
    const destination = newMessageURL();
    const popup = window.open(destination.href, '_blank', 'popup,width=960,height=760,resizable=yes,scrollbars=yes');
    if (!popup) throw new Error('Allow pop-ups for SOGo and try again.');
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      signal.throwIfAborted();
      if (popup.closed) throw new Error('The new draft was closed.');
      let doc;
      try { doc = popup.document; }
      catch (_) { throw new Error('SOGo left the new draft. Check your sign-in and try again.'); }
      if (doc.URL !== 'about:blank' && doc.URL !== destination.href) {
        throw new Error('SOGo left the new draft. Check your sign-in and try again.');
      }
      const editor = doc.querySelector('#mailEditor');
      const target = asLink ? draftLinkTarget(editor) : editor?.querySelector(INPUT);
      if (target && editor.getClientRects().length) return {popup, editor, target, destination};
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new Error('The new draft did not finish loading. Check the SOGo window.');
  }

  /** Do not deliver a file to a closed, replaced or navigated composer. */
  function currentDraft(draft) {
    try {
      return !draft.popup.closed && draft.popup.location.href === draft.destination.href &&
        draft.popup.document.querySelector('#mailEditor') === draft.editor;
    } catch (_) {
      return false;
    }
  }

  /** Dismiss sharing or email settings and return focus to the entry when requested. */
  function closeShareForm(s, restoreFocus = false) {
    const {shareDialog, shareTrigger} = s;
    s.composeRequest?.abort();
    s.composeRequest = null;
    if (shareDialog.open) shareDialog.close();
    shareDialog.replaceChildren();
    s.shareTrigger = null;
    if (restoreFocus && shareTrigger?.isConnected) shareTrigger.focus({preventScroll: true});
  }

  /** Present a choice of delivery methods before creating a draft or public link. */
  function deliveryChoices(s, item, settings) {
    const group = el('fieldset', undefined, 'sf-delivery');
    group.append(el('legend', 'Include as'));
    const radio = text => {
      const label = el('label');
      const input = el('input');
      input.type = 'radio';
      input.name = 'sf-delivery';
      label.append(input, text);
      group.append(label);
      return input;
    };
    const attachment = radio('Attachment');
    const link = radio('Share link');
    attachment.disabled = exceedsAttachmentLimit(s, item);
    attachment.checked = !attachment.disabled;
    link.checked = attachment.disabled;
    if (attachment.disabled) group.append(el('p', `File exceeds the ${size(s.limit)} attachment limit.`));
    settings.hidden = !link.checked;
    group.addEventListener('change', () => { settings.hidden = !link.checked; });
    return {group, link};
  }

  /** Create one public link, preserving uncertain outcomes instead of silently retrying. */
  async function createShareLink(options) {
    try {
      const result = await call('/share', 'POST', options);
      if (typeof result?.url !== 'string') throw new Error(SHARE_OUTCOME_UNKNOWN);
      const url = new URL(result.url);
      if (url.protocol !== 'https:' || url.username || url.password) throw new Error(SHARE_OUTCOME_UNKNOWN);
      return url.href;
    } catch (error) {
      if (error instanceof TypeError || error instanceof SyntaxError) throw new Error(SHARE_OUTCOME_UNKNOWN);
      throw error;
    }
  }

  /** Offer the existing link for copying if a draft disappears or rejects insertion. */
  function showCreatedLink(s, url, {content, actions, feedback, report}, missedDraft) {
    const input = el('input');
    input.type = 'text';
    input.readOnly = true;
    input.value = url;
    input.setAttribute('aria-label', 'Share URL');
    const copy = button('Copy link', async () => {
      try { await navigator.clipboard.writeText(input.value); report('Link copied.'); }
      catch (_) { input.focus(); input.select(); report('Select and copy the link manually.'); }
    });
    const done = button('Done', () => closeShareForm(s, true));
    content.replaceChildren(el('strong', 'Share link created'), input, feedback);
    actions.replaceChildren(copy, done);
    input.focus();
    report(missedDraft ? 'Link created. Copy it to add it to your draft.' : 'Manage or revoke this link in Nextcloud.', missedDraft);
  }

  /** Present the standalone share or email dialog with the same link policy controls. */
  function shareForm(s, item, trigger, {email = false} = {}) {
    if (s.input && s.busy) return;
    closeShareForm(s);
    s.shareTrigger = trigger;
    const version = s.seq;
    const {shareDialog} = s;
    const content = el('div', undefined, 'sf-action-dialog-body');
    const actions = el('div', undefined, 'sf-action-dialog-actions');
    const feedback = el('p');
    feedback.setAttribute('role', 'status');
    const report = (message, error = false) => {
      if (feedback.isConnected) setStatus(feedback, message, error);
      else tell(s, message, error);
    };
    const daysLabel = el('label', 'Expires in days ');
    const days = el('input'); days.type = 'number'; days.min = '1'; days.max = '30'; days.required = true; days.value = '7';
    daysLabel.append(days);
    const pwLabel = el('label', 'Password (optional) ');
    const pw = el('input'); pw.type = 'password'; pw.maxLength = 256; pw.autocomplete = 'new-password';
    pwLabel.append(pw);
    const settings = el('div', undefined, 'sf-link-settings');
    settings.append(el('p', 'Anyone with the link can access this item until the link expires, subject to Nextcloud policy. Use a password for sensitive files.'), daysLabel, pwLabel);
    const delivery = email ? deliveryChoices(s, item, settings) : null;
    const submit = button(email ? 'Open draft' : s.input ? 'Create and insert link' : 'Create link', async () => {
      const asLink = !email || delivery.link.checked;
      if (submit.disabled || (s.input && s.busy) || (asLink && !days.reportValidity())) return;
      const target = s.input ? draftLinkTarget(s.root.parentElement) : null;
      if (s.input && !target) {
        report('The draft editor is unavailable. Return to the message body and reopen the picker.', true);
        return;
      }
      submit.disabled = true;
      if (s.input) s.busy = true;
      const request = email ? new AbortController() : null;
      s.composeRequest = request;
      if (delivery) delivery.group.disabled = true;
      const options = {path:item.path, days:Number(days.value), password:pw.value || null};
      days.disabled = pw.disabled = true;
      report(email ? 'Opening a new draft…' : 'Creating link…');
      try {
        const draft = email ? await newDraft(asLink, request.signal) : null;
        if (draft && !asLink) {
          report('Preparing attachment…');
          const file = await attachmentFile(s, item, request.signal);
          if (request.signal.aborted) return;
          if (!currentDraft(draft) || !draft.target.isConnected) throw new Error('The new draft is no longer available.');
          handOffAttachment(draft.editor, draft.target, file);
          closeShareForm(s, true);
          tell(s, 'Check that the attachment finishes uploading in the new draft before sending.');
          draft.popup.focus();
          return;
        }
        if (draft) report('Creating link…');
        const url = await createShareLink(options);
        if (!valid(s) || version !== s.seq) return;
        if (!shareDialog.contains(submit)) { tell(s, 'Link created. Manage it in Nextcloud if needed.'); return; }
        let inserted = false;
        if (target || (draft && currentDraft(draft))) {
          try { inserted = insertDraftLink(draft?.editor ?? s.root.parentElement, draft?.target ?? target, item.name, url); }
          catch (_) { /* A successful share is still available to copy if the editor rejects it. */ }
        }
        if (inserted) {
          if (draft) {
            closeShareForm(s, true);
            tell(s, 'Link added to the new draft. Manage or revoke it in Nextcloud.');
            draft.popup.focus();
            return;
          }
          close();
          if (target.editor) target.editor.editing.view.focus();
          else target.node.focus();
          return;
        }
        showCreatedLink(s, url, {content, actions, feedback, report}, Boolean(target || draft));
      } catch (e) {
        if (request?.signal.aborted && e.name === 'AbortError') return;
        if (version === s.seq) report(e.message, true);
      }
      finally {
        pw.value = '';
        days.disabled = pw.disabled = false;
        if (delivery) delivery.group.disabled = false;
        if (s.composeRequest === request) s.composeRequest = null;
        submit.disabled = false;
        if (s.input) s.busy = false;
      }
    }, 'sf-primary');
    content.append(el('strong', email ? item.name : `Create public read-only link for ${item.name}`));
    if (delivery) content.append(delivery.group);
    content.append(settings);
    const cancel = button('Cancel', () => closeShareForm(s, true));
    const title = el('h2', email ? 'Send by email' : 'Share link', 'sf-action-dialog-title');
    title.id = 'sf-share-dialog-title';
    content.append(feedback);
    actions.append(cancel, submit);
    shareDialog.append(title, content, actions);
    shareDialog.showModal();
    if (delivery) delivery.group.querySelector(':checked').focus();
    else days.focus();
  }
  /** Fetch the original bytes with the same size checks for new and existing drafts. */
  async function attachmentFile(s, item, signal) {
    if (exceedsAttachmentLimit(s, item)) throw new Error('File exceeds attachment limit.');
    const res = await fetch(url('/attachment', item.path), {signal, credentials:'same-origin', cache:'no-store', redirect:'error', headers:{'X-SOGo-Files':'1'}});
    if (res.status === 503) throw new Error('Attachments are temporarily unavailable. Try again shortly.');
    if (!res.ok) throw new Error(`Attachment fetch failed (${res.status}). Download manually or share a link instead.`);
    const blob = await res.blob();
    if (blob.size > s.limit) throw new Error('Attachment size exceeds limit.');
    return new File([blob], item.name, {type:'application/octet-stream'});
  }
  /**
   * Hand one file to the native uploader for this draft.
   *
   * @param {Element} editor Native composer that owns the upload queue.
   * @param {HTMLInputElement} input File control belonging to that composer.
   * @param {File} file Original downloaded file to enqueue.
   */
  function handOffAttachment(editor, input, file) {
    // The native uploader checks File instances against its own window's constructor.
    const host = editor.ownerDocument.defaultView;
    const transfer = new host.DataTransfer();
    transfer.items.add(file instanceof host.File ? file : new host.File([file], file.name, {type: file.type}));
    if (editor.matches('[nv-file-drop][uploader]') && typeof host.DragEvent === 'function') {
      // The drop handler queues files without replacing the native file input.
      editor.dispatchEvent(new host.DragEvent('drop', {dataTransfer: transfer, cancelable: true}));
      return;
    }

    // The fallback sends one file. Suppress angular-file-upload's input replacement
    // for this event and then restore the native control's multiple-selection setting.
    const multiple = input.getAttribute('multiple');
    input.removeAttribute('multiple');
    try {
      input.files = transfer.files;
      if (input.files.length !== 1 || input.files[0].name !== file.name) {
        throw new Error('Browser rejected the attachment.');
      }
      input.dispatchEvent(new host.Event('change', {bubbles:true}));
    } finally {
      input.value = '';
      if (multiple !== null) input.setAttribute('multiple', multiple);
    }
  }

  /**
   * Fetch a file and deliver it only while the original draft is open.
   *
   * @param {Object} s Active picker state.
   * @param {Object} item File to attach.
   * @param {HTMLButtonElement} [trigger] Attachment button to disable while fetching.
   */
  async function attachFile(s, item, trigger) {
    if (!valid(s) || s.busy) return;
    if (exceedsAttachmentLimit(s, item)) {
      tell(s, 'File exceeds attachment limit.', true);
      return;
    }
    const input = s.input;
    const editor = s.root.parentElement;
    if (!input?.isConnected || !input.matches(INPUT) || input.closest('#mailEditor') !== editor) {
      tell(s, 'The original draft is no longer available.', true);
      return;
    }
    if (typeof DataTransfer !== 'function' || typeof File !== 'function') { tell(s, 'Browser cannot inject attachments. Download the file and attach it normally.', true); return; }
    s.busy = true;
    if (trigger) trigger.disabled = true;
    tell(s, `Downloading ${item.name} for this draft…`);
    try {
      const file = await attachmentFile(s, item);
      if (!valid(s) || !input.isConnected || !input.matches(INPUT) || input.closest('#mailEditor') !== editor) return;
      handOffAttachment(editor, input, file);
      close();
      // Do not infer success from dispatchEvent. SOGo owns upload, progress and errors.
      if (s.attachmentDebugNotice && editor.isConnected) {
        const note = el('p', 'File handed to SOGo. Verify it appears in the attachment list and finishes uploading before sending.', 'sf-attachment-note');
        note.setAttribute('role', 'status');
        editor.querySelector('.sf-attachment-note')?.remove();
        (editor.querySelector('.sg-mail-editor-attachments') || editor).append(note);
        setTimeout(() => note.remove(), 15000);
      }
    } catch (e) { tell(s, `${e.message} You can still download and attach manually.`, true); }
    finally {
      s.busy = false;
      if (trigger) trigger.disabled = false;
    }
  }
  /** Read the filename and same-origin download URL from a native attachment card. */
  function messageAttachment(card) {
    if (!card.isConnected || !card.matches(MESSAGE_ATTACHMENT_CARD)) return null;
    // A sender can include lookalike markup inside the message body.
    if (card.parentElement.parentElement.closest('.sg-mail-part, [ng-bind-html]')) return null;
    const actions = card.querySelector(':scope > md-dialog-actions');
    const download = [...(actions?.querySelectorAll(':scope > a.sg-icon-button[href]') ?? [])]
      .find(link => link.querySelector('md-icon')?.textContent.trim() === 'file_download');
    const sourceName = card.querySelector(':scope > md-card-content > p.md-caption[title]')?.title;
    if (!download || !sourceName) return null;
    let url;
    try { url = new URL(download.href); } catch (_) { return null; }
    if (url.origin !== location.origin || url.username || url.password || url.search || url.hash
        || !MAIL_DOWNLOAD_PATH.test(url.pathname)) return null;
    const name = sourceName.replace(/[\/\\\x00-\x1f\x7f]/g, '_');
    if (!name.trim() || name === '.' || name === '..') return null;
    return {card, download, url: url.href, name};
  }

  /** Fetch the attachment with the SOGo session and cap bytes before uploading. */
  async function readMessageAttachment(source, limit, signal) {
    const response = await fetch(source.url, {
      mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal
    });
    const disposition = response.headers.get('Content-Disposition') || '';
    // SOGo gives unnamed mail parts a display label but omits Content-Disposition.
    const unnamed = !disposition && /^untitled(?:-\d+(?:-\d+)*)?$/.test(source.name)
      && response.headers.get('Content-Type')?.split(';', 1)[0].trim().toLowerCase() === 'application/octet-stream';
    if (response.status !== 200 || (!unnamed && !/^attachment(?:\s*;|$)/i.test(disposition))) {
      await response.body?.cancel();
      throw new Error('SOGo did not return a downloadable attachment.');
    }

    const tooLarge = `Attachment exceeds the ${size(limit)} upload limit.`;
    if (Number(response.headers.get('Content-Length')) > limit) {
      await response.body?.cancel();
      throw new Error(tooLarge);
    }
    if (!response.body) return new Blob();
    const reader = response.body.getReader();
    const chunks = [];
    let bytes = 0;
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) return new Blob(chunks);
        bytes += value.byteLength;
        if (bytes > limit) {
          await reader.cancel();
          throw new Error(tooLarge);
        }
        chunks.push(value);
      }
    } finally {
      reader.releaseLock();
    }
  }

  /** Save the current message attachment only after the user confirms its folder. */
  async function saveAttachment(s) {
    if (!valid(s) || s.saveButton.disabled) return;
    const {save: source, path} = s;
    const sameAttachment = () => {
      const current = messageAttachment(source.card);
      return current?.url === source.url && current.name === source.name;
    };
    const request = new AbortController();
    let writing = false;
    s.saveRequest = request;
    s.saving = true;
    updateFolderControls(s);
    setStatus(s.saveStatus, 'Reading attachment…');
    try {
      if (!sameAttachment()) throw new Error('The attachment changed. Open the message and try again.');
      const file = await readMessageAttachment(source, s.uploadLimit, request.signal);
      if (!valid(s) || request.signal.aborted) return;
      if (!sameAttachment()) throw new Error('The attachment changed. Open the message and try again.');
      writing = true;
      setStatus(s.saveStatus, `Saving to ${path}…`);
      await uploadToFolder(path, source.name, file, request.signal);
    } catch (e) {
      if (!valid(s)) return;
      const detail = e instanceof TypeError || e instanceof SyntaxError
        ? writing ? UPLOAD_OUTCOME_UNKNOWN : 'Could not read the attachment from SOGo. Try again.'
        : e.message;
      setStatus(s.saveStatus, detail, true);
      return;
    } finally {
      s.saving = false;
      s.saveRequest = null;
      if (valid(s)) updateFolderControls(s);
    }
    if (valid(s)) close();
  }

  /** Add one Save button beside each native attachment download control. */
  function injectSaveButtons() {
    for (const card of document.querySelectorAll(MESSAGE_ATTACHMENT_CARD)) {
      const source = messageAttachment(card);
      if (!source || source.download.parentElement.querySelector('.sf-save-attachment')) continue;
      // Use SOGo's attachment class so the native hover background applies.
      const save = nextcloudButton('Save to Nextcloud', () => {
        const current = messageAttachment(card);
        if (current) open(save, {save: current});
      }, 'sg-icon-button sf-save-attachment');
      save.setAttribute('aria-haspopup', 'dialog');
      save.setAttribute('aria-expanded', 'false');
      sampleTheme(save, [[source.download.querySelector('md-icon'), 'color', '--sf-save-icon-color']]);
      source.download.after(save);
    }
  }

  /** Add integration controls to rendered SOGo views. */
  function inject() {
    if (active && (!active.root.isConnected || !active.trigger.isConnected || (active.input && !active.input.isConnected))) close();
    for (const nav of document.querySelectorAll(NAV)) {
      if (nav.querySelector('.sf-nav')) continue;
      const b = nextcloudButton('Files', () => open(b), 'md-icon-button sf-nav');
      b.setAttribute('aria-expanded', 'false');
      // Place after the mail icon when available; fallback to beginning of group.
      const mail = [...nav.children].find(n => n.querySelector('md-icon')?.textContent.trim() === 'email');
      if (mail) mail.after(b); else nav.prepend(b);
    }
    for (const input of document.querySelectorAll(INPUT)) {
      const parent = input.parentElement;
      if (parent.querySelector('.sf-attach')) continue;
      const b = nextcloudButton('Attach from Files', () => {
        // SOGo can render a fresh input while leaving this toolbar in place.
        const currentInput = parent.querySelector(INPUT);
        if (currentInput) open(b, {input: currentInput});
      }, 'md-icon-button sf-attach');
      b.setAttribute('aria-expanded', 'false');
      b.setAttribute('aria-haspopup', 'dialog');
      const paperclip = parent.querySelector('label[for="fileInput"] md-icon');
      sampleTheme(b, [[paperclip, 'color', '--sf-attach-icon-color']]);
      parent.append(b);
    }
    injectSaveButtons();
  }
  // Avoid running on every DOM mutation synchronously; SOGo re-renders Angular views.
  let scheduled = false;
  const observer = new MutationObserver(() => {
    if (!scheduled) { scheduled = true; requestAnimationFrame(() => { scheduled = false; inject(); }); }
  });
  registerPreferences();
  function start() { observer.observe(document.body, {childList:true, subtree:true}); inject(); }
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start, {once:true});
  window.addEventListener('resize', () => {
    if (!active) return;
    closeRowMenu(active, true);
    layout(active);
  });
  document.addEventListener('pointerdown', event => {
    const rowMenu = active?.rowMenu;
    if (rowMenu && !rowMenu.menu.contains(event.target) && !rowMenu.trigger.contains(event.target)) {
      closeRowMenu(active);
    }
  }, true);
  document.addEventListener('keydown', e => {
    if (!active || e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    if (active.folderDialog?.open) closeFolderForm(active, true);
    else if (active.shareDialog.open) closeShareForm(active, true);
    else if (active.rowMenu) closeRowMenu(active, true);
    else if (!active.input && NARROW.matches && active.drawerOpen) {
      setSidebarOpen(active, false);
      active.drawer.focus();
    } else if (active.search && !active.search.bar.hidden) exitSearch(active);
    else close();
  }, true);
  // Close the overlay when choosing a native SOGo module.
  document.addEventListener('click', e => {
    const target = e.target;
    if (!active || active.input || active.save || !(target instanceof Element) || !target.closest(NAV) || target.closest('.sf-nav')) return;
    if (target.closest('a') === active.hostModule?.link && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
      // The selected native module is already mounted under Files, including any unsaved state.
      e.preventDefault();
      e.stopPropagation();
    }
    close();
  }, true);
})();
