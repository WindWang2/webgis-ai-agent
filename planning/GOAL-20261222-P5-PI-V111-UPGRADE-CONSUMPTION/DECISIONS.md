# DECISIONS — GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION

## D1（2026-12-23）：github 不可达期间的取数路径

- 事实：本机 github.com/api.github.com/models.dev TLS 全断（fake-IP TUN 出口节点故障）；
  开局 `git fetch origin` 成功过 → 间歇性。
- 决策：
  1. vendor/pi 基线检出用本地既有克隆（主 checkout `vendor/pi` 有 v1.10.0 全量对象，
     `git clone --no-hardlinks` + `checkout v1.10.0`），不依赖网络；
  2. npm ci 走 `npm_config_registry=https://registry.npmmirror.com`（可达 200；锁定文件
     integrity 校验照常，镜像字节同源）；模型数据走种子缓存 `843110b7616ae3bb` → 全离线 build:offline；
  3. v1.11.0 git 对象等后台连通环恢复后增量 fetch（唯一硬网络依赖）；
  4. release 正文/上游事实用 web_reader（服务器侧）与 npmmirror 元数据（发布时间戳）交叉佐证。
- 后果：构建计数 = 基线(v1.10.0) 1 次 + 升级(v1.11.0) 1 次 +（如需回退验证再 1 次）；
  镜像 registry 非新增依赖（不触碰 requirements/package.json）。

## D2（2026-12-23）：基线构建的必要性

- 验收要求「预算字段与升级前逐字节一致（贴前后值）」→ 必须在同一 host commit + vendor v1.10.0
  状态下先取 doctor/预算基线；上一波同口径（`pi_doctor.baseline.txt`/`budget.baseline.txt` 先例）。
- doctor surface/rpc 域需要已构建产物（entry 探针、活体 RPC、surface dump）→ 基线构建不可避免。
- 计入构建节流口径（DECISIONS D1 后果条），如实记录。

## D3（2026-12-23）：entry sha16 跨机差异的处理

- 本波基线 entry sha16 `e0d6af89df69904c` ≠ 上一波记录 `4b1b16518f3704fe`（同为 v1.10.0 pin、同 node v24.21.0）。
- 判定：bundle 构建非确定性（构建时间戳/产物排序等），manifest 为机器本地事实文件（ADR-0301），
  doctor 校验 manifest 与实际产物一致（PASS 自证），无跨构建常量要求 → 不构成问题，如实记录。

## D4（2026-12-23）：github 双端点分裂的处置

- 事实：`github.com/earendil-works/pi`（.gitmodules URL）的 git 端点在当前网络路径下提供**陈旧镜像**
  （origin/main=9171697c0〔2026-12-01〕、tags 止步 v1.10.0、按 SHA fetch 968e9384 报 "not our ref"）；
  `github.com/badlogic/pi-mono` 的 git 端点为真身（v1.11.0 tag=968e93846bea…、main=9df9d5dfa9 新鲜、
  968e9384 ∈ main 祖先链）。web（release 页）与 git 协议面对两个主机名的响应不一致。
- 决策：本波所有 vendor 对象 fetch 按显式 URL 走 `https://github.com/badlogic/pi-mono.git`
  （不改 .gitmodules、不改 remote 配置——fetch-by-URL 不落配置）；release/上游事实佐证走
  web_reader（服务器侧网络）。`.gitmodules` 是否应迁移 URL 不属本波范围（不改）。
- 影响：哨兵 `--to main` 读取的 origin/main 已更新为真身新鲜 main（9df9d5dfa9）。

## D5（2026-12-23）：模型数据缓存键碰撞的处置

- 事实：v1.10.0 / v1.11.0 / main 三版 `packages/ai/src/models.generated.ts` sha256[:16] 同为
  `843110b7616ae3bb`，但 v1.11.0 模型数据相对 v1.10.0 已变（≥10 个 provider JSON + .manifest.json）。
  build 脚本缓存键=聚合器摘要 → 跨 pin 键碰撞：旧数据会被静默供给新 pin（check:model-data 是否
  拦截待升级构建实测）。
- 决策：宿主缓存条目 `vendor-build-cache/models/843110b7616ae3bb` 换入 v1.11.0 真数据
  （来源 = npm `@earendil-works/pi-ai@1.11.0` 官方 tarball 的 `dist/providers/data/`——build 脚本头注
  明示的官方离线通道），v1.10.0 原条目完整备份到 `vendor-build-cache/models-v1100-backup/`
  （回退验证时换回）。此键碰撞作为 WP5 核对结论记录（改进建议不落地，不在本波范围）。
