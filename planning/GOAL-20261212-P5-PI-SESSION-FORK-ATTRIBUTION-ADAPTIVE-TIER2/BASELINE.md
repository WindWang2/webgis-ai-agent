# BASELINE — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

- 日期：2026-12-13；基线 origin/master `55aff956c`；vendor pin `v1.8.0-0-g867444aa6`（floor v1.5.1）
- 上游 tag 现状：v1.10.0 > v1.9.1 > v1.9.0 已发布（WP7 评估对象），pin 不动
- worktree：`../wt-20261212-p5`（分支 zcode/p5-pi-session-fork-attribution-adaptive-tier2-20261212-55aff956），venv 3.12（uv + requirements.lock）
- pi_doctor 基线（六域）：
  - vendor PASS（pin ok; capabilities 17/17）
  - build PASS（node v24.21.0; manifest consistent）
  - extension PASS（2 tools; constrained_sampling=1）
  - surface PASS（673 tools; strict_ratio=636/673 94.5%; strict_fallbacks_observed=0; fallback_signal_precision=1.0（chaos 15/15; sample_source=chaos）; cache_hit_rate=unavailable(OperationalError)）
  - rpc PASS（handshake/turn/settled ok）
  - env PASS；continuation PASS（restore seam supported (entries: 3); export_import_check=ok）
- 待清偿残余（12-10 P5 PR_BODY:66）：provider_switched 非流式路径 session_id 空串；决策摘要 >4096 截断；饱和轮 tier2 少 2-3 件
