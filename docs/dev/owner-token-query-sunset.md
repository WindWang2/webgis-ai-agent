# raster/terrain `?token=` query sunset（#2388 M1）

> 能力（开关、拒绝路径、观测指标）在 `app/core/owner_token_query.py` /
> `app/core/auth_metrics.py` 落地。默认值：`OWNER_TOKEN_QUERY_REJECT=true`
>（R5 F288 起默认拒绝 query 凭证；本地兼容演练可显式置 `false`）。

## 背景

MapLibre 瓦片取数无法附带自定义头，SEC-08 曾允许
`/sessions/{sid}/raster/...?token=` 与 terrain 同款 query 呈交明文
`owner_token`。F-13 改用短时 `exp/sig` 签名 URL 后，query token 仍会进
nginx/uvicorn 访问日志、浏览器历史与 Referer。

## 能力锚点

| 能力 | 位置 | 行为 |
| --- | --- | --- |
| sunset 开关 | `OWNER_TOKEN_QUERY_REJECT`（默认 `True`） | `True` 时仅 query 呈交 → 401 |
| 合并路径 | `coalesce_owner_token` | 头优先；接受 query 时打点 |
| 观测指标 | `auth_owner_token_query_accepted_total` | 每接受一次 query token +1 |

## 翻转步骤

1. 观测 `rate(auth_owner_token_query_accepted_total[5m])` 归零并保持 ≥ 7 天。
2. 部署配置置 `OWNER_TOKEN_QUERY_REJECT=true`，滚动重启。
3. 回滚：置 `false` 并重启。

客户端应改用 `X-Session-Token` 头，或消费签发侧已带的 `exp/sig` 签名 URL。
