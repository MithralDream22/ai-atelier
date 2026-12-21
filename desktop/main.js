// AI Atelier — desktop app (Electron).
// Starts the Python library server that ships inside the app, shows its interface in an own window
// (own icon, own task bar entry) and keeps the two together: the server stops when the window
// closes, and comes back by itself if it ever stops unexpectedly or the computer wakes from sleep.

const { app, BrowserWindow, shell, ipcMain, powerMonitor, Menu, dialog } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const http = require('node:http');

const APP_NAME = 'AI Atelier';
app.setName(APP_NAME);
if (!app.requestSingleInstanceLock()) { app.quit(); process.exit(0); }

const ROOT = path.join(__dirname, '..');
const RES = app.isPackaged ? process.resourcesPath : ROOT;
const ICON = path.join(app.isPackaged ? path.join(RES, 'app') : ROOT, 'static', 'icon-256.png');

// ------------------------------------------------------------------ log
const logFile = () => path.join(app.getPath('userData'), 'atelier-desktop.log');
function log(...parts) {
  try {
    const f = logFile();
    try { if (fs.statSync(f).size > 1_000_000) fs.renameSync(f, f + '.old'); } catch { /* none yet */ }
    fs.appendFileSync(f, `[${new Date().toISOString()}] ${parts.join(' ')}\n`);
  } catch { /* ignore */ }
}

