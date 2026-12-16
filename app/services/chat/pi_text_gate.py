"""模型文本通道的放行闸：进聊天气泡之前，按结构筛掉不属于答复的文本。

聊天气泡的内容是整轮文本流的原样拼接（前端只追加、不能撤回），所以模型的
两类结构性泄漏会直达用户（视觉闭环 QA r22 实测）：

- Case 2：终答所在的文本块以调用语法开头（`` to=functions.webgis_…  (commentary)``），
  拖着一段英文自言自语，到 ``</think_<id>`` 之后才是正文；
- Case 6：一次工具调用之前吐了 45,400 字符的自言自语（调用语法没被解析成功，
  一直写到输出上限），之后才恢复正常调用并给出干净的终答——气泡顶部全是那段
  文字。同一批回合里，调用前的叙述中位数 2 字符，终答最长 358 字符。

闸只看结构，不看内容写了什么：

1. 以调用头开头的文本块整块暂缓：这一段随后是工具调用 → 丢弃；是回合末尾
   → 只放行最后一个 ``</think…>`` 之后的正文。
2. 随后跟着工具调用的那一段文本（调用前叙述）最多放行 ``narration_cap`` 个
   字符，溢出丢弃；回合末尾的终答不受限——暂缓的溢出在确认是终答后补发。

一段（run）= 两次工具调用之间的全部文本块。流式阶段分不出「调用前叙述」和
「终答」，所以溢出先暂缓，等段的去向明确（来了工具调用，或消息 / 回合结束）
再决定丢弃还是补发。
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional

#: 调用前叙述的放行上限（字符）。实测叙述中位数 2 字符；终答最长 358 字符。
#: 超过它的部分在确认为终答后补发——只晚到，不丢。
NARRATION_CAP = 600

#: 调用头的起始写法（小写比较）：模型把「发给工具的那条消息」当文字吐出来时
#: 的固定前缀。
_HEADER_STARTS = ("to=functions", "assistant to=functions")

_THINK_CLOSE_RE = re.compile(r"</think(?:_[0-9A-Za-z]+)?>")

_PROSE, _PENDING, _HEADER = "prose", "pending", "header"


def split_after_think(text: str) -> str:
    """最后一个 ``</think…>`` 之后的文本（没有闭合标签 → 原文）。"""
    closes = list(_THINK_CLOSE_RE.finditer(text))
    return text[closes[-1].end():] if closes else text


def starts_with_call_header(text: str) -> Optional[bool]:
    """文本是否以调用头开头。开头还不构成判定（纯空白、调用头的前缀）→ None。"""
    head = text.lstrip().lower()
    if not head:
        return None
    for start in _HEADER_STARTS:
        if head.startswith(start):
            return True
        if start.startswith(head):
            return None
    return False


def user_facing_text(text: str, clean: Callable[[str], str]) -> str:
    """权威文本里给用户看的那部分。

    带 ``</think…>`` 闭合的，只取最后一个闭合之后的正文；以调用头开头而没有
    正文的整段是调用叙述，不是答复；其余交给 ``clean`` 剔工具调用标记。
    """
    if not text:
        return ""
    if _THINK_CLOSE_RE.search(text):
        text = split_after_think(text)
    if starts_with_call_header(text) is True:
        return ""
    return clean(text)


class TurnTextGate:
    """一个回合一只。文本增量喂给 :meth:`on_text_delta`，拿到「现在可以放行」
    的文本（空串 = 暂缓或丢弃）；段的去向明确时调 :meth:`resolve`，拿到需要
    补发的文本。"""

    def __init__(
        self,
        *,
        narration_cap: int = NARRATION_CAP,
        clean: Callable[[str], str] = lambda text: text,
    ) -> None:
        self._cap = max(0, int(narration_cap))
        self._clean = clean
        self._segments: List[Dict[str, object]] = []
        self._emitted = 0      # 本段可放行文本里已放行的前缀长度
        self._length = 0       # 本段可放行文本的总长
        self._blocked = False  # 段里出现过调用头开头的块：其后的块只能等 resolve
        #: 统计（落日志用）：调用前叙述里丢弃的字符数 / 其中调用头开头的块 /
        #: 去向明确后补发的字符数。
        self.dropped_narration = 0
        self.dropped_header = 0
        self.released = 0

    @property
    def current_is_prose(self) -> bool:
        """当前块已判定为普通文本（此时整段都是标记的增量照旧丢弃）。"""
        return bool(self._segments) and self._segments[-1]["kind"] == _PROSE

    def on_block_start(self) -> None:
        self._segments.append({"kind": _PENDING, "raw": "", "text": "", "start": self._length})

    def on_text_delta(self, delta: str, *, markup: bool = False) -> str:
        """喂一个文本增量，返回现在可以放行的文本。

        ``markup=True``：这个增量整段都是工具调用标记——不进气泡，但留在块的
        原文里（调用头开头的块靠 ``</think…>`` 切出正文）。
        """
        if not self._segments:
            self.on_block_start()
        segment = self._segments[-1]
        segment["raw"] = str(segment["raw"]) + delta
        if segment["kind"] == _PENDING:
            verdict = starts_with_call_header(str(segment["raw"]))
            if verdict is True:
                segment["kind"] = _HEADER
                self._blocked = True
            elif verdict is False:
                segment["kind"] = _PROSE
                held = segment["raw"]
                segment["text"] = "" if markup else held
                segment["start"] = self._length
                self._length += len(str(segment["text"]))
        elif segment["kind"] == _PROSE and not markup:
            segment["text"] = str(segment["text"]) + delta
            self._length += len(delta)
        if self._blocked or segment["kind"] != _PROSE:
            return ""
        start = int(segment["start"])
        if self._emitted < start:
            return ""  # 前面有块的溢出还没放行，不能越过它
        # 先按调用前叙述的口径限流；确认是终答后，溢出由 resolve 补发。
        limit = min(self._length, self._cap)
        release = str(segment["text"])[self._emitted - start:limit - start]
        self._emitted += len(release)
        return release

    def resolve(self, *, followed_by_tool_call: bool) -> str:
        """段的去向明确：随后是工具调用 → 未放行的全部丢弃；否则补发终答的
        溢出（调用头开头的块只补发 ``</think…>`` 之后的正文）。"""
        if not self._segments:
            return ""
        if followed_by_tool_call:
            header_chars = sum(
                len(str(segment["raw"]))
                for segment in self._segments if segment["kind"] == _HEADER
            )
            self.dropped_header += header_chars
            self.dropped_narration += max(0, self._length - self._emitted) + header_chars
            self._reset()
            return ""
        parts: List[str] = []
        for segment in self._segments:
            if segment["kind"] == _HEADER:
                raw = str(segment["raw"])
                # 调用叙述以 </think…> 收尾、正文从它之后开始；没有闭合标签
                # 的整块都是叙述，没有可放行的正文。
                if not _THINK_CLOSE_RE.search(raw):
                    self.dropped_header += len(raw)
                    continue
                parts.append(self._clean(split_after_think(raw)))
                continue
            start = int(segment["start"])
            body = str(segment["text"])[max(0, self._emitted - start):]
            self._emitted = max(self._emitted, start + len(str(segment["text"])))
            parts.append(body)
        release = "".join(parts)
        self.released += len(release)
        self._reset()
        return release

    def _reset(self) -> None:
        self._segments = []
        self._emitted = 0
        self._length = 0
        self._blocked = False
