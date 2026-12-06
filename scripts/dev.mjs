import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const rootDir = process.cwd();
const cliArgs = process.argv.slice(2);

function readArg(flagName, fallback) {
  for (let i = 0; i < cliArgs.length; i++) {
    if (cliArgs[i].startsWith(`${flagName}=`)) {
      return cliArgs[i].slice(flagName.length + 1);
    }
    if (cliArgs[i] === flagName && cliArgs[i + 1]) {
      return cliArgs[i + 1];
    }
  }
  return fallback;
}

const appPort = readArg('--port', process.env.PORT && process.env.PORT !== '8080' ? process.env.PORT : '3000');
const appHost = readArg('--host', '0.0.0.0');
const backendPort = process.env.BACKEND_PORT === '8000' || !process.env.BACKEND_PORT ? '8001' : process.env.BACKEND_PORT;
const venvDir = path.join(rootDir, '.venv');
const venvPython = path.join(venvDir, 'bin', 'python');

const viteBin = path.join(rootDir, 'node_modules', '.bin', 'vite');
const viteProc = spawn(
  viteBin,
  [`--port=${appPort}`, `--host=${appHost}`],
  { stdio: 'inherit', cwd: rootDir, env: process.env }
);

let backendProc = null;
let shuttingDown = false;

function hasUvicorn(pyBin) {
  if (pyBin.includes('/') && !fs.existsSync(pyBin)) return false;
  const res = spawnSync(pyBin, ['-c', 'import uvicorn, fastapi, google.genai, httpx'], { stdio: 'ignore' });
  return res.status === 0;
}

function startBackend(pyBin) {
  if (shuttingDown) return;
  backendProc = spawn(
    pyBin,
    ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', backendPort],
    { stdio: 'inherit', cwd: rootDir, env: process.env }
  );
  backendProc.on('exit', (code) => {
    if (!shuttingDown) {
      console.error(`Backend exited with code ${code}; restarting in 2s...`);
      setTimeout(() => startBackend(pyBin), 2000);
    }
  });
}

function ensureBackendAndStart() {
  if (hasUvicorn(venvPython)) {
    startBackend(venvPython);
    return;
  }
  if (hasUvicorn('python3')) {
    startBackend('python3');
    return;
  }
  console.log('Bootstrapping Python backend environment...');
  const boot = spawn(
    'bash',
    [
      '-lc',
      'python3 -m pip --version >/dev/null 2>&1 || (' +
        'apt-get update -qq && ' +
        'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ' +
        '-o Dpkg::Options::="--force-confdef" -o Dpkg::Options::="--force-confold" ' +
        'python3-pip python3-venv python3-dev --no-install-recommends' +
      '); ' +
      '(python3 -m venv --copies .venv && .venv/bin/pip install -q -r backend/requirements.txt) || ' +
      'python3 -m pip install --break-system-packages -q -r backend/requirements.txt',
    ],
    { stdio: 'inherit', cwd: rootDir, env: process.env }
  );
  boot.on('exit', (code) => {
    if (shuttingDown) return;
    if (hasUvicorn(venvPython)) {
      startBackend(venvPython);
    } else if (hasUvicorn('python3')) {
      startBackend('python3');
    } else {
      console.error(`Backend bootstrap exited with code ${code}`);
    }
  });
}

ensureBackendAndStart();

function shutdown(signal) {
  if (shuttingDown) return;
  shuttingDown = true;
  if (backendProc) backendProc.kill(signal);
  viteProc.kill(signal);
  setTimeout(() => process.exit(0), 500);
}

process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));

viteProc.on('exit', (code) => {
  if (!shuttingDown) {
    console.error(`Vite exited with code ${code}`);
    shutdown('SIGTERM');
  }
});
