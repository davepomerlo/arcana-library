// The Arcana Library as a desktop app (Electron), for Windows, macOS and Linux.
//
// The site build (_site/) is bundled as www/ and served from a private arcana:// address, so
// the search index, saved shelf and reading progress work exactly as on the website, offline.
// Links to other websites open in the system browser.
"use strict";

const { app, BrowserWindow, Menu, net, protocol, shell } = require("electron");
const path = require("path");
const { pathToFileURL } = require("url");

const SCHEME = "arcana";
const HOST = "library";
const START = `${SCHEME}://${HOST}/index.html`;
const ROOT = app.isPackaged ? path.join(process.resourcesPath, "www") : path.join(__dirname, "www");

protocol.registerSchemesAsPrivileged([
  { scheme: SCHEME, privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } },
]);

// one window only: a second launch focuses the first
if (!app.requestSingleInstanceLock()) {
  app.quit();
}

function fileFor(url) {
  let p = decodeURIComponent(new URL(url).pathname);
  if (p.endsWith("/")) p += "index.html";
  const file = path.normalize(path.join(ROOT, p));
  return file === ROOT || file.startsWith(ROOT + path.sep) ? file : null;
}

async function serve(request) {
  const file = fileFor(request.url);
  if (file) {
    try {
      const res = await net.fetch(pathToFileURL(file).toString());
      if (res.ok) return res;
    } catch (e) { /* fall through to the not-found page */ }
  }
  try {
    const nf = await net.fetch(pathToFileURL(path.join(ROOT, "404.html")).toString());
    return new Response(await nf.arrayBuffer(), { status: 404, headers: { "content-type": "text/html; charset=utf-8" } });
  } catch (e) {
    return new Response("Not found", { status: 404 });
  }
}

const isInternal = (url) => url.startsWith(`${SCHEME}://`);
const openOutside = (url) => {
  if (/^(https?|mailto):/i.test(url)) shell.openExternal(url);
};

let win = null;

function createWindow() {
  win = new BrowserWindow({
    width: 1200,
    height: 860,
    minWidth: 360,
    minHeight: 480,
    title: "Arcana Library",
    backgroundColor: "#f5efe3",
    autoHideMenuBar: true,
    icon: path.join(__dirname, "icon.png"),
    webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: false },
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isInternal(url)) win.loadURL(url);
    else openOutside(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (!isInternal(url)) {
      event.preventDefault();
      openOutside(url);
    }
  });
  win.loadURL(START);
}

function buildMenu() {
  const isMac = process.platform === "darwin";
  const go = (page) => () => win && win.loadURL(`${SCHEME}://${HOST}/${page}`);
  const template = [
    ...(isMac ? [{ role: "appMenu" }] : []),
    {
      label: "Go",
      submenu: [
        { label: "Home", accelerator: "CmdOrCtrl+Shift+H", click: go("index.html") },
        { label: "Search", accelerator: "CmdOrCtrl+F", click: go("search.html") },
        { label: "Library", click: go("library.html") },
        { label: "Full-text books", click: go("mirror/index.html") },
        { label: "My shelf", click: go("shelf.html") },
        { type: "separator" },
        { label: "Back", accelerator: isMac ? "Cmd+[" : "Alt+Left", click: () => win && win.webContents.navigationHistory.goBack() },
        { label: "Forward", accelerator: isMac ? "Cmd+]" : "Alt+Right", click: () => win && win.webContents.navigationHistory.goForward() },
        ...(isMac ? [] : [{ type: "separator" }, { role: "quit" }]),
      ],
    },
    { role: "editMenu" },
    {
      label: "View",
      submenu: [{ role: "reload" }, { type: "separator" }, { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" }, { type: "separator" }, { role: "togglefullscreen" }],
    },
    { role: "windowMenu" },
    {
      role: "help",
      submenu: [
        { label: "About this archive", click: go("about.html") },
        { label: "Source code on GitHub", click: () => shell.openExternal("https://github.com/davepomerlo/arcana-library") },
        { label: "Website", click: () => shell.openExternal("https://davepomerlo.github.io/arcana-library/") },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

app.on("second-instance", () => {
  if (win) {
    if (win.isMinimized()) win.restore();
    win.focus();
  }
});

app.whenReady().then(() => {
  protocol.handle(SCHEME, serve);
  buildMenu();
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
