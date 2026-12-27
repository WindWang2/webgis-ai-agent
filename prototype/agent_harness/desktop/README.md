# WebGIS Agent Workbench — Desktop (Electron)

Electron desktop shell for the WebGIS Agent Workbench. **默认模式（`WEBGIS_DESKTOP_MODE=real`）直接承载真实 WebGIS 产品栈**：真实 FastAPI 后端（`app.main:app`，711 个真实工具）+ 真实 Next.js Web 前端（`frontend`，所有真实面板/API）+ 真实 Pi runtime；不再加载静态假面板。设置 `WEBGIS_DESKTOP_MODE=prototype` 可回退到独立静态 Workbench 原型。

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

**Packaging limitation:** the staged package includes Python *source code* and MapLibre assets, but not an embedded Python interpreter. On this machine an unpacked build finds the repo `.venv` by walking upward from the app/exe; on another machine set `WEBGIS_PYTHON` to a Python environment with `fastapi` and `uvicorn`. Shipping a self-contained installer needs an embedded Python (or sidecar PyInstaller binary) — that is a later production packaging step, not part of this prototype.
