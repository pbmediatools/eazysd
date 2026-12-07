/* EazySD UI. Talks to Python through window.pywebview.api (see webapp.py). */
'use strict';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// Clip types and where they're filed in the PB Media template
const VIDEO_TYPES = ['B-Roll', 'Interview', 'Drone'];
const TYPE_CLASS = { 'B-Roll': 't-broll', 'Interview': 't-interview', 'Drone': 't-drone' };
const TYPE_FOLDER = { 'B-Roll': '03_Video/01_Ground/B-Roll', 'Interview': '03_Video/01_Ground/Interviews', 'Drone': '03_Video/02_Drone', 'Stills': '06_Stills' };
const TYPE_SHORT = { '03_Video/01_Ground/B-Roll': 'Ground/B-Roll', '03_Video/01_Ground/Interviews': 'Ground/Interviews', '03_Video/02_Drone': 'Drone', '06_Stills': 'Stills' };
const RES_LABEL = { '720p': '720p', '1080p': '1080p', '1/2 scale': '½', '1/4 scale': '¼', 'Full res': 'Full' };
const FMT_LABEL = { 'ProRes Proxy': 'ProRes Proxy', 'H.264 (MP4)': 'H.264', 'DNxHR LB': 'DNxHR LB' };
const FMT_NOTE = { 'ProRes Proxy': 'Best for Premiere and Final Cut.', 'H.264 (MP4)': 'Smallest files. Slower to scrub.', 'DNxHR LB': 'For Avid and Resolve.' };

const ICON = {
  check: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"></path></svg>',
  card: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M7 2.5h7.5l4.5 4.5v14.5H7z"></path><path d="M10 6v3M12.5 6v3M15 7v2"></path></svg>',
  folder: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M3 7.5V18a1.5 1.5 0 0 0 1.5 1.5h15A1.5 1.5 0 0 0 21 18V9a1.5 1.5 0 0 0-1.5-1.5H12L10 5H4.5A1.5 1.5 0 0 0 3 6.5z"></path></svg>',
  cloud: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M7 18h10a4 4 0 0 0 .6-7.96A6 6 0 0 0 6.1 9.2 4.5 4.5 0 0 0 7 18z"></path></svg>',
  drive: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="2.5"></rect><circle cx="17" cy="12" r="1" fill="currentColor"></circle></svg>',
  x: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>',
  plus: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"></path></svg>',
  bigCard: '<svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#6E6E73" stroke-width="1.2" stroke-linejoin="round" aria-hidden="true"><path d="M7 2.5h7.5l4.5 4.5v14.5H7z"></path><path d="M10 6v3M12.5 6v3M15 7v2"></path></svg>',
  bigFolder: '<svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#6E6E73" stroke-width="1.2" stroke-linejoin="round" aria-hidden="true"><path d="M3 7.5V18a1.5 1.5 0 0 0 1.5 1.5h15A1.5 1.5 0 0 0 21 18V9a1.5 1.5 0 0 0-1.5-1.5H12L10 5H4.5A1.5 1.5 0 0 0 3 6.5z"></path></svg>',
};

function fmtBytes(n) {
  if (n == null) return '';
  if (n >= 1e12) return (n / 1e12).toFixed(1) + ' TB';
  if (n >= 1e9) return (n / 1e9).toFixed(1) + ' GB';
  if (n >= 1e6) return Math.round(n / 1e6) + ' MB';
  return Math.max(1, Math.round(n / 1e3)) + ' KB';
}
function fmtDur(s) {
  if (!s && s !== 0) return '';
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}
function fmtLeft(s) {
  if (!isFinite(s) || s <= 0) return '';
  if (s < 50) return 'less than a minute left';
  const m = Math.round(s / 60);
  return m < 60 ? `about ${m} min left` : `about ${Math.floor(m / 60)} h ${m % 60} min left`;
}
function plural(n, one, many) { return `${n} ${n === 1 ? one : (many || one + 's')}`; }
function baseName(p) { return String(p || '').split('/').filter(Boolean).pop() || p; }

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

const S = {
  view: 'import',
  screen: 'setup',          // setup | review (Import tab)
  project: '',
  cards: [], dests: [],
  source: null,              // scan result
  scanning: false,
  clips: [], byId: {}, idByPath: {},
  cat: {}, skip: new Set(), thumbs: {}, meta: {}, names: {},
  filter: 'all', query: '',
  suggest: [],
  strips: {},   // id -> { n, duration, frames: [blob URL], loaded }
  sel: new Set(), anchor: null,
  proxy: { enabled: true, format: 'ProRes Proxy', resolution: '720p' },
  duplicates: 'skip', sort: 'date',
  phase: 'setup',            // setup | running | stopping | done
  run: null,
  batch: { source: '', output: '', recurse: true, format: 'ProRes Proxy', resolution: '720p', phase: 'setup', files: [], status: {}, errors: [], done: 0, total: 0 },
  formats: ['ProRes Proxy', 'H.264 (MP4)', 'DNxHR LB'],
  resolutions: ['720p', '1080p', '1/2 scale', '1/4 scale', 'Full res'],
  ffmpeg: true,
};

let API = null;
window.addEventListener('error', (e) => { try { API && API.log_js(`${e.message} @ ${e.filename}:${e.lineno}`); } catch (x) { /* ignore */ } });
window.addEventListener('unhandledrejection', (e) => { try { API && API.log_js('promise: ' + (e.reason && e.reason.stack || e.reason)); } catch (x) { /* ignore */ } });
const call = async (name, ...args) => {
  try { return await API[name](...args); }
  catch (e) {
    console.error(name, e);
    try { API.log_js(`${name} failed: ${e && e.message ? e.message : e}`); } catch (x) { /* ignore */ }
    toast('Something went wrong: ' + (e && e.message ? e.message : e)); return null;
  }
};

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

async function boot() {
  if (API) return;
  API = window.pywebview.api;
  const init = await call('init');
  if (!init) return;
  const st = init.settings || {};
  S.project = st.project || '';
  Object.assign(S.proxy, st.proxy || {});
  S.duplicates = st.duplicates || 'skip';
  S.sort = st.sort || 'date';
  Object.assign(S.batch, st.batch || {});
  S.dests = init.destinations || [];
  S.cards = init.cards || [];
  S.formats = init.formats || S.formats;
  S.resolutions = init.resolutions || S.resolutions;
  S.ffmpeg = init.ffmpeg !== false;
  $('project').value = S.project;
  await refreshSuggestions();
  wire();
  sizeProjectField();
  renderAll();
  if (!S.ffmpeg) {
    modal('FFmpeg isn’t installed', 'EazySD needs FFmpeg to make thumbnails and proxies.\n\nInstall it with Homebrew:\nbrew install ffmpeg\n\nCopying footage still works without it.');
  }
  if (S.cards.length) selectSource(S.cards[0].path);
  checkBlocked();
  setInterval(pollEvents, 150);
  setInterval(refreshCards, 3000);
}
if (window.pywebview && window.pywebview.api) boot();
window.addEventListener('pywebviewready', boot);

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------

let saveTimer = null, previewTimer = null;
function saveSettings(partial) {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => call('save_settings', partial), 300);
}

function wire() {
  $('tabImport').onclick = () => setView('import');
  $('tabBatch').onclick = () => setView('batch');
  $('project').addEventListener('input', (e) => setProject(e.target.value, 'toolbar'));
  $('project').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });
  $('openExisting').onclick = openExisting;
  $('changeSetup').onclick = () => setScreen('setup');
  $('filter').addEventListener('input', (e) => { S.query = e.target.value.trim().toLowerCase(); renderTable(); });
  $('rows').addEventListener('click', onRowClick);
  $('rows').addEventListener('change', onTypeChange);
  $('updatePill').onclick = () => { if (S.update) call('open_url', S.update.url); };
  document.addEventListener('keydown', onKey);
  $('modal').addEventListener('click', (e) => { if (e.target === $('modal')) closeModal(); });

  // batch
  $('batchRecurse').onclick = () => {
    if (S.batch.phase === 'running') return;
    S.batch.recurse = !S.batch.recurse; saveSettings({ batch: { recurse: S.batch.recurse } }); renderBatch();
  };
}

function setProject(v, from) {
  S.project = v;
  if (from !== 'toolbar') $('project').value = v;
  const sp = $('setupProject');
  if (sp && from !== 'setup') sp.value = v;
  $('project').classList.remove('invalid');
  sizeProjectField();
  saveSettings({ project: S.project });
  schedulePreview();
  if (S.screen === 'setup') { updateSetupSteps(); renderSetupDests(); renderFooter(); }
  else { renderSidebar(); renderInspector(); renderFooter(); }
}

async function openExisting() {
  const r = await call('open_existing');
  if (!r || !r.ok) return;
  S.dests = r.destinations;
  setProject(r.project);
  if (r.note) toast(r.note); else toast(`Adding to ${r.project}`);
  renderAll();
}

function setupReady() {
  const problems = [];
  if (!S.source || S.scanning) problems.push(S.scanning ? 'Reading the card…' : 'Choose a card or folder');
  else if (!S.clips.length) problems.push('No videos or photos on this card');
  if (!S.project.trim()) problems.push('Name the project');
  if (!S.dests.some((d) => d.available)) problems.push(S.dests.length ? 'Connect the destination drive' : 'Add a destination');
  return problems;
}

function setScreen(sc) {
  if (sc === 'review' && setupReady().length) return;
  if (sc === 'setup' && (S.phase === 'running' || S.phase === 'stopping')) return;
  S.screen = sc;
  if (sc === 'setup' && S.phase === 'done') { S.phase = 'setup'; S.run = null; }
  renderAll();
  if (sc === 'review') { schedulePreview(); $('rows').focus({ preventScroll: true }); }
}

