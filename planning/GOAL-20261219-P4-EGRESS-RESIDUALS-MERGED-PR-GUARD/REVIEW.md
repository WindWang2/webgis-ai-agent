# REVIEW — P4 出站防护残余收口 + 已合并 PR 到达主干守卫（安全评审自评 + 独立 review）

## 一、自查（实现者，逐验收项）

| 验收项 | 结果 | 证据 |
|---|---|---|
| 同步客户端的重绑定测试通过 | ✅ | `tests/unit/test_sync_httpx_ssrf_pin.py` 17 passed——核心用例：伪 DNS 预检解析→公网（通过）、连接期解析→IMDS（拒绝）；钉扎后第 3 次解析（IMDS）从未被消费（`calls["n"]==1`，连接 target=已校验 IP） |
| 受信私网配置测试三条通过、默认行为不变、.env.example 登记 | ✅ | `tests/unit/test_trusted_private_targets.py` 15 passed：空白名单三道闸全拒零审计 / 命中放行+审计（host/net 两形态）/ 白名单外仍拒 + 元数据绝对否决 ×4 + literal 两态 + 正交性；`.env.example` NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS 登记（默认空=逐字节一致） |
| 公开主机扩展约束测试通过 | ✅ | `test_data_fabric_fake_ip.py::test_env_extension_dual_condition_both_sides_pinned`：四方向钉住 + 扩展不改网段；26 passed 全文件 |
| DDGS 经策略/豁免 + 主机清单测试 | ✅ | `tests/unit/test_ddgs_transport_exemption.py` 6 passed：安装版源码扫描 ⊆ 登记清单（版本升级新增主机即红）；proxy 三态接线 |
| fake-ip 网段边界用例 | ✅ | `test_fake_ip_segment_boundaries_r6` 12 例（/15 四界、pool6 两界、邻段/一般 ULA/链路本地不豁免）+ pin 三段精确集合 |
| 守卫脚本测试覆盖三情况 + 只读运行结果 | ✅ | 13 passed（三合并形态/squash/短SHA/窗口/restored/渲染）；真实只读运行：49 merged、丢失 0、#2470 🟡 已移植、exit 0（结果已贴 PR body） |
| 治理契约 + YAML 可解析 | ✅ | `tests/test_ci_workflow_governance_contract.py` 10 passed；yaml.safe_load 独立解析 OK（triage-guarded 5 步，仅追加一步） |
| WP7 复核全过 + auth | ✅ | 四批 22+83+187+99（含 tests/security/ 22、test_api_auth_required、八套承接）；另补 local_geodata+r1_regressions 35 |
| ruff 退出码 0 | ✅ | All checks passed（app/ tests/ scripts/ main.py manage.py） |
| diff 不含占用面 | ✅ | 22 文件逐一对照 DEDUP_MATRIX（.gitignore 加守卫脚本白名单负条目为脚本入库必要伴生，非占用面） |
| 独立 review 无未处理 P0/P1 | 待回填 | 下方 §二 |
| git diff --check | 待终验 | 收尾批次 |

## 二、独立对抗 review（非实现者只读 subagent）

