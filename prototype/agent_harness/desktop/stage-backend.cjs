'use strict';

const fs = require('fs');
const path = require('path');

const desktopDir = __dirname;
const protoDir = path.resolve(desktopDir, '..');
const repoRoot = path.resolve(protoDir, '..', '..');
const stageDir = path.join(desktopDir, '.backend-stage');

fs.rmSync(stageDir, { recursive: true, force: true });

function copyFile(src, dest) {
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.copyFileSync(src, dest);
}

function copyDir(srcDir, destDir) {
  fs.mkdirSync(destDir, { recursive: true });
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    if (entry.name === '__pycache__') continue;
    const src = path.join(srcDir, entry.name);
    const dest = path.join(destDir, entry.name);
    if (entry.isDirectory()) copyDir(src, dest);
    else if (entry.isFile()) copyFile(src, dest);
  }
}

const protoPkgDir = path.join(stageDir, 'prototype');
const targetProto = path.join(protoPkgDir, 'agent_harness');
copyFile(path.join(repoRoot, 'prototype', '__init__.py'), path.join(protoPkgDir, '__init__.py'));

for (const name of fs.readdirSync(protoDir)) {
  if (name.endsWith('.py') || name.endsWith('.mjs')) {
    copyFile(path.join(protoDir, name), path.join(targetProto, name));
  }
}
copyDir(path.join(protoDir, 'static'), path.join(targetProto, 'static'));

const maplibreDist = path.join(repoRoot, 'frontend', 'node_modules', 'maplibre-gl', 'dist');
const maplibreDest = path.join(stageDir, 'maplibre');
for (const file of ['maplibre-gl.mjs', 'maplibre-gl-worker.mjs', 'maplibre-gl.css']) {
  copyFile(path.join(maplibreDist, file), path.join(maplibreDest, file));
}

console.log(`[desktop] staged Python harness and MapLibre into ${stageDir}`);