function setView(v) {
  S.view = v;
  $('tabImport').classList.toggle('on', v === 'import'); $('tabImport').setAttribute('aria-selected', v === 'import');
  $('tabBatch').classList.toggle('on', v === 'batch'); $('tabBatch').setAttribute('aria-selected', v === 'batch');
  $('importView').hidden = v !== 'import';
  $('batchView').hidden = v !== 'batch';
  renderAll();
}

function sizeProjectField() {
  const el = $('project');
  const ctx = (sizeProjectField.c = sizeProjectField.c || document.createElement('canvas').getContext('2d'));
  ctx.font = '600 13px ' + getComputedStyle(el).fontFamily;
  const w = ctx.measureText(el.value || el.placeholder).width;
  el.style.width = Math.ceil(Math.min(360, Math.max(120, w + 18))) + 'px';
}

function renderAll() {
  const setup = S.view === 'import' && S.screen === 'setup';
  $('setupView').hidden = !setup;
  $('reviewSidebar').hidden = setup;
  $('reviewMain').hidden = setup;
  $('inspector').hidden = setup;
  renderToolbar();
  if (S.view === 'import') {
    if (setup) renderSetup();
    else { renderSidebar(); renderTable(); renderInspector(); }
  } else renderBatch();
  renderFooter();
}

// ---------------------------------------------------------------------------
// Cards and scanning
// ---------------------------------------------------------------------------

async function refreshCards() {
  if (S.view !== 'import' || document.hidden) return;
  const cards = await call('list_cards');
  if (!cards) return;
  if (!S.dests.length && S.phase === 'setup') {
    const before = JSON.stringify(S.suggest);
    await refreshSuggestions();
    if (JSON.stringify(S.suggest) !== before && S.screen === 'setup') renderSetupDests();
  }
  const before = S.cards.map((c) => c.path).join('|');
  const after = cards.map((c) => c.path).join('|');
  S.cards = cards;
  if (S.phase === 'setup') checkBlocked();
  if (before !== after) {
    const added = cards.find((c) => !before.split('|').includes(c.path));
    const busy = S.phase === 'running' || S.phase === 'stopping';
    const removed = S.source && S.source.is_card && !cards.some((c) => S.source.source === c.path || S.source.source.startsWith(c.path + '/'));
    if (added && !busy && S.screen === 'setup') {
      selectSource(added.path);                       // new card: pick it straight away
      toast(`${added.name} is ready`);
    } else if (added && !busy && S.phase === 'setup') {
      toast(`${added.name} was inserted`, 'Use this card', () => { S.screen = 'setup'; selectSource(added.path); });
    } else if (added) {
      toast(`${added.name} was inserted. It’ll be ready after this import.`);
    }
    if (removed && !busy) {
      toast(`${S.source.name} was removed`);
      if (S.phase !== 'done') { S.source = null; S.clips = []; S.screen = 'setup'; }
    }
    renderAll();
  }
}

async function addDestination(path, pick, start) {
  // pick: open the folder picker (optionally starting at `start`); otherwise add `path` directly
  const r = await call('add_destination', pick ? null : path, start || '');
  if (!r) return;
  if (r.error) modal('Can’t add that destination', r.error);
  else if (r.ok) toast(`Copying to ${r.destinations[r.destinations.length - 1].name}`);
  S.dests = r.destinations;
  await refreshSuggestions();
  renderAll(); schedulePreview();
}

async function refreshSuggestions() {
  const sug = await call('suggest_locations');
  if (sug) S.suggest = sug;
}

let blockedWarned = '';
async function checkBlocked() {
  const blocked = await call('blocked_volumes');
  if (blocked && blocked.length && blocked.join() !== blockedWarned) {
    blockedWarned = blocked.join();
    modal('EazySD can’t see inside ' + blocked.join(', '),
      'macOS is blocking access to this drive or card.\n\nOpen System Settings › Privacy & Security › Files and Folders › EazySD and turn on “Removable Volumes” (or “Network Volumes” for a network drive). Then quit and reopen EazySD.');
  }
}

async function chooseFolder() {
  const p = await call('choose_folder');
  if (p) selectSource(p);
}

async function selectSource(path) {
  if (S.phase === 'running' || S.phase === 'stopping') return;
  S.scanning = true; S.phase = 'setup'; S.run = null;
  S.source = { source: path, name: baseName(path) };
  Object.values(S.thumbs).forEach((u) => { try { URL.revokeObjectURL(u); } catch (e) { /* ignore */ } });
  Object.values(S.strips).forEach((st) => st.frames.forEach((u) => { if (u) try { URL.revokeObjectURL(u); } catch (e) { /* ignore */ } }));
  S.strips = {};
  S.clips = []; S.byId = {}; S.idByPath = {}; S.cat = {}; S.skip = new Set(); S.thumbs = {}; S.meta = {}; S.names = {};
  S.sel = new Set(); S.anchor = null;
  if (S.phase !== 'done') S.screen = 'setup';
  renderAll();
  const r = await call('scan', path);
  S.scanning = false;
  if (!r || !r.ok) {
    S.source = null;
    renderAll();
    if (r && r.error) modal('Couldn’t read that card', r.error);
    return;
  }
  S.source = r;
  S.clips = r.clips;
  for (const c of r.clips) { S.byId[c.id] = c; S.idByPath[c.path] = c.id; S.cat[c.id] = c.category; }
  const vidFolders = new Set(r.clips.filter((c) => c.kind === 'video').map((c) => c.folder));
  S.multiFolder = vidFolders.size > 1;
  S.filter = 'all';
  renderAll();
  schedulePreview();
}

// ---------------------------------------------------------------------------
// Preview of new names
// ---------------------------------------------------------------------------

function importFiles() {
  return S.clips.filter((c) => !S.skip.has(c.id)).map((c) => ({ id: c.id, category: c.kind === 'video' ? S.cat[c.id] : 'Stills' }));
}
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    if (!S.clips.length) return;
    const r = await call('preview', { project: S.project || 'Project', sort: S.sort, files: importFiles(), proxy: S.proxy });
    if (!r) return;
    S.names = r.names || {};
    for (const c of S.clips) updateRow(c.id);
    renderInspector();
  }, 180);
}

// ---------------------------------------------------------------------------
// Toolbar + sidebar
// ---------------------------------------------------------------------------

function renderToolbar() {
  let s = '';
  if (S.view === 'batch') s = 'Make proxies for footage that’s already copied';
  else if (S.scanning) s = `Reading ${S.source ? S.source.name : 'card'}…`;
  else if (!S.source) s = S.cards.length ? 'Choose a card to start' : 'Insert a card or choose a folder';
  else if (S.phase === 'running') s = `Importing from ${S.source.name}`;
  else if (S.phase === 'stopping') s = 'Stopping…';
  else if (S.phase === 'done') s = `Imported from ${S.source.name}`;
  else s = `Ready to import from ${S.source.name}`;
  if (S.view === 'import' && S.screen === 'setup' && S.phase === 'setup') s = S.scanning ? s : 'New import';
  $('tbStatus').textContent = s;
  document.querySelector('.tb-project').classList.toggle('hidden-tb', S.view === 'import' && S.screen === 'setup');
  const locked = S.phase === 'running' || S.phase === 'stopping';
  $('project').disabled = locked;
  $('openExisting').disabled = locked;
  $('tabBatch').disabled = locked;
  $('tabImport').disabled = S.batch.phase === 'running';
  const up = $('updatePill');
  up.hidden = !S.update;
  if (S.update) up.textContent = `EazySD ${S.update.version} is available`;
}

function sourceSummary() {
  if (!S.source || !S.source.clips) return '';
  const v = S.clips.filter((c) => c.kind === 'video').length;
  const ph = S.clips.length - v;
  const size = S.clips.reduce((a, c) => a + c.size, 0);
  return [v ? plural(v, 'video') : '', ph ? plural(ph, 'photo') : '', fmtBytes(size)].filter(Boolean).join(' · ');
}
function isCardPath(p) { return S.cards.some((c) => p === c.path || p.startsWith(c.path + '/')); }

function destIcon(d) { return d.kind === 'cloud' ? ICON.cloud : d.kind === 'drive' ? ICON.drive : ICON.folder; }

// Review screen: what was chosen on the setup screen, read-only
function renderSidebar() {
  const locked = S.phase === 'running' || S.phase === 'stopping';
  const src = S.source;
  $('cards').innerHTML = src ? `<div class="item on">${src.is_card || isCardPath(src.source) ? ICON.card : ICON.folder}
      <span class="grow"><span class="title">${esc(src.name)}</span><span class="sub">${esc(sourceSummary())}</span></span></div>` : '';
  $('projSummary').innerHTML = `<div class="item">${ICON.folder}<span class="grow"><span class="title">${esc(S.project || 'Not named')}</span>
      <span class="sub">${esc(S.dests.length > 1 ? `Made in all ${S.dests.length} places` : 'Project folder')}</span></span></div>`;
  const pct = S.run && S.run.totalBytes ? Math.min(100, (100 * S.run.bytesDone) / S.run.totalBytes) : 0;
  $('dests').innerHTML = S.dests.map((d) => {
    const body = S.run
      ? `<span class="mini-bar"><i style="width:${S.phase === 'done' ? 100 : pct}%"></i></span>`
      : `<span class="sub path">${esc(d.available ? d.sub : 'Not connected')}</span>`;
    return `<div class="item ${d.available ? '' : 'unavailable'}" title="${esc(d.path)}">${destIcon(d)}<span class="grow"><span class="title">${esc(d.name)}</span>${body}</span></div>`;
  }).join('');
  $('changeSetup').hidden = locked;
}

