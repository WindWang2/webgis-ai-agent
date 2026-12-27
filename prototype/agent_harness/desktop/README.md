# WebGIS Agent Workbench — Desktop (Electron)

Electron desktop shell for the WebGIS Agent Workbench. **默认模式随运行形态而定（F384）**：开发态（`npm start`，未打包）默认 `real`——直接承载真实 WebGIS 产品栈：真实 FastAPI 后端（`app.main:app`，711 个真实工具）+ 真实 Next.js Web 前端（`frontend`，所有真实面板/API）+ 真实 Pi runtime；**打包安装版（`npm run pack` / `npm run dist`）默认 `prototype`**——自包含的静态 Workbench 原型（随包带 Python 源码 + MapLibre），因为安装包不携带源码 `.venv` 与 `frontend/node_modules`。显式设置 `WEBGIS_DESKTOP_MODE` 可在两种形态下覆盖默认值。

**在打包版运行真实栈**（可选）：`WEBGIS_DESKTOP_MODE=real` + `WEBGIS_REPO_ROOT=<源码 checkout>`（其中需已装好 `.venv` 与 `frontend/node_modules`；`WEBGIS_PYTHON` 可替代 `.venv` 解释器）。源码仓库根目录只从显式的 `WEBGIS_REPO_ROOT` 与应用自身安装目录（`__dirname` / `resources` 上溯）解析，**不会**从启动时的当前工作目录上溯（F382，防假仓库二进制植入）。

## What the desktop shell owns

- Native `BrowserWindow` (Fluent background, custom icon, native menu bar: 文件 / 编辑 / 视图 / Agent / 帮助)
- Single-instance lock; second launch focuses the existing window
- Own local Python FastAPI/uvicorn backend subprocess on a dynamically allocated `127.0.0.1` port (prototype mode; no conflict with browser prototype on 8787)
- **Real mode** (`real-stack.cjs`): starts the real stack on free ports:
  - local Redis-compatible TCP server (`fakeredis.TcpFakeServer`, dev only)
  - real FastAPI backend (`uvicorn app.main:app`) with real 711-tool registry, real Pi runtime, fresh SQLite DB under `userData/webgis-real.db`, `AUTH_DISABLED=true` for local dev
  - real Next.js web frontend (`frontend`, `next dev`) pointed at the real backend
  - Pi vendor shim built from the user's installed Pi when `vendor/pi` submodule is not built; LLM config resolved in order from `WEBGIS_LLM_*` env > `~/.webgis-agent-harness-desktop/llm-config.json` (or `WEBGIS_LLM_CONFIG`) > `LLM_*` env > `~/.pi/agent/auth.json`; keys stay in local userData and are never written to the repo
  - Electron loads the real web app URL; all panels/APIs/data are real
- Backend health polling + Fluent loading screen with error/retry + backend log viewer
- Clean shutdown (`before-quit` stops child Python / `taskkill` fallback), backend status notifications
- Window bounds/maximized state persistence
- Preload bridge (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`) exposed as `window.agentDesktop`

## Run desktop window

```bash
cd prototype/agent_harness/desktop
npm install
npm start
```

`npm start` calls `run-desktop.cjs`, which launches local `electron` (or `WEBGIS_ELECTRON_BIN` if set).

The desktop backend uses:
- Python: `WEBGIS_PYTHON` env var if set, otherwise the repository `.venv` Python, otherwise `python` on PATH
- DB / logs / window state: `~/.webgis-agent-harness-desktop/` (separate from the browser prototype's `~/.webgis-agent-harness/`)

## Native desktop integration in the Workbench UI

Inside Electron only, the top bar shows a `桌面` badge and a `↻` button to restart the Python backend (then reload the Workbench). Native menu shortcuts:
- `Ctrl+N`: 新建会话
- `Ctrl+Shift+F`: Fork 当前会话
- 文件 → 导出 Markdown
- `F12`: 开发者工具
- Agent → 重启 Python 后端 / 在系统浏览器中打开 / 打开后端日志

## Packaging (prototype)

```bash
npm run pack    # stage Python sources + MapLibre, then electron-builder --dir --win
npm run dist    # nsis target (installer; requires electron-builder download)
```

`stage-backend.cjs` 递归 stages `prototype/agent_harness` Python sources and the whole `static/` directory（`workbench.html` + `static/panels/*.js`）, top-level `.mjs` files（`pi_extension.mjs`）plus the local MapLibre dist files into `.backend-stage/`，`electron-builder` 再把 Python 包放入 `resources/backend/`、MapLibre 放入 `resources/maplibre/`（避开默认 `node_modules` 过滤）。桌面主进程通过 `AGENT_HARNESS_MAPLIBRE_DIR` 告诉 Python 去哪里读 MapLibre，并设置 `PYTHONDONTWRITEBYTECODE=1` 避免向只读安装目录写 `__pycache__`。

真实 Pi 模式（模型选 `pi/glm-5.3`）在桌面版里同样可用：Python 后端通过 `~/.pi/agent/bin/pi-launcher.js` 启动本机已登录的 Pi，并加载打包后的 `pi_extension.mjs`。目标机器需要安装并登录 Pi（或设置 `AGENT_HARNESS_PI_LAUNCHER` / `AGENT_HARNESS_PI_BIN`）；Pi 不可用时自动回退 `mock-gis-1` 离线演示。

**Packaging limitation:** the staged package includes Python *source code* and MapLibre assets, but not an embedded Python interpreter. Packaged builds therefore default to the self-contained `prototype` mode (see above); on a machine without a Python environment set `WEBGIS_PYTHON` to an interpreter with `fastapi` and `uvicorn` installed. An unpacked build placed *inside* the repo checkout (e.g. `desktop/dist/win-unpacked`) still finds the repo `.venv` by walking upward from the app/`resources` directory. The `real` mode additionally needs a source checkout with `frontend/node_modules/next` and is only reachable in packaged builds through `WEBGIS_REPO_ROOT`. Shipping a self-contained installer needs an embedded Python (or sidecar PyInstaller binary) — that is a later production packaging step, not part of this prototype.
