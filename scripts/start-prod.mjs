import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';

const rootDir = process.cwd();
const distDir = path.join(rootDir, 'dist');
const port = Number(process.env.PORT || 3000);
const backendPort = Number(
  process.env.BACKEND_PORT === '8000' || !process.env.BACKEND_PORT ? 8001 : process.env.BACKEND_PORT
);
const venvPython = path.join(rootDir, '.venv', 'bin', 'python');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
};

if (!fs.existsSync(path.join(distDir, 'index.html'))) {
  const viteBin = path.join(rootDir, 'node_modules', '.bin', 'vite');
  if (fs.existsSync(viteBin)) {
    spawnSync(viteBin, ['build'], { stdio: 'inherit', cwd: rootDir, env: process.env });
  }
}

let backendProc = null;
let shuttingDown = false;

function hasBackendDeps(pyBin) {
  if (pyBin.includes('/') && !fs.existsSync(pyBin)) return false;
  const res = spawnSync(pyBin, ['-c', 'import uvicorn, fastapi, google.genai, httpx'], { stdio: 'ignore' });
  return res.status === 0;
}

function startBackend(pyBin) {
  if (shuttingDown) return;
  backendProc = spawn(
    pyBin,
    ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', String(backendPort)],
    { stdio: 'inherit', cwd: rootDir, env: process.env }
  );
  backendProc.on('exit', (code) => {
    if (!shuttingDown) {
      console.error(`Backend exited with code ${code}; restarting in 2s...`);
      setTimeout(() => startBackend(pyBin), 2000);
    }
  });
}

function ensureBackend() {
  if (hasBackendDeps(venvPython)) {
    startBackend(venvPython);
    return;
  }
  if (hasBackendDeps('python3')) {
    startBackend('python3');
    return;
  }
  const boot = spawn(
    'bash',
    [
      '-lc',
      '(python3 -m venv --copies .venv && .venv/bin/pip install -q -r backend/requirements.txt) || ' +
        'python3 -m pip install --break-system-packages -q -r backend/requirements.txt',
    ],
    { stdio: 'inherit', cwd: rootDir, env: process.env }
  );
  boot.on('exit', () => {
    if (shuttingDown) return;
    if (hasBackendDeps(venvPython)) startBackend(venvPython);
    else if (hasBackendDeps('python3')) startBackend('python3');
  });
}

ensureBackend();

function isBackendPath(urlPath) {
  return urlPath.startsWith('/api') || urlPath === '/inject' || urlPath.startsWith('/ws');
}

function proxyHttp(req, res) {
  const proxyReq = http.request(
    {
      hostname: '127.0.0.1',
      port: backendPort,
      path: req.url,
      method: req.method,
      headers: { ...req.headers, host: `127.0.0.1:${backendPort}` },
    },
    (proxyRes) => {
      res.writeHead(proxyRes.statusCode || 502, proxyRes.headers);
      proxyRes.pipe(res);
    }
  );
  proxyReq.on('error', () => {
    if (!res.headersSent) {
      res.writeHead(503, { 'Content-Type': 'application/json' });
    }
    res.end(JSON.stringify({ ok: false, error: 'Backend starting, retry shortly.' }));
  });
  req.pipe(proxyReq);
}

function serveStatic(req, res) {
  const reqUrl = new URL(req.url || '/', `http://127.0.0.1:${port}`);
  const cleanRel = path.posix.normalize(decodeURIComponent(reqUrl.pathname)).replace(/^\/+/, '');
  let target = path.resolve(distDir, cleanRel);
  if (!target.startsWith(path.resolve(distDir))) {
    res.writeHead(403);
    res.end('Forbidden');
    return;
  }
  if (!fs.existsSync(target) || fs.statSync(target).isDirectory()) {
    target = path.join(distDir, 'index.html');
  }
  if (!fs.existsSync(target)) {
    res.writeHead(404);
    res.end('Not Found');
    return;
  }
  const ext = path.extname(target).toLowerCase();
  res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
  fs.createReadStream(target).pipe(res);
}

const server = http.createServer((req, res) => {
  if (isBackendPath(req.url || '/')) {
    proxyHttp(req, res);
    return;
  }
  serveStatic(req, res);
});

server.on('upgrade', (req, socket, head) => {
  const upstream = net.connect(backendPort, '127.0.0.1', () => {
    const headerLines = [`${req.method} ${req.url} HTTP/${req.httpVersion}`];
    for (let i = 0; i < req.rawHeaders.length; i += 2) {
      headerLines.push(`${req.rawHeaders[i]}: ${req.rawHeaders[i + 1]}`);
    }
    upstream.write(`${headerLines.join('\r\n')}\r\n\r\n`);
    if (head && head.length) upstream.write(head);
    socket.pipe(upstream);
    upstream.pipe(socket);
  });
  upstream.on('error', () => socket.destroy());
  socket.on('error', () => upstream.destroy());
});

server.listen(port, '0.0.0.0', () => {
  console.log(`PingBoli production server listening on http://0.0.0.0:${port}`);
});

function shutdown(signal) {
  if (shuttingDown) return;
  shuttingDown = true;
  if (backendProc) backendProc.kill(signal);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 500);
}

process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