// ---------------------------------------------------------------------------
// Setup screen: card, project, destination
// ---------------------------------------------------------------------------

function renderSetup() {
  const el = $('setupView');
  if (!el.dataset.built) {
    el.innerHTML = `<div class="setup-wrap">
      <div class="setup-head"><h1>New import</h1><p>Choose the card, name the project and pick where it goes. Next you’ll check the clips.</p></div>
      <section class="setup-step"><span class="step-n" id="stepN1">1</span><div class="step-body">
        <h2>Card or folder</h2>
        <div class="tiles" id="setupSources"></div></div></section>
      <section class="setup-step"><span class="step-n" id="stepN2">2</span><div class="step-body">
        <h2><label for="setupProject">Project name</label></h2>
        <input id="setupProject" class="big-input" placeholder="e.g. Falcon_RatBuffet_Shoot" spellcheck="false" autocomplete="off">
        <div class="row-links"><span class="note" id="setupNaming"></span><button type="button" class="link-btn" id="setupExisting">Add to an existing project…</button></div>
      </div></section>
      <section class="setup-step"><span class="step-n" id="stepN3">3</span><div class="step-body">
        <h2>Copy to</h2>
        <div class="list" id="setupDests"></div></div></section>
    </div>`;
    el.dataset.built = '1';
    $('setupProject').addEventListener('input', (e) => setProject(e.target.value, 'setup'));
    $('setupProject').addEventListener('keydown', (e) => { if (e.key === 'Enter') setScreen('review'); });
    $('setupExisting').onclick = openExisting;
  }
  if (document.activeElement !== $('setupProject')) $('setupProject').value = S.project;
  renderSetupSources();
  renderSetupDests();
  updateSetupSteps();
}

function updateSetupSteps() {
  const p = setupReady();
  const done = [S.source && !S.scanning && S.clips.length > 0, !!S.project.trim(), S.dests.some((d) => d.available)];
  done.forEach((ok, i) => {
    const n = $('stepN' + (i + 1));
    if (!n) return;
    n.classList.toggle('done', ok);
    n.innerHTML = ok ? ICON.check : String(i + 1);
  });
  const naming = $('setupNaming');
  if (naming) {
    const proj = S.project.trim();
    naming.textContent = proj ? `Clips are renamed ${proj}_BRoll_001, ${proj}_Drone_001…` : 'Clips are renamed with this name, their type and a number.';
  }
  return p;
}

function renderSetupSources() {
  const tiles = [];
  for (const c of S.cards) {
    const on = S.source && (S.source.source === c.path || S.source.source.startsWith(c.path + '/'));
    let sub = `${fmtBytes(c.used)} used`;
    if (on && S.scanning) sub = '<span class="spinner" aria-hidden="true"></span>Reading…';
    else if (on && S.source.clips) sub = `<span class="ready">${esc(sourceSummary() || 'No videos or photos')}</span>`;
    tiles.push(`<button type="button" class="tile ${on ? 'on' : ''}" data-card="${esc(c.path)}" aria-pressed="${!!on}">
      ${ICON.card.replace('width="18" height="18"', 'width="26" height="26"')}<span class="t">${esc(c.name)}</span><span class="s">${sub}</span>
      ${on ? `<span class="check">${ICON.check}</span>` : ''}</button>`);
  }
  if (S.source && !isCardPath(S.source.source)) {
    const sub = S.scanning ? '<span class="spinner" aria-hidden="true"></span>Reading…' : esc(sourceSummary() || 'No videos or photos');
    tiles.push(`<button type="button" class="tile on" data-choose="1" title="${esc(S.source.source)}">
      ${ICON.folder.replace('width="18" height="18"', 'width="26" height="26"')}<span class="t">${esc(S.source.name)}</span><span class="s">${sub}</span>
      <span class="check">${ICON.check}</span></button>`);
  }
  tiles.push(`<button type="button" class="tile dashed" data-choose="1">
    ${ICON.folder.replace('width="18" height="18"', 'width="26" height="26"')}<span class="t">Choose a folder…</span>
    <span class="s">${S.cards.length ? 'Footage that’s not on a card' : 'No card found. Insert one, or pick any folder.'}</span></button>`);
  $('setupSources').innerHTML = tiles.join('');
  $('setupSources').querySelectorAll('[data-card]').forEach((b) => (b.onclick = () => selectSource(b.dataset.card)));
  $('setupSources').querySelectorAll('[data-choose]').forEach((b) => (b.onclick = chooseFolder));
}

function renderSetupDests() {
  const box = $('setupDests');
  if (!box) return;
  const parts = [];
  if (!S.dests.length) {
    parts.push(`<button type="button" class="add-dest" id="addDest">
      <span class="plus">${ICON.plus}</span>
      <span><span class="t">Add a destination</span><span class="s">Pick the folder your client projects live in. EazySD makes the project folder inside it.</span></span></button>`);
    if (S.suggest.length) {
      parts.push('<div class="suggest-h">Suggestions</div>');
      S.suggest.forEach((g, i) => parts.push(`<button type="button" class="item" data-suggest="${i}" title="${esc(g.path)}">${g.kind === 'cloud' ? ICON.cloud : ICON.drive}<span class="grow"><span class="title">${esc(g.title)}</span><span class="sub">${esc(g.sub)}</span></span></button>`));
    }
  } else {
    S.dests.forEach((d) => parts.push(`<div class="item dest ${d.available ? '' : 'unavailable'}" title="${esc(d.path)}">${destIcon(d)}
      <span class="grow"><span class="title">${esc(d.name)}</span><span class="sub path">${esc(d.available ? d.sub : 'Not connected')}${d.available && d.free != null ? ` · ${fmtBytes(d.free)} free` : ''}</span></span>
      <button type="button" class="remove" data-remove="${esc(d.path)}" aria-label="Remove ${esc(d.name)}">${ICON.x}</button></div>`));
    const proj = S.project.trim();
    parts.push(`<div class="dest-project">${proj ? `Creates <b>${esc(proj)}</b> in ${S.dests.length > 1 ? 'each of these' : 'this folder'}, laid out like the template folder, with the Premiere and After Effects projects named to match.` : 'The project folder is made inside this folder.'}</div>`);
    if (S.dests.length < 3) parts.push('<button id="addDest" class="link-btn" type="button">Add another destination (for a backup copy)…</button>');
  }
  box.innerHTML = parts.join('');
  const add = $('addDest');
  if (add) add.onclick = () => addDestination(null, true, '');
  box.querySelectorAll('[data-suggest]').forEach((b) => (b.onclick = () => {
    const g = S.suggest[Number(b.dataset.suggest)];
    addDestination(g.path, g.pick, g.start || g.path);
  }));
  box.querySelectorAll('[data-remove]').forEach((b) => (b.onclick = async () => {
    S.dests = (await call('remove_destination', b.dataset.remove)) || S.dests;
    await refreshSuggestions();
    renderSetupDests(); updateSetupSteps(); renderFooter();
  }));
}

// ---------------------------------------------------------------------------
// Table
// ---------------------------------------------------------------------------

function sortedClips(list) {
  const out = list.slice();
  if (S.sort === 'date') out.sort((a, b) => a.shot - b.shot || a.name.localeCompare(b.name));
  else out.sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
  return out;
}

function visibleClips() {
  let list = S.clips;
  const f = S.filter;
  if (f === 'all') list = list.slice();
  else if (f === 'photos') list = list.filter((c) => c.kind === 'photo');
  else if (f === 'skipped') list = list.filter((c) => S.skip.has(c.id));
  else list = list.filter((c) => c.kind === 'video' && S.cat[c.id] === f && !S.skip.has(c.id));
  if (S.query) list = list.filter((c) => c.name.toLowerCase().includes(S.query) || (S.names[c.id] && S.names[c.id].new_name.toLowerCase().includes(S.query)));
  return sortedClips(list);
}

function renamedText(c) {
  if (S.skip.has(c.id)) return 'Not imported';
  const n = S.names[c.id];
  if (!n) return '…';
  return `${TYPE_SHORT[n.folder] || baseName(n.folder)}/${n.new_name}`;
}

function statusOf(c) {
  // returns {text, cls, bar: null | {pct, cls, ind}}
  if (S.skip.has(c.id)) return { text: S.phase === 'setup' ? 'Won’t import' : 'Not imported', cls: 'muted' };
  if (!S.run) return { text: 'Ready', cls: 'muted' };
  const s = S.run.status[c.id] || {};
  const proxies = S.run.proxy && c.kind === 'video';
  if (s.copy === 'failed') return { text: 'Copy failed', cls: 'red' };
  if (s.proxy === 'failed') return { text: 'Proxy failed', cls: 'red' };
  if (s.proxy === 'ready') return { text: s.copy === 'already' ? 'Already there · proxy ready' : 'Copied · proxy ready', cls: 'green' };
  if (s.proxy === 'making') return { text: `Making proxy ${Math.round((s.frac || 0) * 100)}%`, cls: 'orange', bar: { pct: (s.frac || 0) * 100, cls: 'orange' } };
  if (s.copy === 'copying') return { text: 'Copying', cls: 'blue', bar: { ind: true } };
  if (s.copy === 'copied' || s.copy === 'already') {
    const t = s.copy === 'already' ? 'Already imported' : 'Copied';
    if (proxies && S.phase !== 'done') return { text: t, cls: '' };
    return { text: t, cls: S.phase === 'done' && !proxies ? 'green' : '' };
  }
  if (S.phase === 'done') return { text: 'Not copied', cls: 'muted' };
  return { text: 'Waiting', cls: 'muted' };
}