// ------------------------------------------------------------------ the Python server
function pythonCommand() {
  if (process.env.ATELIER_PYTHON) return process.env.ATELIER_PYTHON;
  if (app.isPackaged) {
    return process.platform === 'win32' ? path.join(RES, 'python', 'python.exe') : path.join(RES, 'python', 'bin', 'python3');
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}
const scriptPath = () => path.join(app.isPackaged ? path.join(RES, 'app') : ROOT, 'run_atelier.py');

let server = null;          // { proc, url }
let serverUrl = null;
let quitting = false;
let restarts = [];

function startServer() {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, PYTHONNOUSERSITE: '1', PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' };
    delete env.PYTHONHOME; delete env.PYTHONPATH;
    if (process.env.APPIMAGE) env.ATELIER_LAUNCHER = process.env.APPIMAGE;   // menu entry starts this AppImage
    else if (app.isPackaged) env.ATELIER_LAUNCHER = process.execPath;
    const args = ['-s', scriptPath(), '--shell', 'electron', '--browser', 'none', ...extraArgs()];
    log('starting server:', pythonCommand(), args.join(' '));
    const proc = spawn(pythonCommand(), args, { env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    let settled = false, out = '';
    const done = (fn, v) => { if (!settled) { settled = true; fn(v); } };
    let external = false;
    const onLine = (line) => {
      const ext = line.match(/already running: (http\S+)/);      // a server started earlier (same version) is used
      if (ext) external = true;
      const m = line.match(/^ATELIER_READY (\S+)/) || ext;
      if (m) { serverUrl = m[1]; done(resolve, serverUrl); }
    };
    proc.stdout.setEncoding('utf8');
    proc.stdout.on('data', (d) => {
      out += d;
      let i;
      while ((i = out.indexOf('\n')) >= 0) { const line = out.slice(0, i).trim(); out = out.slice(i + 1); if (line) { log('server:', line); onLine(line); } }
    });
    proc.stderr.setEncoding('utf8');
    proc.stderr.on('data', (d) => log('server!', d.trimEnd()));
    proc.on('error', (e) => { log('server failed to start:', e.message); done(reject, e); });
    proc.on('exit', (code, sig) => {
      log('server exited', code, sig || '');
      if (server?.proc === proc) server = null;
      done(reject, new Error(`The library server stopped (exit ${code})`));
      if (external) return;      // it only pointed us at the running server and ended
      if (!quitting) onServerGone(code);
    });
    server = { proc };
    setTimeout(() => done(reject, new Error('The library server did not start within 60 seconds')), 60_000);
  });
}
// command-line options meant for the library server (see README → Command-line options)
const PASS = new Set(['--gimp', '--add', '--port', '--data-dir', '--thumb-size', '--workers', '--watch']);
const PASS_FLAGS = new Set(['--no-desktop-entry']);
function extraArgs() {
  const a = [];
  const argv = process.argv.slice(app.isPackaged ? 1 : 2);
  for (let i = 0; i < argv.length; i++) {
    const [k, v] = argv[i].split(/=(.*)/s);
    if (PASS_FLAGS.has(k)) a.push(k);
    else if (PASS.has(k)) { const val = v ?? argv[++i]; if (val != null) a.push(k, val); }
  }
  if (process.env.ATELIER_DATA && !a.includes('--data-dir')) a.push('--data-dir', process.env.ATELIER_DATA);
  return a;
}

function stopServer() {
  const s = server;
  server = null;
  if (!s?.proc || s.proc.exitCode !== null) return;
  try { s.proc.stdin.end(); } catch { /* gone */ }          // the server quits cleanly when stdin closes
  setTimeout(() => { try { if (s.proc.exitCode === null) s.proc.kill(); } catch { /* gone */ } }, 4000);
}

/** The page's Quit button stops the server with exit code 0: then the app quits too. Anything else
 *  is unexpected: start the server again (a few times) and reload the window. */
async function onServerGone(code) {
  if (code === 0) { quitting = true; app.quit(); return; }
  const now = Date.now();
  restarts = restarts.filter((t) => now - t < 60_000);
  if (restarts.length >= 3) {
    dialog.showErrorBox(APP_NAME, `The library server keeps stopping. Details are in\n${logFile()}`);
    quitting = true; app.quit(); return;
  }
  restarts.push(now);
  await ensureServer('restart after exit ' + code);
}

function ping(url, ms = 3000) {
  return new Promise((resolve) => {
    const req = http.get(new URL('api/state', url), { timeout: ms }, (res) => { res.resume(); resolve(res.statusCode === 200); });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

let ensuring = null;
/** Make sure a server answers; start one if needed, then (re)load the window. */
function ensureServer(why) {
  if (ensuring) return ensuring;
  ensuring = (async () => {
    try {
      if (serverUrl && await ping(serverUrl)) return serverUrl;
      log('starting server:', why);
      showLoading(why === 'startup' ? 'Starting…' : 'Reconnecting…');
      const url = await startServer();
      if (win && !win.isDestroyed()) win.loadURL(url);
      return url;
    } catch (e) {
      log('server start failed:', e.message);
      showLoading('The library server could not start.', e.message + `\n\nDetails: ${logFile()}`);
      throw e;
    } finally { ensuring = null; }
  })();
  return ensuring;
}

// ------------------------------------------------------------------ window
let win = null;
const stateFile = () => path.join(app.getPath('userData'), 'window-state.json');
function loadState() { try { return JSON.parse(fs.readFileSync(stateFile(), 'utf8')); } catch { return { width: 1500, height: 940 }; } }
function saveState() {
  try { fs.writeFileSync(stateFile(), JSON.stringify({ ...win.getNormalBounds(), maximized: win.isMaximized() })); } catch { /* ignore */ }
}

function loadingHtml(title, detail = '') {
  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]);
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(`<!doctype html><html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#15161a;color:#d8d8de;font:15px system-ui,sans-serif">
<div style="text-align:center;max-width:560px"><div style="font-size:42px">🖼️</div><h2 style="font-weight:600">${esc(APP_NAME)}</h2><div>${esc(title)}</div>
<pre style="white-space:pre-wrap;color:#9a9aa6;font-size:12px">${esc(detail)}</pre></div></body></html>`);
}
function showLoading(title, detail) { if (win && !win.isDestroyed()) win.loadURL(loadingHtml(title, detail)); }

function createWindow() {
  const st = loadState();
  win = new BrowserWindow({
    x: st.x, y: st.y, width: st.width || 1500, height: st.height || 940, minWidth: 800, minHeight: 520,
    title: APP_NAME, icon: ICON, backgroundColor: '#15161a', autoHideMenuBar: true, show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true, spellcheck: false },
  });
  if (st.maximized) win.maximize();
  win.once('ready-to-show', () => win.show());
  win.on('close', saveState);
  win.on('closed', () => { win = null; });
  win.loadURL(loadingHtml('Starting…'));

  // links leave the app; only the library server's own pages stay inside
  const inside = (u) => { try { return serverUrl && new URL(u).origin === new URL(serverUrl).origin; } catch { return false; } };
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/.test(url) && !inside(url)) shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!inside(url) && !url.startsWith('data:')) { e.preventDefault(); if (/^https?:/.test(url)) shell.openExternal(url); } });
  win.webContents.on('render-process-gone', (_e, d) => { log('window crashed:', d.reason); if (d.reason !== 'clean-exit' && serverUrl) setTimeout(() => win?.loadURL(serverUrl), 500); });
  // the page lost the server (e.g. after sleep): it reports that and we bring the server back
  win.webContents.on('did-fail-load', (_e, code, desc, url) => { if (inside(url)) { log('load failed', code, desc); ensureServer('load failed').catch(() => {}); } });
}

Menu.setApplicationMenu(Menu.buildFromTemplate([
  { label: 'File', submenu: [{ label: 'Open log', click: () => shell.showItemInFolder(logFile()) }, { type: 'separator' }, { role: 'quit' }] },
  { label: 'View', submenu: [{ role: 'reload' }, { role: 'forceReload' }, { role: 'toggleDevTools' }, { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
]));

ipcMain.handle('quit', () => { quitting = true; app.quit(); });
ipcMain.handle('server-lost', () => ensureServer('page lost the server').then(() => true).catch(() => false));

app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
app.on('before-quit', () => { quitting = true; stopServer(); });
app.on('window-all-closed', () => app.quit());

app.whenReady().then(() => {
  log('start', app.getVersion(), process.versions.electron, process.platform);
  createWindow();
  ensureServer('startup').catch(() => {});
  // after sleep the server may have been stopped by the system, or still be fine: check, don't guess
  powerMonitor.on('resume', () => { log('resumed from sleep'); setTimeout(() => ensureServer('resume').catch(() => {}), 1500); });
});
