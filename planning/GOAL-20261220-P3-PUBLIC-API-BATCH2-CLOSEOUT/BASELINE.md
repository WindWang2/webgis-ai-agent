# BASELINE — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

- 基线：`origin/master 345d3c4aa`（2026-12-20，实测 HEAD 一致）
- worktree：`/home/kevin/projects/webgis/wt-20261220-p3`，分支 `zcode/p3-public-api-batch2-closeout-20261220-345d3c4a`
- venv：复用主仓 `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（Python 3.12.15，worktree 代码实测 14/14 通过 test_public_fetch_tools）
- open PR / open issues：均为 0（实测）

## Phase 0 审计结论（只读 subagent ×2 + 主 agent 实验）

### 工具契约（审计 1）
1. 装饰器 kwargs 白名单 `_DESCRIPTOR_KWARGS`（registry.py:576-588），未知 kwarg 注册期 ValueError。
2. categories.py 只有 `public_fetch_tools: data_access`（:41）；**geodesy_overlay_tools / storymap_tools 缺失** → `tests/unit/test_tool_registry_rationalization.py::test_every_tool_is_classified` 当前硬失败（uncategorized == ['geodesy_overlay','storymap_author']）。
3. strict 清单 683 工具，**无新工具三件** → `test_strict_tool_manifest.py::test_manifest_matches_live_predicate` 当前失败。重生成：`python -m app.services.chat.pi_strict_hygiene --dump-manifest app/extensions/webgis-tools/strict-tool-manifest.json`；index.mjs 单向只读清单，重生成不触 index.mjs。
4. 预算护栏：三工具 description 439/305/337 ≤640（tier-2），参数描述全达标；`scripts/pi_tool_description_budget.py --check` exit 0。契约缺口：fetch_external_json 缺 output_semantic_type；geodesy_overlay 缺 data_mutations（同族 storymap_author 有 artifact_write）；storymap_author 缺 examples/anti_examples。
5. 跨用户访问矩阵（tests/security/test_owner_isolation_matrix.py）是 **HTTP 路由面**矩阵；registry 工具不经 HTTP → 需新增工具级矩阵（dispatch 层：registry.py:1841-1843 可信 session_id **覆盖**调用方传入——需测试钉住）。

### 取数边界 + 导览（审计 2）
6. `DataFabricSecurity.validate_url`：scheme 白名单含 http（https-only 是工具层门）；主机黑名单 + literal IP + getaddrinfo 全记录解析 + `_is_blocked_ip`；security.py 是 kernel（app/core/ssrf_http.py）的再导出壳。
7. `_PUBLIC_DATA_HOSTS_BUILTIN`（23 主机，DATA_FABRIC_PUBLIC_HOSTS env 可扩展）**只喂 fake-ip 豁免**，不构成 fetch 工具的白名单门 → WP2 的「白名单外主机被拒」需在工具缝补实现。
8. `cached_get_json` → `tracked_provider_get`：aiohttp 默认**跟随重定向**（防线只剩连接期 resolver 钉扎）；**无传输层大小上限**（16MiB 帽只在下载完成后工具层生效）；timeout=ClientTimeout(total=30)。
9. 导览：GET /storymap/sessions/{id}/spec 已存在（require_owned_session + response_model=StoryMapSpec），但**无 API 级测试**；前端 `loadSessionStorySpec` 已存在。tests/test_api_auth_required.py 用 AST 扫描 mutating 路由；GET 不在扫描面。
10. 存储：StoryMapAsset 独立表（conversation 一对一，revision 单调，corrupt 标记 schema_version="corrupt"）。

### 页题空格（主 agent weasyprint/pypdf 实验，/tmp/wp7-exp）
11. **根因（定位到行）**：weasyprint SVG 文本逐字符成框（svg/text.py letters 循环），`draw_first_line`（draw/text.py:90-91）对「只含不可见字符」的框 `return []` → **空格字形从不进入 PDF**，只留 Tm 跳位；pypdf 空格全靠间隙推断（`moved_width >= spacewidth + str_widths`），spacewidth 取自字体子集宽度表 → 字体面相关、环境相关。
12. 实验矩阵（本地 + 模拟 CI fontconfig DejaVu-first）：裸 sans-serif 标题 CI 复现丢空格（`图册· 双流区`）；**SC-first 栈两环境全丢**（`图册·双流区`，SC 面 U+00B7 全宽 advance 所致——12-20 实验结论的精确化）；**JP-first / KR-first 栈两环境全过**。页号 SC-first 两环境全过（无中点）。
13. 修复方向：注入文本统一 JP/KR 优先字体栈常量（页号既有 SC-first 路径与既有测试锁定不动）。