function statusHtml(c) {
  const s = statusOf(c);
  const bar = s.bar ? `<div class="bar ${s.bar.cls || ''} ${s.bar.ind ? 'ind' : ''}"><i style="${s.bar.ind ? '' : `width:${s.bar.pct}%`}"></i></div>` : '';
  return `<span class="st ${s.cls}">${esc(s.text)}</span>${bar}`;
}

function typeCell(c) {
  if (c.kind !== 'video') return '<span class="type-cell"><span class="tdot t-stills"></span><span class="type-fixed">Stills</span></span>';
  const dot = `<span class="tdot ${S.skip.has(c.id) ? '' : TYPE_CLASS[S.cat[c.id]]}"></span>`;
  const locked = S.phase !== 'setup' || S.skip.has(c.id);
  if (locked) return `<span class="type-cell">${dot}<span class="type-fixed">${esc(S.cat[c.id])}</span></span>`;
  return `<span class="type-cell">${dot}<label class="sr" for="t-${c.id}">Type for ${esc(c.name)}</label><select id="t-${c.id}" class="type-select" data-type="${c.id}">${VIDEO_TYPES.map((t) => `<option ${S.cat[c.id] === t ? 'selected' : ''}>${t}</option>`).join('')}</select></span>`;
}

function rowHtml(c) {
  const sel = S.sel.has(c.id);
  const thumb = S.thumbs[c.id] ? ` style="background-image:url('${S.thumbs[c.id]}')"` : '';
  const m = S.meta[c.id];
  const len = c.kind === 'video' ? (m ? fmtDur(m.duration) : '') : fmtBytes(c.size);
  const tint = c.kind === 'video' && !S.skip.has(c.id) ? TYPE_CLASS[S.cat[c.id]] || '' : '';
  return `<div class="row grid ${tint} ${sel ? 'sel' : ''} ${S.skip.has(c.id) ? 'skip' : ''}" role="option" aria-selected="${sel}" data-id="${c.id}">
    <div class="thumb" data-thumb${thumb}></div>
    <div style="min-width:0"><div class="name">${esc(c.name)}</div>${c.folder && S.multiFolder ? `<div class="tiny" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(c.folder)}</div>` : ''}</div>
    <div class="renamed" data-renamed>${esc(renamedText(c))}</div>
    <div data-typecell>${typeCell(c)}</div>
    <div class="len" data-len>${esc(len)}</div>
    <div class="status" data-status>${statusHtml(c)}</div>
  </div>`;
}

function renderTable() {
  const list = visibleClips();
  renderFilterTabs();
  const sortLabel = S.sort === 'date' ? 'Date shot' : 'File name';
  $('listSub').innerHTML = S.clips.length
    ? `<button type="button" class="sort-link" id="sortToggle" ${S.phase !== 'setup' ? 'disabled' : ''} title="Order clips are numbered in. Click to change.">${sortLabel} order</button>`
    : '';
  const st = $('sortToggle');
  if (st) st.onclick = () => { S.sort = S.sort === 'date' ? 'name' : 'date'; saveSettings({ sort: S.sort }); renderTable(); schedulePreview(); };
  $('rows').innerHTML = list.map(rowHtml).join('');

  const empty = $('empty');
  if (S.scanning) {
    empty.hidden = false;
    empty.innerHTML = `<div class="spinner" aria-hidden="true"></div><h3>Reading ${esc(S.source ? S.source.name : 'card')}…</h3>`;
  } else if (!S.source) {
    empty.hidden = false;
    empty.innerHTML = `${S.cards.length ? ICON.bigCard : ICON.bigCard}<h3>${S.cards.length ? 'Choose a card' : 'Insert a card'}</h3>
      <p>${S.cards.length ? 'Pick a card on the left to see its footage.' : 'EazySD finds camera cards as soon as they’re inserted. You can also import from any folder.'}</p>
      <button type="button" class="btn" id="emptyChoose">Choose a folder…</button>`;
    $('emptyChoose').onclick = chooseFolder;
  } else if (!S.clips.length) {
    empty.hidden = false;
    empty.innerHTML = `${ICON.bigFolder}<h3>No videos or photos here</h3><p>Try the card’s top level, or a folder with clips in it.</p><button type="button" class="btn" id="emptyChoose">Choose another folder…</button>`;
    $('emptyChoose').onclick = chooseFolder;
  } else if (!list.length) {
    empty.hidden = false;
    empty.innerHTML = `<h3>Nothing here</h3><p>${S.query ? 'No clips match that filter.' : 'No clips of this type.'}</p>`;
  } else {
    empty.hidden = true;
  }
}

function renderFilterTabs() {
  const tabs = $('filterTabs');
  if (!S.clips.length) { tabs.hidden = true; return; }
  tabs.hidden = false;
  const vids = S.clips.filter((c) => c.kind === 'video');
  const photos = S.clips.filter((c) => c.kind === 'photo').length;
  const skipped = S.clips.filter((c) => S.skip.has(c.id)).length;
  const defs = [['all', 'All', S.clips.length]];
  for (const t of VIDEO_TYPES) {
    const n = vids.filter((c) => S.cat[c.id] === t && !S.skip.has(c.id)).length;
    if (n || S.filter === t) defs.push([t, t, n]);     // hide empty types to keep the tabs short
  }
  if (photos) defs.push(['photos', 'Photos', photos]);
  if (skipped) defs.push(['skipped', 'Not importing', skipped]);
  if (!defs.some(([k]) => k === S.filter)) S.filter = 'all';
  tabs.innerHTML = defs.map(([k, label, n]) =>
    `<button type="button" role="tab" aria-selected="${S.filter === k}" class="${S.filter === k ? 'on' : ''}" data-filter="${esc(k)}">${TYPE_CLASS[k] ? `<span class="tdot ${TYPE_CLASS[k]}"></span>` : ''}${esc(label)}<span class="n">${n}</span></button>`).join('');
  tabs.querySelectorAll('[data-filter]').forEach((b) => (b.onclick = () => {
    S.filter = b.dataset.filter; S.sel.clear(); renderTable(); renderInspector();
  }));
}

function rowEl(id) { return $('rows').querySelector(`[data-id="${id}"]`); }

function updateRow(id) {
  const el = rowEl(id);
  const c = S.byId[id];
  if (!el || !c) return;
  el.querySelector('[data-renamed]').textContent = renamedText(c);
  el.querySelector('[data-status]').innerHTML = statusHtml(c);
  const m = S.meta[id];
  if (c.kind === 'video' && m) el.querySelector('[data-len]').textContent = fmtDur(m.duration);
  if (S.thumbs[id]) el.querySelector('[data-thumb]').style.backgroundImage = `url('${S.thumbs[id]}')`;
}

function onRowClick(e) {
  const row = e.target.closest('.row');
  if (e.target.closest('select')) {
    // Opening a row's Type menu selects that row, unless it's part of the current selection
    if (row && !S.sel.has(row.dataset.id)) { S.sel = new Set([row.dataset.id]); S.anchor = row.dataset.id; renderSelection(); }
    return;
  }
  const list = visibleClips().map((c) => c.id);
  if (!row) { S.sel.clear(); renderSelection(); return; }
  const id = row.dataset.id;
  if (e.shiftKey && S.anchor && list.includes(S.anchor)) {
    const a = list.indexOf(S.anchor), b = list.indexOf(id);
    const [lo, hi] = a < b ? [a, b] : [b, a];
    if (!e.metaKey) S.sel.clear();
    list.slice(lo, hi + 1).forEach((x) => S.sel.add(x));
  } else if (e.metaKey || e.ctrlKey) {
    S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id);
    S.anchor = id;
  } else {
    S.sel = new Set([id]);
    S.anchor = id;
  }
  renderSelection();
}

function renderSelection() {
  $('rows').querySelectorAll('.row').forEach((r) => {
    const on = S.sel.has(r.dataset.id);
    r.classList.toggle('sel', on);
    r.setAttribute('aria-selected', on);
  });
  renderInspector();
}

function setType(ids, type) {
  if (S.phase !== 'setup') return;
  ids.forEach((id) => { if (S.byId[id] && S.byId[id].kind === 'video') { S.cat[id] = type; S.skip.delete(id); } });
  refreshAfterEdit();
}
function setSkip(ids, skip) {
  if (S.phase !== 'setup') return;
  ids.forEach((id) => (skip ? S.skip.add(id) : S.skip.delete(id)));
  refreshAfterEdit();
}
function refreshAfterEdit() {
  renderSidebar(); renderTable(); renderInspector(); renderFooter(); schedulePreview();
}

function onTypeChange(e) {
  const sel = e.target.closest('select[data-type]');
  if (!sel) return;
  const id = sel.dataset.type;
  const ids = S.sel.has(id) && S.sel.size > 1 ? [...S.sel] : [id];
  setType(ids, sel.value);
}