- Reviewer：独立只读对抗 review subagent（对照 `git diff origin/master...HEAD` 逐项核查 A–G 七个维度）；结论：**ACCEPT-AFTER-FIXES**（「核心安全工程经对抗核查成立……两处均为机械修复」）
- 计数：P0 ×1 / P1 ×1 / P2 ×8
- 逐条清偿：
  - **P0-1 守卫脚本被 .gitignore 吞掉未入库**（`/scripts/*` 白名单制，工作流与测试在干净检出必失败）→ **已在 review 返回前自查发现并修复**（LEDGER 第 10 轮）：`.gitignore` 追加 `!/scripts/check_merged_prs_on_master.py`（带事故注释）+ 脚本入库；reviewer 检查的是首个 commit（脚本缺席态），修复在终 commit 落盘。
  - **P1-1 RESTORED `any()` 语义**（多提交 PR 部分移植 → 误标已移植、失败信号被抑制）→ **已在 review 返回前自查修复**（LEDGER 第 10 轮）：`any("-")` → `all("-")`（血统混有任何 `+` 不算已移植）；本轮补四个 `_is_patch_restored` git 接线层测试（全等价/部分移植/全 +/空输出，stub `_run`）→ 守卫测试 17 passed。
  - **P2-8** `assert last_error is not None`（`python -O` 失效）→ 已修：显式 `if ... is None: raise RuntimeError`。
  - **P2-3** redirect 逐跳 egress 不对称（transport 只过 SSRF 门不查 egress policy）→ 已修：`safe_httpx_get` 显式 `follow_redirects=False` 缺省（调用方显式传入才开启），与 requests 侧 no-redirect 语义一致。
  - **P2-7** zone 后缀不一致（`addr` 去 zone、`_is_metadata_ip` 未去）→ 已修：统一用去 zone 的串。
  - **P2-1** 受信出口未贯通 `validated_hostaddrs` 消费面（sync httpx/PostGIS 路径 trusted 分支缺失）→ 登记跟进：fail-closed 不放宽；当前三调用点主机为常量公网域不受影响；未来 safe_httpx_get 新调用点指向自托管端点时需先贯通。
  - **P2-2** safe_httpx_get 直连丢环境代理（proxy-only 部署行为变化）→ 已在评审记录 §三披露（与 aiohttp 栈同款）。
  - **P2-4** 守卫瞬态误报（在途功能分支 PR 落地前每次 push 判 LOST）→ 登记跟进：summary 区分「base 尚未落主干」状态（7 天窗口自然淡出；本仓当前无在途功能分支合并 PR）。
  - **P2-5** 守卫基础设施失败与判定失败不可区分 + 死变量 `since` → `since` 已删（ruff F841）；裸 traceback 属 fail-closed，错误语义细化登记跟进。
  - **P2-6** DDGS `DOC_ONLY_HOSTS` 永久盲点（www.google.com 若成为真实目标锁不红）→ 登记跟进：行级过滤无法消除（:245,322 是运行时改写对，非注释）；精确消除需语义分析，版本升级时人工复核 DOC_ONLY 集合（测试断言消息已含此指引）。
- 未清偿项：无 P0/P1 残留；P2 ×5 登记为评审记录/本文件跟进项。

## 三、实现者自查加固（review 前主动发现并修复）

1. `_is_patch_restored` 判定 `any("-")` → **`all("-")`**：`git cherry` 输出混有任何 `+`（head 血统含未达主干的新提交，如部分移植形态）不算已移植——保守方向，宁可多报丢失不掩盖部分移植。测试 13 passed 复跑；真实运行复跑一致（丢失 0、exit 0）。
2. `_MAX_PRS` 死变量 `since`（服务端未按时间过滤，本地 within_window 过滤）→ ruff F841 捕获后移除。
3. **.gitignore 白名单遗漏**：`/scripts/*` 白名单制下守卫脚本未加 `!` 负条目——首个 commit 后 diff 清单缺脚本文件（工作流引用它，CI 必缺文件失败）。已补 `!/scripts/check_merged_prs_on_master.py` 并入库。教训：本仓库新增 scripts/ 文件必须同步 .gitignore 白名单。
4. extensions 累积疑点评估：`{**request.extensions, "sni_hostname": host}` 单键同值幂等，无累积，不改。

## 四、教训与跟进

- 新增 scripts/ 文件 → .gitignore 白名单负条目是本仓库的必要步骤（.gitignore:9-13 白名单制）。
- 元数据否决测试撞 `.internal` 主机名闸：validate_url 的主机名门（BLOCKED_HOSTNAMES/.local/.internal）先于 IP 解析——测试元数据 IP veto 要用普通主机名或 literal IP。
- aiohttp DefaultResolver 需在运行中的 loop 内构造（tests 里 asyncio.run 包裹工厂调用）。
