const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const net = require('net');
const { app } = require('electron');

let child = null;
let port = 8756;
const sessionToken = crypto.randomBytes(32).toString('hex');

function findFreePort(start) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.listen(start, '127.0.0.1', () => {
      const found = server.address().port;
      server.close(() => resolve(found));
    });
    server.on('error', () => resolve(findFreePort(start + 1)));
  });
}

function waitForHealth(p, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tick = async () => {
      try {
        const res = await fetch(`http://127.0.0.1:${p}/health`);
        if (res.ok) return resolve();
      } catch (_) { /* not up yet */ }
      if (Date.now() > deadline) return reject(new Error('Backend did not respond within 30s.'));
      setTimeout(tick, 400);
    };
    tick();
  });
}

function bundledSidecarPath() {
  const exe = process.platform === 'win32' ? 'taxhub-sidecar.exe' : 'taxhub-sidecar';
  return path.join(process.resourcesPath, 'sidecar', exe);
}

function pythonCommand(isDev) {
  if (process.env.TAXHUB_PYTHON) return process.env.TAXHUB_PYTHON;
  if (isDev) {
    const repoRoot = path.join(__dirname, '..');
    const venvPython = process.platform === 'win32'
      ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
      : path.join(repoRoot, '.venv', 'bin', 'python');
    if (fs.existsSync(venvPython)) return venvPython;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

async function startSidecar({ isDev }) {
  port = await findFreePort(8756);

  const dataRoot = path.join(app.getPath('documents'), 'TaxHub');
  const bundled = !isDev ? bundledSidecarPath() : null;
  const useBundled = Boolean(bundled && fs.existsSync(bundled));

  const spawnCmd = useBundled ? bundled : pythonCommand(isDev);
  const spawnArgs = useBundled
    ? ['--port', String(port), '--data-root', dataRoot]
    : ['server.py', '--port', String(port), '--data-root', dataRoot];
  const spawnCwd = useBundled
    ? path.dirname(bundled)
    : (isDev ? path.join(__dirname, '..', 'python') : path.join(process.resourcesPath, 'python'));

  child = spawn(spawnCmd, spawnArgs, {
    cwd: spawnCwd,
    env: { ...process.env, PYTHONUNBUFFERED: '1', TAXHUB_SESSION_TOKEN: sessionToken },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  child.stdout.on('data', (d) => process.stdout.write(`[sidecar] ${d}`));
  child.stderr.on('data', (d) => process.stderr.write(`[sidecar] ${d}`));
  child.on('exit', (code) => {
    if (code !== 0 && code !== null) console.error(`[sidecar] exited with code ${code}`);
    child = null;
  });

  await waitForHealth(port);
  return port;
}

function stopSidecar() {
  if (!child) return;
  child.kill();
  child = null;
}

const sidecarPort = () => port;
const sidecarToken = () => sessionToken;

module.exports = { startSidecar, stopSidecar, sidecarPort, sidecarToken };