function onKey(e) {
  if ((e.metaKey || e.ctrlKey) && e.key === ',') { e.preventDefault(); openSettings(); return; }
  if (!$('modal').hidden) { if (e.key === 'Escape' || (e.key === 'Enter' && e.target.tagName !== 'BUTTON')) closeModal(); return; }
  const tag = (e.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
  if (S.view !== 'import' || !S.clips.length) return;
  const list = visibleClips().map((c) => c.id);
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'a') {
    e.preventDefault(); S.sel = new Set(list); renderSelection(); return;
  }
  if (e.key === 'Escape') { S.sel.clear(); renderSelection(); return; }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    const cur = S.anchor && list.includes(S.anchor) ? list.indexOf(S.anchor) : -1;
    const next = Math.max(0, Math.min(list.length - 1, cur + (e.key === 'ArrowDown' ? 1 : -1)));
    if (e.shiftKey) S.sel.add(list[next]); else S.sel = new Set([list[next]]);
    S.anchor = list[next];
    renderSelection();
    const el = rowEl(list[next]); if (el) el.scrollIntoView({ block: 'nearest' });
    return;
  }
  if (!S.sel.size || S.phase !== 'setup') return;
  const ids = [...S.sel];
  if (['1', '2', '3'].includes(e.key)) { setType(ids, VIDEO_TYPES[Number(e.key) - 1]); return; }
  if (e.key === 'Backspace' || e.key === 'Delete') {
    e.preventDefault();
    const allSkipped = ids.every((id) => S.skip.has(id));
    setSkip(ids, !allSkipped);
  }
}

// ---------------------------------------------------------------------------
// Inspector
// ---------------------------------------------------------------------------

function segHtml(name, options, value, labels, disabled) {
  return `<div class="seg fill" role="radiogroup" aria-label="${esc(name)}">${options.map((o) =>
    `<button type="button" role="radio" aria-checked="${o === value}" class="${o === value ? 'on' : ''}" data-seg="${esc(name)}" data-val="${esc(o)}" ${disabled ? 'disabled' : ''}>${esc((labels && labels[o]) || o)}</button>`).join('')}</div>`;
}

function renderInspector() {
  if (S.view !== 'import') return;
  const el = $('inspector');
  const locked = S.phase !== 'setup';
  const parts = [];
  const sel = [...S.sel].filter((id) => S.byId[id]);

  if (sel.length === 1) {
    const c = S.byId[sel[0]];
    const n = S.names[c.id];
    const m = S.meta[c.id] || {};
    const skipped = S.skip.has(c.id);
    const thumb = S.thumbs[c.id] ? ` style="background-image:url('${S.thumbs[c.id]}')"` : '';
    const rows = [['Original', c.name]];
    if (c.folder) rows.push(['On card', c.folder]);
    rows.push(['New name', skipped ? 'Not imported' : n ? n.new_name : '…']);
    rows.push(['Folder', skipped ? '—' : TYPE_FOLDER[c.kind === 'video' ? S.cat[c.id] : 'Stills']]);
    if (c.kind === 'video') {
      if (m.format) rows.push(['Format', m.format]);
      if (m.channels != null) rows.push(['Audio', m.channels ? plural(m.channels, 'channel') : 'None']);
      if (S.proxy.enabled && !skipped && n && n.proxy) rows.push(['Proxy', n.proxy.replace('03_Video/', '')]);
    }
    rows.push(['Size', fmtBytes(c.size)]);
    const skim = c.kind === 'video';
    parts.push(`<section><h2>Selected ${c.kind === 'video' ? 'clip' : 'photo'}</h2>
      <div class="preview ${skim ? 'skim' : ''}"${thumb} ${skim ? `data-skim="${c.id}" tabindex="0" role="slider" aria-label="Skim through ${esc(c.name)}" aria-valuemin="0" aria-valuemax="${Math.round(m.duration || 0)}" aria-valuenow="0"` : ''}>
        ${skim ? '<span class="skim-head" hidden></span>' : ''}
        ${m.duration ? `<span class="badge" data-skim-badge>${fmtDur(m.duration)}</span>` : ''}
      </div>
      ${skim ? `<div class="skim-hint"><span data-skim-hint>${skimHint(c.id)}</span><button type="button" class="link-btn" data-act="open-file">Open in player</button></div>` : ''}
      <dl class="props">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
      ${locked ? '' : `<div><button type="button" class="btn" data-act="skip-toggle">${skipped ? 'Import this' : 'Don’t import'}</button></div>`}
    </section>`);
  } else if (sel.length > 1) {
    const clips = sel.map((id) => S.byId[id]);
    const vids = clips.filter((c) => c.kind === 'video');
    const allSkipped = clips.every((c) => S.skip.has(c.id));
    const types = new Set(vids.map((c) => S.cat[c.id]));
    const size = clips.reduce((a, c) => a + c.size, 0);
    parts.push(`<section><h2>${plural(clips.length, 'item')} selected</h2>
      <p class="note">${fmtBytes(size)}${vids.length && vids.length < clips.length ? ` · ${plural(vids.length, 'video')}` : ''}</p>
      ${vids.length && !locked ? `<div class="stack"><span class="tiny">Type</span>${segHtml('Type for selected clips', VIDEO_TYPES, types.size === 1 ? [...types][0] : '', null)}</div>` : ''}
      ${locked ? '' : `<div><button type="button" class="btn" data-act="skip-many">${allSkipped ? 'Import these' : 'Don’t import these'}</button></div>`}
      ${locked ? '' : '<p class="note">Shortcuts: 1 B-Roll · 2 Interview · 3 Drone · Delete to skip.</p>'}
    </section>`);
  } else if (S.clips.length) {
    const files = importFiles();
    const vids = files.filter((f) => S.byId[f.id].kind === 'video').length;
    const photos = files.length - vids;
    const size = files.reduce((a, f) => a + S.byId[f.id].size, 0);
    const first = files.map((f) => S.names[f.id]).find(Boolean);
    parts.push(`<section><h2>This import</h2>
      <dl class="props">
        <dt>Project</dt><dd>${esc(S.project || 'Not named yet')}</dd>
        <dt>Videos</dt><dd>${vids}</dd>
        <dt>Photos</dt><dd>${photos}</dd>
        <dt>Total</dt><dd>${fmtBytes(size)}</dd>
        ${first ? `<dt>Names</dt><dd>${esc(first.new_name)}, …</dd>` : ''}
        <dt>Saves to</dt><dd>${S.dests.length ? S.dests.map((d) => esc(`${d.name} › ${d.sub === 'Whole drive' ? '' : d.sub + '/'}${S.project || 'Project'}`)).join('<br>') : 'No destination yet'}</dd>
      </dl>
      ${S.phase === 'setup' ? '<p class="note">Click a clip to see its details. Shift-click or ⌘-click to select several and change their type.</p>' : ''}
    </section>`);
  } else {
    parts.push(`<section><h2>Getting started</h2><p class="note">1. Insert a card or choose a folder.<br>2. Check each clip’s type.<br>3. Add where it should be copied.<br>4. Start the import.</p></section>`);
  }

  parts.push(`<section><div class="head-row"><h2>Proxies</h2><button type="button" class="link-btn" data-act="open-settings">Change…</button></div>
    <p class="note">${S.proxy.enabled ? `${esc(FMT_LABEL[S.proxy.format])}, ${esc(RES_LABEL[S.proxy.resolution])}, made for every video after copying.` : 'Off. No proxies will be made.'}
    ${S.duplicates === 'overwrite' ? ' Clips already in the project are replaced.' : ' Clips already in the project are skipped.'}</p></section>`);
  el.innerHTML = parts.join('');
  wireInspector(el, sel);
}

function wireInspector(el, sel) {
  const os = el.querySelector('[data-act="open-settings"]');
  if (os) os.onclick = openSettings;
  const pv = el.querySelector('[data-skim]');
  if (pv) wireSkim(pv, pv.dataset.skim);
  const of = el.querySelector('[data-act="open-file"]');
  if (of) of.onclick = () => call('open_file', sel[0]);
  el.querySelectorAll('[data-seg]').forEach((b) => (b.onclick = () => {
    const name = b.dataset.seg, v = b.dataset.val;
    if (name === 'Proxy format') { S.proxy.format = v; saveSettings({ proxy: S.proxy }); schedulePreview(); }
    else if (name === 'Proxy size') { S.proxy.resolution = v; saveSettings({ proxy: S.proxy }); }
    else if (name === 'If a clip is already there') { S.duplicates = v; saveSettings({ duplicates: v }); }
    else if (name === 'Type for selected clips') { setType(sel, v); return; }
    renderInspector(); renderFooter();
  }));
  const t = el.querySelector('[data-act="proxy-toggle"]');
  if (t) t.onclick = () => { S.proxy.enabled = !S.proxy.enabled; saveSettings({ proxy: S.proxy }); renderInspector(); renderFooter(); };
  const sk = el.querySelector('[data-act="skip-toggle"]');
  if (sk) sk.onclick = () => setSkip(sel, !S.skip.has(sel[0]));
  const sm = el.querySelector('[data-act="skip-many"]');
  if (sm) sm.onclick = () => setSkip(sel, !sel.every((id) => S.skip.has(id)));
}

// ---------------------------------------------------------------------------
// Skimming: move the pointer across the preview to scrub through a clip
// ---------------------------------------------------------------------------

function isSkimming() {
  const h = document.querySelector('#inspector .skim-head');
  return !!(h && !h.hidden);
}

function skimHint(id) {
  const st = S.strips[id];
  if (!st || st.loaded < 2) return 'Getting frames…';
  if (st.loaded < st.n) return `Move across the picture to skim · ${st.loaded} of ${st.n} frames`;
  return 'Move across the picture to skim';
}

async function ensureStrip(id) {
  if (S.strips[id]) return;
  S.strips[id] = { n: 30, duration: (S.meta[id] || {}).duration || 0, frames: [], loaded: 0, pending: true };
  const r = await call('filmstrip', id);
  if (!r || !r.ok) { delete S.strips[id]; return; }
  Object.assign(S.strips[id], { n: r.count, duration: r.duration, pending: false });
}

