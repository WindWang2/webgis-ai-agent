'use strict';

const path = require('path');
const { spawnSync } = require('child_process');

const desktopDir = __dirname;
let electronBin = process.env.WEBGIS_ELECTRON_BIN || '';
if (!electronBin) {
  try {
    electronBin = require('electron');
  } catch (_) {
    console.error('[desktop] Electron is not installed in this folder. Run `npm install` in prototype/agent_harness/desktop first, or set WEBGIS_ELECTRON_BIN.');
    process.exit(1);
  }
}

const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
const result = spawnSync(electronBin, [desktopDir, ...process.argv.slice(2)], {
  cwd: desktopDir,
  stdio: 'inherit',
  env,
  windowsHide: false,
});
process.exit(result.status ?? 1);
