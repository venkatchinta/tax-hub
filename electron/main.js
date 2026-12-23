const { app, BrowserWindow, dialog, shell, ipcMain } = require('electron');
const path = require('path');
const { startSidecar, stopSidecar, sidecarPort, sidecarToken } = require('./python-sidecar');

const isDev = !app.isPackaged;
let mainWindow = null;

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 940,
    minWidth: 1024,
    minHeight: 700,
    backgroundColor: '#0F1B24',
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow.show());

  if (isDev) {
    mainWindow.loadURL('http://localhost:5173');
  } else {
    mainWindow.loadFile(path.join(__dirname, '..', 'renderer', 'dist', 'index.html'));
  }

  // External links open in the system browser, never inside the app.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
}

ipcMain.handle('sidecar:port', () => sidecarPort());
ipcMain.handle('sidecar:token', () => sidecarToken());

ipcMain.handle('shell:openDataFolder', async (_event, folderPath) => {
  await shell.openPath(folderPath);
});

app.whenReady().then(async () => {
  try {
    await startSidecar({ isDev });
  } catch (err) {
    dialog.showErrorBox(
      'Backend did not start',
      `The local backend service could not start.\n\n${err.message}\n\n` +
        'If running a packaged installer, try reinstalling the latest release.\n' +
        'If running from source (dev mode), verify Python 3.11+ and dependencies:\n' +
        '  pip install -r python/requirements.txt'
    );
    app.quit();
    return;
  }
  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', stopSidecar);
process.on('exit', stopSidecar);