function nearestFrame(st, idx) {
  for (let d = 0; d < st.n; d++) {
    if (st.frames[idx - d]) return st.frames[idx - d];
    if (st.frames[idx + d]) return st.frames[idx + d];
  }
  return null;
}

function wireSkim(pv, id) {
  ensureStrip(id);
  const head = pv.querySelector('.skim-head');
  const badge = pv.querySelector('[data-skim-badge]');
  let pos = null;          // 0..1 while skimming

  const show = (frac) => {
    const st = S.strips[id];
    pos = Math.max(0, Math.min(1, frac));
    const dur = (st && st.duration) || (S.meta[id] || {}).duration || 0;
    head.hidden = false;
    head.style.left = `${pos * 100}%`;
    if (badge && dur) badge.textContent = `${fmtDur(pos * dur)} / ${fmtDur(dur)}`;
    pv.setAttribute('aria-valuenow', Math.round(pos * dur));
    if (st) {
      const url = nearestFrame(st, Math.round(pos * (st.n - 1)));
      if (url) pv.style.backgroundImage = `url('${url}')`;
    }
  };
  const reset = () => {
    pos = null;
    head.hidden = true;
    if (S.thumbs[id]) pv.style.backgroundImage = `url('${S.thumbs[id]}')`;
    const dur = (S.meta[id] || {}).duration;
    if (badge && dur) badge.textContent = fmtDur(dur);
  };
  const fracAt = (e) => { const r = pv.getBoundingClientRect(); return (e.clientX - r.left) / r.width; };

  pv.addEventListener('pointermove', (e) => show(fracAt(e)));
  pv.addEventListener('pointerdown', (e) => { pv.setPointerCapture(e.pointerId); show(fracAt(e)); });
  pv.addEventListener('pointerleave', () => { if (document.activeElement !== pv) reset(); });
  pv.addEventListener('blur', reset);
  pv.addEventListener('keydown', (e) => {
    const st = S.strips[id];
    const step = 1 / Math.max(1, ((st && st.n) || 30) - 1);
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault(); e.stopPropagation();
      show((pos ?? 0) + (e.key === 'ArrowRight' ? step : -step));
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault(); show(e.key === 'Home' ? 0 : 1);
    }
  });
  pv._skimShow = () => { if (pos !== null) show(pos); };
}

function onStripFrame(ev) {
  const st = S.strips[ev.id];
  if (!st) return;
  fetch(ev.data).then((r) => r.blob()).then((blob) => {
    if (S.strips[ev.id] !== st) return;
    if (!st.frames[ev.i]) st.loaded += 1;
    st.frames[ev.i] = URL.createObjectURL(blob);
    const pv = document.querySelector(`#inspector [data-skim="${ev.id}"]`);
    if (pv) {
      const hint = document.querySelector('#inspector [data-skim-hint]');
      if (hint) hint.textContent = skimHint(ev.id);
      if (pv._skimShow) pv._skimShow();
    }
  }).catch(() => {});
}

// ---------------------------------------------------------------------------
// Footer
// ---------------------------------------------------------------------------

function renderFooter() {
  const f = $('footer');
  if (S.view === 'batch') return renderBatchFooter(f);

  if (S.phase === 'running' || S.phase === 'stopping') {
    const r = S.run;
    const pct = r.totalBytes ? (100 * r.bytesDone) / r.totalBytes : 0;
    const elapsed = (Date.now() - r.t0) / 1000;
    const rate = r.bytesDone / Math.max(1, elapsed);
    const left = r.filesDone < r.totalFiles && elapsed > 3 && rate > 0 ? fmtLeft((r.totalBytes - r.bytesDone) / rate) : '';
    const copyLine = r.filesDone >= r.totalFiles ? `Copied ${r.totalFiles}` : `Copying ${Math.min(r.filesDone + 1, r.totalFiles)} of ${r.totalFiles}`;
    let proxyBlock = '';
    if (r.proxy) {
      const cur = r.proxyCurrent ? (r.status[r.proxyCurrent] || {}).frac || 0 : 0;
      const ppct = r.proxyTotal ? (100 * (r.proxyDone + cur)) / r.proxyTotal : 0;
      proxyBlock = `<div class="prog"><div class="top"><b>Proxies ${r.proxyDone} of ${r.proxyTotal}</b><span>${esc(FMT_LABEL[r.proxyFormat] || r.proxyFormat)} · ${esc(RES_LABEL[r.proxyRes] || r.proxyRes)}${r.filesDone < r.totalFiles ? ' · after copying' : ''}</span></div>
        <div class="bar green"><i style="width:${ppct}%"></i></div></div>`;
    }
    f.innerHTML = `<div class="prog"><div class="top"><b>${copyLine}</b><span>${fmtBytes(r.bytesDone)} of ${fmtBytes(r.totalBytes)}${left ? ' · ' + left : ''}</span></div>
        <div class="bar"><i style="width:${pct}%"></i></div></div>
      ${proxyBlock}
      <button type="button" class="btn" id="stopBtn" ${S.phase === 'stopping' ? 'disabled' : ''}>${S.phase === 'stopping' ? 'Stopping…' : 'Stop'}</button>`;
    $('stopBtn').onclick = stopImport;
    return;
  }

  if (S.phase === 'done' && S.run) {
    const r = S.run, res = r.result || {};
    const problems = r.errors.length;
    const bits = [];
    if (r.proxy) bits.push(plural(res.proxies_done || 0, 'proxy', 'proxies'));
    if (res.skipped) bits.push(`${res.skipped} already there`);
    bits.push(problems ? plural(problems, 'problem') : 'no problems');
    if (res.elapsed_seconds) bits.push(fmtDur(res.elapsed_seconds));
    const head = r.cancelled ? 'Import stopped'
      : (!res.copied && res.skipped) ? 'Everything was already imported'
      : `Imported ${plural(res.copied || 0, 'file')}`;
    const canEject = S.source && S.source.is_card;
    f.innerHTML = `<div class="summary"><div class="line1">${esc(head)}${r.cancelled || (!res.copied && res.skipped) ? '' : ` into ${esc(r.project)}`}</div><div class="line2">${esc(bits.join(' · '))}</div></div>
      <div class="buttons">
        ${problems ? '<button type="button" class="btn danger" id="problemsBtn">Show problems</button>' : ''}
        ${r.projectDirs && r.projectDirs.length ? '<button type="button" class="btn" id="finderBtn">Show in Finder</button>' : ''}
        ${canEject ? '<button type="button" class="btn" id="ejectBtn">Eject card</button>' : ''}
        <button type="button" class="btn primary" id="againBtn">Done</button>
      </div>`;
    if (problems) $('problemsBtn').onclick = () => modal(plural(problems, 'problem'), r.errors, true);
    if ($('finderBtn')) $('finderBtn').onclick = () => call('reveal', r.projectDirs[0]);
    if (canEject) $('ejectBtn').onclick = ejectCard;
    $('againBtn').onclick = finishImport;
    return;
  }

  if (S.screen === 'setup') {
    const problems = setupReady();
    const line1 = S.source && S.source.clips ? `${S.source.name} · ${sourceSummary()}` : 'No card chosen yet';
    const line2 = problems.length ? `Next: ${problems[0].toLowerCase()}` : `Into ${S.project.trim()} on ${S.dests.filter((d) => d.available).map((d) => d.name).join(' and ')}`;
    f.innerHTML = `<div class="summary"><div class="line1">${esc(line1)}</div><div class="line2">${esc(line2)}</div></div>
      <button type="button" class="btn primary" id="continueBtn" ${problems.length ? 'disabled' : ''}>Continue</button>`;
    $('continueBtn').onclick = () => setScreen('review');
    return;
  }

  const files = importFiles();
  const size = files.reduce((a, x) => a + S.byId[x.id].size, 0);
  const proxyText = S.proxy.enabled ? `Proxies: ${FMT_LABEL[S.proxy.format]}, ${RES_LABEL[S.proxy.resolution]}` : 'No proxies';
  const line1 = S.clips.length
    ? `${plural(files.length, 'file')} · ${fmtBytes(size)} → ${S.dests.length ? plural(S.dests.length, 'destination') : 'no destination yet'}`
    : 'Nothing to import yet';
  const line2 = S.clips.length ? `${S.project ? `Into ${S.project}` : 'Name the project to start'} · ${proxyText}` : 'Choose a card or folder on the left.';
  const needDest = S.clips.length && !S.dests.length;
  f.innerHTML = `<div class="summary"><div class="line1">${esc(line1)}</div><div class="line2">${esc(line2)}</div></div>
    <div class="buttons"><button type="button" class="btn" id="backBtn">Back</button>
    <button type="button" class="btn primary" id="startBtn" ${files.length && !S.scanning && !needDest ? '' : 'disabled'}>Start import</button></div>`;
  $('startBtn').onclick = startImport;
  $('backBtn').onclick = () => setScreen('setup');
}

// ---------------------------------------------------------------------------
// Import run
// ---------------------------------------------------------------------------

async function startImport() {
  if (!S.project.trim()) {
    $('project').classList.add('invalid'); $('project').focus();
    toast('Name the project first');
    return;
  }
  const payload = { project: S.project, files: importFiles(), sort: S.sort, duplicates: S.duplicates, proxy: S.proxy };
  const r = await call('start_import', payload);
  if (!r) return;
  if (!r.ok) { modal('Can’t start the import yet', r.error); return; }
  S.project = r.project; $('project').value = r.project; sizeProjectField();
  const vids = payload.files.filter((x) => S.byId[x.id].kind === 'video').length;
  S.run = {
    t0: Date.now(), project: r.project, totalBytes: r.total_bytes, bytesDone: 0, filesDone: 0, totalFiles: payload.files.length,
    proxy: !!S.proxy.enabled && vids > 0, proxyFormat: S.proxy.format, proxyRes: S.proxy.resolution,
    proxyDone: 0, proxyTotal: S.proxy.enabled ? vids : 0, proxyCurrent: null,
    status: {}, errors: [], warnings: [], result: null, projectDirs: [], cancelled: false,
  };
  S.phase = 'running';
  S.sel.clear();
  renderAll();
}

