"""已经是人均口径的统计指标名。

「人均地区生产总值」是年鉴字段本身，不是「再除以人口」的请求。
关键词层如果按「人均」子串命中，会误报缺分母。
"""
from __future__ import annotations

# 长名在前，避免短名先替换留下残段。
_ALREADY_PER_CAPITA_INDICATORS = (
    "农村居民人均可支配收入",
    "人均地区生产总值",
    "人均可支配收入",
    "人均消费支出",
    "人均gdp",
    "人均消费",
)


def query_without_named_rates(query: str) -> str:
    """去掉已命名的人均指标，供关键词匹配使用。"""
    text = (query or "").lower()
    for name in _ALREADY_PER_CAPITA_INDICATORS:
        text = text.replace(name, " ")
    return text