function stopImport() {
  S.phase = 'stopping';
  call('stop_import');
  renderFooter(); renderToolbar();
}

function finishImport() {
  S.phase = 'setup';
  S.run = null;
  S.screen = 'setup';
  if (S.source && S.source.is_card && !S.cards.some((c) => S.source.source.startsWith(c.path))) {
    S.source = null; S.clips = [];
  }
  renderAll();
  if (S.clips.length) schedulePreview();
}

async function ejectCard() {
  const r = await call('eject', S.source.source);
  if (!r) return;
  if (!r.ok) { modal('Couldn’t eject the card', r.error); return; }
  toast(`${r.name} can be removed`);
  S.cards = S.cards.filter((c) => !S.source.source.startsWith(c.path));
  S.source = null; S.clips = []; S.phase = 'setup'; S.run = null; S.screen = 'setup';
  renderAll();
}

// ---------------------------------------------------------------------------
// Events from Python
// ---------------------------------------------------------------------------

let polling = false;
async function pollEvents() {
  if (polling || !API) return;
  polling = true;
  try {
    const evs = (await API.poll()) || [];
    let footer = false, side = false;
    for (const ev of evs) {
      const r = handleEvent(ev);
      if (r === 'footer') footer = true;
      if (r === 'side') { footer = true; side = true; }
    }
    if (footer) renderFooter();
    if (side && S.view === 'import') renderSidebar();
    else if (footer && S.view === 'import' && S.run) updateDestBars();
  } catch (e) { console.error(e); }
  polling = false;
}

function updateDestBars() {
  const pct = S.run && S.run.totalBytes ? Math.min(100, (100 * S.run.bytesDone) / S.run.totalBytes) : 0;
  $('dests').querySelectorAll('.mini-bar i').forEach((i) => (i.style.width = (S.phase === 'done' ? 100 : pct) + '%'));
}

function idFor(ev) { return ev.source ? S.idByPath[ev.source] : null; }

function handleEvent(ev) {
  const t = ev.type;
  const r = S.run;
  switch (t) {
    case 'thumb':
      fetch(ev.data).then((res) => res.blob()).then((blob) => {
        if (!S.byId[ev.id]) return;
        S.thumbs[ev.id] = URL.createObjectURL(blob);
        updateRow(ev.id);
        if (S.sel.has(ev.id) && S.sel.size === 1 && !isSkimming()) renderInspector();
      }).catch(() => {});
      return;
    case 'meta':
      S.meta[ev.id] = ev; updateRow(ev.id);
      if (S.strips[ev.id] && !S.strips[ev.id].duration) S.strips[ev.id].duration = ev.duration;
      if (S.sel.has(ev.id) && S.sel.size === 1 && !isSkimming()) renderInspector();
      return;
    case 'update': S.update = ev; renderToolbar(); return;
    case 'strip': onStripFrame(ev); return;
    case 'open_settings': openSettings(); return;
  }
  if (t.startsWith('batch_')) return handleBatchEvent(ev);
  if (!r) return;
  const id = idFor(ev);
  const st = id ? (r.status[id] = r.status[id] || {}) : null;
  switch (t) {
    case 'copy_start': st.copy = 'copying'; updateRow(id); return 'footer';
    case 'copy_dest_error': r.errors.push(`${S.byId[id] ? S.byId[id].name : baseName(ev.source)}: ${ev.error}`); return;
    case 'copy_file_done':
      st.copy = ev.ok ? (ev.skipped ? 'already' : 'copied') : 'failed';
      r.bytesDone += ev.bytes || 0; r.filesDone += 1; updateRow(id); return 'footer';
    case 'proxy_start': st.proxy = 'making'; st.frac = 0; r.proxyCurrent = id; updateRow(id); return 'footer';
    case 'proxy_progress': if (st && st.proxy === 'making') { st.frac = ev.fraction; updateRow(id); } return 'footer';
    case 'proxy_error': r.errors.push(`Proxy for ${S.byId[id] ? S.byId[id].name : ev.source_name}: ${ev.error}`); return;
    case 'proxy_file_done':
      st.proxy = ev.ok ? 'ready' : 'failed'; st.frac = 1; r.proxyDone += 1; r.proxyCurrent = null; updateRow(id); return 'footer';
    case 'preflight_warning': case 'structure_warning': r.warnings.push(ev.error || ev.message); return;
    case 'preflight_error': case 'structure_error': case 'fatal_error': r.errors.push(ev.error); return;
    case 'import_done':
      r.result = { copied: ev.copied, skipped: ev.skipped, errors: ev.errors, proxies_done: ev.proxies_done, elapsed_seconds: ev.elapsed_seconds };
      r.projectDirs = ev.project_dirs || [];
      for (const m of ev.error_messages || []) if (!r.errors.some((x) => m.includes(x) || x.includes(m))) r.errors.push(m);
      S.phase = 'done'; r.bytesDone = r.totalBytes;
      renderAll();
      if (r.warnings.length) toast(r.warnings[0]);
      notify(r.errors.length ? `Import finished with ${plural(r.errors.length, 'problem')}` : `Import finished: ${plural(ev.copied || 0, 'file')}`);
      return;
    case 'import_cancelled':
      r.cancelled = true; r.result = r.result || { copied: r.filesDone };
      S.phase = 'done';
      renderAll();
      return;
  }
}

function notify(text) {
  try { if (window.Notification && Notification.permission === 'granted') new Notification('EazySD', { body: text }); } catch (e) { /* not available */ }
}

// ---------------------------------------------------------------------------
// Batch proxies
// ---------------------------------------------------------------------------

function renderBatch() {
  const B = S.batch;
  const locked = B.phase === 'running' || B.phase === 'stopping';
  $('batchSource').innerHTML = (B.source
    ? `<button type="button" class="item on" data-bsrc ${locked ? 'disabled' : ''} title="${esc(B.source)}">${ICON.folder}<span class="grow"><span class="title">${esc(baseName(B.source))}</span><span class="sub">${esc(B.source)}</span></span></button>`
    : '') + `<button type="button" class="item" data-bsrc ${locked ? 'disabled' : ''}>${ICON.folder}<span class="grow"><span class="title" style="font-weight:400">${B.source ? 'Choose another folder…' : 'Choose a folder…'}</span></span></button>`;
  $('batchSource').querySelectorAll('[data-bsrc]').forEach((b) => (b.onclick = async () => {
    const p = await call('choose_folder', B.source); if (p) { B.source = p; B.phase = 'setup'; B.files = []; B.status = {}; B.errors = []; renderBatch(); renderFooter(); }
  }));
  $('batchOutput').innerHTML = B.output
    ? `<div class="item on" title="${esc(B.output)}">${ICON.folder}<span class="grow"><span class="title">${esc(baseName(B.output))}</span><span class="sub">${esc(B.output)}</span></span>${locked ? '' : `<button type="button" class="remove" data-bclear aria-label="Use the default folder">${ICON.x}</button>`}</div>`
    : `<div class="item">${ICON.folder}<span class="grow"><span class="title" style="font-weight:400">A “Proxies” folder</span><span class="sub">inside the folder above</span></span></div>`;
  $('batchOutput').insertAdjacentHTML('beforeend', locked ? '' : `<button type="button" class="link-btn" data-bout>${B.output ? 'Change…' : 'Choose a different folder…'}</button>`);
  const bo = $('batchOutput').querySelector('[data-bout]');
  if (bo) bo.onclick = async () => { const p = await call('choose_folder', B.output || B.source); if (p) { B.output = p; renderBatch(); } };
  const bc = $('batchOutput').querySelector('[data-bclear]');
  if (bc) bc.onclick = () => { B.output = ''; renderBatch(); };
  $('batchRecurse').setAttribute('aria-checked', B.recurse);
  $('batchRecurse').disabled = locked;

  $('batchSub').textContent = B.files.length ? plural(B.files.length, 'clip') : '';
  $('batchRows').innerHTML = B.files.map((f) => {
    const s = B.status[f.source] || {};
    let st = '<span class="st muted">Waiting</span>';
    if (s.state === 'making') st = `<span class="st orange">Making proxy ${Math.round((s.frac || 0) * 100)}%</span><div class="bar orange"><i style="width:${(s.frac || 0) * 100}%"></i></div>`;
    else if (s.state === 'done') st = '<span class="st green">Proxy ready</span>';
    else if (s.state === 'error') st = `<span class="st red" title="${esc(s.error)}">Failed</span>`;
    else if (B.phase === 'done') st = '<span class="st muted">Not made</span>';
    const dir = f.rel.includes('/') ? f.rel.split('/').slice(0, -1).join('/') : '—';
    return `<div class="row grid batch-grid" data-bfile="${esc(f.source)}"><div class="name">${esc(f.name)}</div><div class="renamed">${esc(dir)}</div><div class="renamed">${esc(s.proxy ? baseName(s.proxy) : '')}</div><div class="status">${st}</div></div>`;
  }).join('');
  const empty = $('batchEmpty');
  empty.hidden = B.files.length > 0;
  if (!B.files.length) {
    empty.innerHTML = B.phase === 'running'
      ? `<div class="spinner" aria-hidden="true"></div><h3>Looking for clips…</h3>`
      : B.phase === 'done' ? `${ICON.bigFolder}<h3>No clips found</h3><p>That folder has no video files${B.recurse ? '' : ' at the top level. Try including subfolders'}.</p>`
      : `${ICON.bigFolder}<h3>Make proxies for footage that’s already copied</h3><p>Choose a folder of clips. Existing proxies are never treated as clips, and subfolders are kept in the same layout.</p><button type="button" class="btn" id="batchChoose">Choose a folder…</button>`;
    const bch = $('batchChoose');
    if (bch) bch.onclick = async () => { const p = await call('choose_folder'); if (p) { B.source = p; renderBatch(); renderFooter(); } };
  }

  $('batchInspector').innerHTML = `<section class="${locked ? 'locked' : ''}"><h2>Proxies</h2>
      ${segHtml('Batch format', S.formats, B.format, FMT_LABEL)}
      ${segHtml('Batch size', S.resolutions, B.resolution, RES_LABEL)}
      <p class="note">${esc(FMT_NOTE[B.format] || '')} Existing proxies that still match their clip are kept; broken ones are rebuilt.</p></section>`;
  $('batchInspector').querySelectorAll('[data-seg]').forEach((b) => (b.onclick = () => {
    if (b.dataset.seg === 'Batch format') B.format = b.dataset.val; else B.resolution = b.dataset.val;
    saveSettings({ batch: { format: B.format, resolution: B.resolution } }); renderBatch(); renderFooter();
  }));
  renderToolbar();
}

function renderBatchFooter(f) {
  const B = S.batch;
  if (B.phase === 'running' || B.phase === 'stopping') {
    const cur = B.current ? (B.status[B.current] || {}).frac || 0 : 0;
    const finished = B.done + B.errors.length;
    const pct = B.total ? (100 * (finished + cur)) / B.total : 0;
    f.innerHTML = `<div class="prog"><div class="top"><b>${B.total ? `Making proxy ${Math.min(finished + 1, B.total)} of ${B.total}` : 'Looking for clips…'}</b><span>${esc(FMT_LABEL[B.format])} · ${esc(RES_LABEL[B.resolution])}</span></div>
      <div class="bar green"><i style="width:${pct}%"></i></div></div>
      <button type="button" class="btn" id="bStop" ${B.phase === 'stopping' ? 'disabled' : ''}>${B.phase === 'stopping' ? 'Stopping…' : 'Stop'}</button>`;
    $('bStop').onclick = () => { B.phase = 'stopping'; call('stop_batch'); renderFooter(); };
    return;
  }
  if (B.phase === 'done') {
    f.innerHTML = `<div class="summary"><div class="line1">${B.cancelled ? 'Stopped' : `Made ${plural(B.done, 'proxy', 'proxies')}`}</div><div class="line2">${B.errors.length ? plural(B.errors.length, 'problem') : 'No problems'}${B.elapsed ? ' · ' + fmtDur(B.elapsed) : ''}</div></div>
      <div class="buttons">${B.errors.length ? '<button type="button" class="btn danger" id="bProblems">Show problems</button>' : ''}
      <button type="button" class="btn" id="bFinder">Show in Finder</button>
      <button type="button" class="btn primary" id="bAgain">Make proxies again</button></div>`;
    if (B.errors.length) $('bProblems').onclick = () => modal(plural(B.errors.length, 'problem'), B.errors, true);
    $('bFinder').onclick = () => call('reveal', B.output || (B.source + '/Proxies'));
    $('bAgain').onclick = startBatch;
    return;
  }
  f.innerHTML = `<div class="summary"><div class="line1">${B.source ? esc(baseName(B.source)) : 'No folder chosen'}</div><div class="line2">${esc(FMT_LABEL[B.format])} · ${esc(RES_LABEL[B.resolution])}${B.recurse ? ' · including subfolders' : ''}</div></div>
    <button type="button" class="btn primary" id="bStart" ${B.source ? '' : 'disabled'}>Make proxies</button>`;
  $('bStart').onclick = startBatch;
}

async function startBatch() {
  const B = S.batch;
  const r = await call('start_batch', { source: B.source, output: B.output, recurse: B.recurse, format: B.format, resolution: B.resolution });
  if (!r) return;
  if (!r.ok) { modal('Can’t make proxies yet', r.error); return; }
  Object.assign(B, { phase: 'running', files: [], status: {}, errors: [], done: 0, total: 0, current: null, cancelled: false, elapsed: 0 });
  renderBatch(); renderFooter();
}

function handleBatchEvent(ev) {
  const B = S.batch;
  switch (ev.type) {
    case 'batch_scan_done': B.files = ev.files || []; B.total = ev.total; renderBatch(); return 'footer';
    case 'batch_proxy_start': B.status[ev.source] = { state: 'making', frac: 0 }; B.current = ev.source; refreshBatchRow(ev.source); return 'footer';
    case 'batch_proxy_progress': if (B.status[ev.source] && B.status[ev.source].state === 'making') { B.status[ev.source].frac = ev.fraction; refreshBatchRow(ev.source); } return 'footer';
    case 'batch_proxy_done': B.status[ev.source] = { state: 'done', proxy: ev.proxy_path }; B.done += 1; B.current = null; refreshBatchRow(ev.source); return 'footer';
    case 'batch_proxy_error': B.status[ev.source] = { state: 'error', error: ev.error }; B.errors.push(`${ev.filename}: ${ev.error}`); B.current = null; refreshBatchRow(ev.source); return 'footer';
    case 'batch_fatal_error': B.errors.push(ev.error); return;
    case 'batch_done': B.phase = 'done'; B.elapsed = ev.elapsed; renderBatch(); renderFooter(); return;
    case 'batch_cancelled': B.phase = 'done'; B.cancelled = true; renderBatch(); renderFooter(); return;
  }
}

function refreshBatchRow(source) {
  if (S.view !== 'batch') return;
  // cheap enough: the list is plain rows
  renderBatch();
}

// ---------------------------------------------------------------------------
// Settings (menu bar › Settings › Proxy Settings…, or ⌘,)
// ---------------------------------------------------------------------------

function openSettings() {
  const locked = S.phase === 'running' || S.phase === 'stopping';
  const render = () => {
    const p = S.proxy;
    $('modalTitle').textContent = 'Settings';
    $('modalBody').innerHTML = `<div class="settings ${locked ? 'locked' : ''}">
      ${locked ? '<p class="note">These can be changed when the import has finished.</p>' : ''}
      <section>
        <div class="head-row"><h3>Make proxies when importing</h3>
          <button type="button" class="switch" role="switch" aria-checked="${p.enabled}" aria-label="Make proxies when importing" data-set="toggle"><span></span></button></div>
        ${p.enabled ? `<div class="stack"><span class="tiny">Format</span>${segHtml('Proxy format', S.formats, p.format, FMT_LABEL)}
          <span class="tiny">Size</span>${segHtml('Proxy size', S.resolutions, p.resolution, RES_LABEL)}</div>
          <p class="note">${esc(FMT_NOTE[p.format] || '')} Saved in 03_Video/Proxies, one folder per clip type, and checked against each clip before they’re kept.</p>` : '<p class="note">Imports will copy footage only. You can make proxies later from Batch Proxies.</p>'}
      </section>
      <section>
        <h3>If a clip is already in the project</h3>
        ${segHtml('If a clip is already there', ['skip', 'overwrite'], S.duplicates, { skip: 'Skip it', overwrite: 'Replace it' })}
      </section>
      <p class="note">Saved as your standard for every import.</p>
    </div>`;
    $('modalBody').querySelectorAll('[data-seg]').forEach((b) => (b.onclick = () => {
      if (locked) return;
      const v = b.dataset.val;
      if (b.dataset.seg === 'Proxy format') { S.proxy.format = v; schedulePreview(); }
      else if (b.dataset.seg === 'Proxy size') S.proxy.resolution = v;
      else { S.duplicates = v; saveSettings({ duplicates: v }); }
      saveSettings({ proxy: S.proxy, duplicates: S.duplicates });
      render(); afterSettings();
    }));
    const t = $('modalBody').querySelector('[data-set="toggle"]');
    if (t) t.onclick = () => { if (locked) return; S.proxy.enabled = !S.proxy.enabled; saveSettings({ proxy: S.proxy }); render(); afterSettings(); };
  };
  render();
  $('modalButtons').innerHTML = '<button type="button" class="btn primary" id="modalOk">Done</button>';
  $('modalOk').onclick = closeModal;
  $('modal').hidden = false;
  $('modal').querySelector('.sheet').classList.add('wide');
}
function afterSettings() { if (S.view === 'import' && S.screen === 'review') renderInspector(); renderFooter(); }

// ---------------------------------------------------------------------------
// Modal + toast
// ---------------------------------------------------------------------------

function modal(title, body, asList) {
  $('modalTitle').textContent = title;
  $('modalBody').innerHTML = asList && Array.isArray(body)
    ? `<ul>${body.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`
    : esc(body);
  $('modalButtons').innerHTML = '<button type="button" class="btn primary" id="modalOk">OK</button>';
  $('modalOk').onclick = closeModal;
  $('modal').hidden = false;
  $('modalOk').focus();
}
function closeModal() { $('modal').hidden = true; $('modal').querySelector('.sheet').classList.remove('wide'); }

let toastTimer = null;
function toast(text, actionLabel, action) {
  const t = $('toast');
  t.textContent = text;
  if (actionLabel) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'act'; b.textContent = actionLabel;
    b.onclick = () => { t.hidden = true; action(); };
    t.appendChild(b);
  }
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), actionLabel ? 8000 : 3200);
}
