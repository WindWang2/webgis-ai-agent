"""Async chat conversation persistence service.

资源所有权（A2）规约：
- `user_id` 在 Conversation 上 nullable。新建会话时，如果调用方提供 user_id 就写入，
  匿名访问保持 NULL（与现有数据兼容）。
- `list_sessions(user_id)` 仅返回该用户的会话；user_id=None 视为匿名调用方，
  返回空（匿名用户没有列表入口，会话只能凭 session_id 直访）。
- `get_session(session_id, user_id, owner_token)` / `delete_session(session_id, user_id)`：
  - 认证会话 user_id 已绑定：仅原用户可见
  - 匿名会话 user_id IS NULL 且 owner_token IS NULL → #1109 fail-closed（拒绝）。
    旧「session_id 即能力」放行路径是可枚举 IDOR；迁移 g1109 已为存量行
    铸造随机 token，本分支覆盖未迁移残余。与
    ``authorize_session_write``（``app/core/auth.py``）同口径。
  - 匿名会话 user_id IS NULL 且 owner_token 已设置 → 调用方必须提供匹配的
    owner_token（SEC-08），否则视为不存在
  - 否则返回 None / 静默忽略，**统一 404 风格**避免泄露存在性。

SEC-08：新建的匿名会话会生成 server-issued `owner_token`（secrets.token_urlsafe(32)）。
前端必须在后续请求的 `X-Session-Token` 头里回传该 token 才能访问该会话。
认证会话不受影响；legacy NULL/NULL 匿名行一律拒绝（#1109）。
"""
import hashlib
import json
import logging
import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import authorize_session_write, owner_token_matches
from app.models.db_model import Conversation, Message

from app.tools._utils import async_db_session
from app.services.history_store_protocol import HistoryContext, HistoryStoreProtocol

logger = logging.getLogger(__name__)

# 会话数上限（多租户隔离，见 _enforce_cap）。认证用户按 user_id 分桶；
# 匿名会话按 SEC-08 的 owner_token 分桶 —— 而每个新匿名会话都签发一个
# 新鲜 token，因此匿名桶恒为 1，上限对匿名会话实际上永不触发：匿名会话
# 数量无界增长（每次只占自己的桶，从不清算他人）。这是刻意的取舍：没有
# 匿名身份标识就无法在 1000 槽内做公平的多匿名者配额；宁可让匿名会话不
# 受行数上限约束，也绝不能让任一匿名者触发全局驱逐、删掉另一个匿名用户
# 的会话（#522 的核心缺陷）。匿名增长的兜底在别处：session-data 的 TTL/
# LRU 与 idle 清扫（DATA_TTL / cleanup_idle_sessions）回收存储，请求级限流
# 约束创建速率 —— 而非会话行数。
MAX_SESSIONS = 1000

# F406：匿名总量准入（``_enforce_cap`` 的 COUNT 检查 + 新建行 INSERT）的串行化键。
# PostgreSQL READ COMMITTED 下两个并发首轮各自看到「999 条他人行 + 自己 1 行 =
# 1000」而同时通过；事务级 advisory lock 把「计数 + 插入」排成串行，随本事务
# 提交/回滚自动释放（不会因进程退出而悬挂）。SQLite 写者本就互斥（INSERT 先
# 取得写锁、COUNT 在同一写事务内），无需加锁。
_ANON_ADMISSION_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"anonymous-conversation-cap").digest()[:8], "big", signed=True
)


def _bind_dialect(db: Any) -> str:
    """session 绑定引擎的方言名；无绑定 / 非常规 session 返回空串（不加锁）。"""
    try:
        return str(db.get_bind().dialect.name or "")
    except Exception:  # noqa: BLE001 — 加锁是加固路径，探测失败不得阻断建会话
        return ""


def _is_anonymous(user_id: Optional[str]) -> bool:
    """统一对外的『匿名调用方』判定。None 或字符串 'anonymous' 都视为匿名。"""
    return not user_id or user_id == "anonymous"


from app.services.tool_dispatch_service import normalize_tool_name


def _msg_to_llm_dict(m: Message) -> dict:
    item = {"role": m.role, "content": m.content or ""}
    if m.tool_calls:
        # Translate legacy tool names in stored history on replay (Ticket #207)
        tool_calls = []
        for tc in m.tool_calls:
            if isinstance(tc, dict) and "function" in tc and "name" in tc["function"]:
                tc_copy = dict(tc)
                tc_copy["function"] = dict(tc["function"])
                tc_copy["function"]["name"] = normalize_tool_name(tc["function"]["name"])
                args = tc_copy["function"].get("arguments")
                if isinstance(args, dict):
                    # #376: MiniMax XML 路径解析出的 arguments 以 dict 形式
                    # 落库，而 OpenAI 兼容 API 的 tool_calls 契约要求 JSON
                    # 字符串 —— 重放时统一规范化（标准 FC 路径本就是字符串，
                    # 此处为 no-op）。
                    tc_copy["function"]["arguments"] = json.dumps(
                        args, ensure_ascii=False
                    )
                tool_calls.append(tc_copy)
            else:
                tool_calls.append(tc)
        item["tool_calls"] = tool_calls
    if m.tool_call_id:
        item["tool_call_id"] = m.tool_call_id
    if m.reasoning_content:
        item["reasoning_content"] = m.reasoning_content
    return item


def _strip_orphaned_tool_calls(llm_messages: list[dict]) -> list[dict]:
    """#376 兜底防线：加载时剥除没有配对 tool 响应的 assistant tool_calls。

    修复前的 MiniMax XML 工具调用路径把解析出的 tool_calls 随 assistant 消息
    持久化，但工具响应只以内存中的合成 user 消息存在、从不落库 —— 进程重启
    或 LRU 逐出后重放历史会得到孤儿 assistant.tool_calls，OpenAI 兼容 provider
    拒绝后续 turn 的首次 LLM 调用，会话永久损坏。此函数在重放路径上把每条
    「tool_calls 没有后随匹配 tool 响应」的 assistant 消息降级为普通文本
    （content 保留，tool_calls 剥除）；无 id 的 tool_call 无法与响应配对，
    同样剥除。幂等：已配对（存在对应 tool 响应）的 tool_call 原样保留。
    只影响本次重放，不修改 DB 行。
    """
    answered = {
        m.get("tool_call_id")
        for m in llm_messages
        if m.get("role") == "tool" and m.get("tool_call_id")
    }
    for m in llm_messages:
        if m.get("role") != "assistant" or not m.get("tool_calls"):
            continue
        kept = []
        for tc in m["tool_calls"]:
            tc_id = tc.get("id") if isinstance(tc, dict) else None
            if tc_id is None or tc_id not in answered:
                continue  # 孤儿 / 无 id：API 层无法配对，剥除
            kept.append(tc)
        if kept:
            m["tool_calls"] = kept
        else:
            m.pop("tool_calls", None)
            logger.info(
                "[history] stripped orphaned tool_calls from an assistant "
                "message on replay (session history would otherwise be "
                "rejected by the LLM API)"
            )
    return llm_messages


# #731: 尾窗大小——预算(6000 token)下普通消息(数百~2500 字符)远少于 200 条，
# 只有大量超短消息才可能触顶，届时回退全量。
_HISTORY_WINDOW = 200

class AsyncHistoryService(HistoryStoreProtocol):
    # #747: post-auth engine callers pass internal_ok=True; a missing token
    # on a token-bearing conversation otherwise fails closed (like a mismatch).
    _internal_load_ok: bool = False

    def __init__(self, db: Optional[AsyncSession] = None) -> None:
        self.db = db

    async def _get_or_create_with_messages(
        self,
        session_id: str,
        user_id: Optional[str] = None,
    ) -> Conversation:
        """get_or_create_conversation + 显式补载 messages（#618-8）。

        创建/取回路径已不再 selectinload 全量消息（Pi 流只需要 owner_token）；
        load_context 是唯一需要消息快照的消费方，在这里补一次带
        selectinload 的查询（与 get_session 的取数方式一致）。
        """
        # get_or_create 确保行存在（建行或取回同一行）；消息在下面的
        # selectinload 查询中一并取回，返回值无需使用。
        # Hold the freshly issued transport credential through SQLAlchemy's
        # weak identity map until the message load has returned the same row.
        _created_conversation = await self.get_or_create_conversation(session_id, user_id=user_id)
        # #731: windowed tail load — truncation used to happen AFTER hydrating
        # the WHOLE conversation (a 200-message session moved ~1-2 MB of rows
        # per turn). Load the newest _HISTORY_WINDOW messages; fall back to
        # the full load only when the window is under the token budget AND
        # older messages exist (tiny-message sessions, where older turns
        # would still fit the budget). Fake/stub sessions that don't speak
        # scalar() degrade to the legacy full load.
        try:
            from sqlalchemy import func, select as _select

            count_stmt = _select(func.count()).select_from(Message).where(
                Message.conversation_id == session_id
            )
            total = (await self.db.execute(count_stmt)).scalar() or 0
        except (AttributeError, TypeError):
            total = 0
        if 0 < _HISTORY_WINDOW < total:
            try:
                window_ids_stmt = _select(Message.id).where(
                    Message.conversation_id == session_id
                ).order_by(Message.id.desc()).limit(_HISTORY_WINDOW)
                conv = (
                    await self.db.execute(
                        select(Conversation).where(Conversation.id == session_id)
                    )
                ).scalar_one()
                ids = [row[0] for row in (await self.db.execute(window_ids_stmt)).all()]
                msgs = (
                    await self.db.execute(
                        _select(Message).where(Message.id.in_(ids)).order_by(Message.id)
                    )
                ).scalars().all()
                from app.services.chat.context.history_compression import (
                    HISTORY_TOKEN_BUDGET, _estimate_tokens,
                )
                window_tokens = sum(
                    _estimate_tokens(getattr(m, "content", None) or "") for m in msgs
                )
                if window_tokens >= HISTORY_TOKEN_BUDGET:
                    # set_committed_value, NOT attribute assignment — conv is
                    # an ATTACHED instance; a plain assignment marks the older
                    # (out-of-window) messages for deletion at the next
                    # autoflush. This injects the preloaded collection without
                    # change tracking.
                    from sqlalchemy.orm.attributes import set_committed_value
                    set_committed_value(conv, "messages", list(msgs))
                    return conv
            except (AttributeError, TypeError):
                pass  # stub session → legacy full load below
        stmt = (
            select(Conversation)
            .where(Conversation.id == session_id)
            .options(selectinload(Conversation.messages))
        )
        result = await self.db.execute(stmt)
        return result.scalar_one()

    async def load_context(
        self,
        session_id: str,
        owner_token: Optional[str] = None,
        user_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        internal_ok: bool = False,
    ) -> HistoryContext:
        """Deep seam method: load conversation, validate SEC-08 owner_token, and format LLM messages."""
        if self.db is not None:
            conv = await self._get_or_create_with_messages(session_id, user_id=user_id)
        else:
            async with async_db_session() as db:
                svc = AsyncHistoryService(db)
                conv = await svc._get_or_create_with_messages(session_id, user_id=user_id)

        if conv.user_id is not None and (
            (user_id is not None and str(user_id) != str(conv.user_id))
            or (user_id is None and not internal_ok)
        ):
            logger.warning("History context ownership mismatch for session %s", session_id)
            return HistoryContext(session_id=session_id, owner_token=None, user_id=None,
                llm_messages=[], raw_conversation=None)

        # #618-12: owner_token 失配按 SEC-08 契约 fail-closed，与 _authorize
        # 的语义一致（「否则视为不存在」）—— 不得 warning 后仍返回全量消息
        # 与真实 owner_token（失配方拿到真实 token 即可冒充会话所有者）。
        # #747: MISSING token 等同失配 —— 旧条件只在调用方传了（错误）token
        # 时才拒绝，空 token 拿到全量消息 + 真实 owner_token 回显。引擎内部
        # 的 post-auth 调用（execution_engine._load_session_from_db）走
        # internal_ok=True 的豁免通道。
        # #1109: NULL/NULL legacy 行同样 fail-closed（与 _authorize /
        # authorize_session_write 对齐）—— 残留 grandfather 会让任何未来的
        # 内部调用方拿到全量消息 + owner_token 回显。
        if (
            conv.user_id is None
            and conv.owner_token is None
            and not internal_ok
        ):
            logger.warning(
                "Legacy NULL/NULL session %s — returning empty context (#1109 fail-closed)",
                session_id,
            )
            return HistoryContext(
                session_id=session_id,
                owner_token=None,
                user_id=None,
                llm_messages=[],
                raw_conversation=None,
            )
        if (
            conv.user_id is None
            and conv.owner_token is not None
            and (owner_token or not internal_ok)
        ):
            # #1711: 非 ASCII token 经 owner_token_matches fail-closed
            # （compare_digest 对非 ASCII str 直接 TypeError → 500）。
            mismatch = (
                not owner_token
                or not owner_token_matches(conv.owner_token, owner_token)
            )
            if mismatch:
                logger.warning(
                    "Owner token %s for session %s — returning empty context (fail-closed)",
                    "missing" if not owner_token else "mismatch",
                    session_id,
                )
                return HistoryContext(
                    session_id=session_id,
                    owner_token=None,
                    user_id=None,
                    llm_messages=[],
                    raw_conversation=None,
                )

        llm_messages = []
        if system_prompt:
            llm_messages.append({"role": "system", "content": system_prompt})
        if conv and conv.messages:
            sorted_msgs = sorted(conv.messages, key=lambda m: m.id)
            # #376: 重放前剥除孤儿 assistant tool_calls（修复历史损坏的会话；
            # 新写入路径已在源头不持久化 XML tool_calls）。
            llm_messages.extend(
                _strip_orphaned_tool_calls([_msg_to_llm_dict(m) for m in sorted_msgs])
            )

        return HistoryContext(
            session_id=session_id,
            owner_token=(
                getattr(conv, "_issued_owner_token", None)
                or owner_token
            ) if conv.user_id is None else None,
            user_id=conv.user_id,
            llm_messages=llm_messages,
            raw_conversation=conv,
        )

    async def commit_interaction(
        self,
        session_id: str,
        user_content: str,
        assistant_content: str,
        metadata: Optional[dict] = None,
        user_id: Optional[str] = None,
    ) -> None:
        """Deep seam method: atomically record user query and assistant response."""
        if self.db is not None:
            conv = await self.db.get(Conversation, session_id)
            # Ownership guard: knowing a session_id must not grant write access
            # (same rules as get_session / delete_session).
            if not authorize_session_write(conv, user_id):
                logger.warning(
                    "Refusing commit_interaction for session %s — ownership mismatch",
                    session_id,
                )
                return
            await self._commit_interaction_internal(session_id, user_content, assistant_content, metadata)
        else:
            async with async_db_session() as db:
                svc = AsyncHistoryService(db)
                await svc.commit_interaction(
                    session_id, user_content, assistant_content, metadata, user_id=user_id
                )

    async def save_interaction(
        self,
        session_id: str,
        user_content: str,
        assistant_content: str,
    ) -> None:
        """Atomically persist a user+assistant pair in a single transaction.

        Unlike two sequential save_message() calls (each with its own commit),
        this method adds both rows and commits once. If the commit fails
        (locked / IntegrityError) neither row persists — no orphan user row.
        """
        await self._save_interaction_internal(session_id, user_content, assistant_content)

    async def _save_interaction_internal(
        self,
        session_id: str,
        user_content: str,
        assistant_content: str,
        metadata: Optional[dict] = None,
    ) -> None:
        import anyio
        for attempt in range(3):
            try:
                if user_content:
                    self.db.add(
                        Message(
                            conversation_id=session_id,
                            role="user",
                            content=user_content,
                            context_receipt=metadata,
                            created_at=datetime.now(timezone.utc),
                        )
                    )
                if assistant_content:
                    self.db.add(
                        Message(
                            conversation_id=session_id,
                            role="assistant",
                            content=assistant_content,
                            created_at=datetime.now(timezone.utc),
                        )
                    )
                if user_content or assistant_content:
                    conv = await self.db.get(Conversation, session_id)
                    if conv:
                        conv.updated_at = datetime.now(timezone.utc)
                await self.db.commit()
                return
            except Exception as e:
                if "locked" in str(e).lower() and attempt < 2:
                    await anyio.sleep(0.1 * (attempt + 1))
                    await self.db.rollback()
                    continue
                await self.db.rollback()
                raise

    async def _commit_interaction_internal(
        self,
        session_id: str,
        user_content: str,
        assistant_content: str,
        metadata: Optional[dict] = None,
    ) -> None:
        # #915 atomic: single transaction for the user+assistant pair so that a
        # failure on the second insert cannot leave an orphan user row.
        await self._save_interaction_internal(
            session_id, user_content, assistant_content, metadata
        )

    async def get_or_create_conversation(
        self,
        session_id: str,
        user_id: Optional[str] = None,
    ) -> Conversation:
        conv, _created = await self.get_or_create_conversation_with_created(
            session_id, user_id=user_id
        )
        return conv

    async def _lock_anonymous_admission(self) -> None:
        """F406：串行化匿名会话的总量准入（COUNT 检查 + 新建行插入）。

        只对 PostgreSQL 生效；锁是事务级的，覆盖到调用方紧随其后的
        ``commit()`` / ``rollback()``。重试循环每次进入新事务都会重新获取
        （advisory xact lock 对同一会话可重入）。
        """
        if _bind_dialect(self.db) != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ANON_ADMISSION_LOCK_KEY}
        )

    async def get_or_create_conversation_with_created(
        self,
        session_id: str,
        user_id: Optional[str] = None,
    ) -> tuple[Conversation, bool]:
        """Return ``(conversation, created)``.

        ``created`` is True only when this call inserted the row. A concurrent
        first-message loser re-SELECTs the winner and must treat that as
        existing (do not emit the winner's ``owner_token``).
        """
        import anyio
        owner = None if _is_anonymous(user_id) else user_id
        # SEC-08：新建匿名会话时生成 owner_token。认证会话（owner 非空）不需要。
        # SQL bind stores only a digest; the creating request receives the
        # one-time raw value through _issued_owner_token.
        new_owner_token = secrets.token_urlsafe(32) if owner is None else None
        for attempt in range(3):
            try:
                if owner is None:
                    # F406：匿名准入先取串行化锁，再做存在性 SELECT / INSERT / COUNT。
                    await self._lock_anonymous_admission()
                # #618-8: 不 selectinload messages —— 唯一直接消费方（Pi 流
                # chat.py）只读取 owner_token；需要消息快照的 load_context
                # 通过 _get_or_create_with_messages 显式补载。与 #525
                # get_session_meta 的降载同族：避免每次轮询/建会话都付出
                # O(messages) 的全量水合成本。
                stmt = select(Conversation).where(Conversation.id == session_id)
                result = await self.db.execute(stmt)
                conv = result.scalar_one_or_none()
                if conv:
                    return conv, False

                conv = Conversation(
                    id=session_id,
                    user_id=owner,
                    owner_token=new_owner_token,
                    title="新对话",
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
                self.db.add(conv)
                await self.db.flush()
                evicted = await self._enforce_cap(owner, owner_token=new_owner_token)
                await self.db.commit()
                # #522: cap-evicted sessions must go through the clear_session
                # protocol (cancel in-flight turn + reclaim session data), NOT a
                # bare delete. Runs AFTER the evicting transaction committed so a
                # failed create (rolled back below) never tears down a session
                # whose row survived.
                for evicted_id in evicted:
                    await self._run_eviction_protocol(evicted_id)
                # 提交后重新 SELECT：返回事务收敛后的行（并发 cap 驱逐等状态的
                # 最新视图）。同样不加载 messages —— 需要消息的调用方显式补载。
                result = await self.db.execute(stmt)
                created_conversation = result.scalar_one()
                setattr(created_conversation, "_issued_owner_token", new_owner_token)
                return created_conversation, True
            except Exception as e:
                # SEC-10 (deep-audit round 3): two concurrent first-messages for
                # the same session both see "absent", both INSERT, and the loser
                # gets a PRIMARY KEY IntegrityError — previously unhandled here
                # (only "locked" strings were retried), surfacing as an HTTP 500
                # on double-submit. The standard upsert pattern: on integrity
                # conflict, roll back and re-SELECT the winner's row.
                from sqlalchemy.exc import IntegrityError

                is_conflict = isinstance(e, IntegrityError) or (
                    isinstance(e, Exception) and "integrityerror" in str(type(e).__name__).lower()
                )
                is_locked = "locked" in str(e).lower()
                # A denied admission follows flush but precedes commit. Do
                # not leave the rejected row available to a caller's later
                # commit; rollback is required for non-retryable errors too.
                await self.db.rollback()
                if (is_conflict or is_locked) and attempt < 2:
                    await anyio.sleep(0.1 * (attempt + 1))
                    continue
                raise

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        tool_calls=None,
        tool_result=None,
        tool_call_id=None,
        reasoning_content: Optional[str] = None,
        attachments: Optional[list] = None,
        context_receipt: Optional[dict] = None,
    ) -> Optional[int]:
        """保存消息；G36（ADR-0291）加性 ``attachments``（有界元数据，非字节）；
        G43（ADR-0295）加性 ``context_receipt``（有界回执摘要，非全文）。

        返回消息 id（G36 证据绑定需要；旧调用方忽略返回值，兼容）。
        """
        import anyio
        for attempt in range(3):
            try:
                msg = Message(
                    conversation_id=session_id,
                    role=role,
                    content=content,
                    reasoning_content=reasoning_content,
                    tool_calls=tool_calls,
                    tool_call_id=tool_call_id,
                    tool_result=tool_result,
                    attachments=attachments,
                    context_receipt=context_receipt,
                    created_at=datetime.now(timezone.utc),
                )
                self.db.add(msg)
                conv = await self.db.get(Conversation, session_id)
                if conv:
                    conv.updated_at = datetime.now(timezone.utc)
                await self.db.commit()
                return int(msg.id) if msg.id is not None else None
            except Exception as e:
                if "locked" in str(e).lower() and attempt < 2:
                    await anyio.sleep(0.1 * (attempt + 1))
                    await self.db.rollback()
                    continue
                await self.db.rollback()
                raise

    async def update_title(self, session_id: str, title: str) -> None:
        conv = await self.db.get(Conversation, session_id)
        if conv:
            conv.title = title[:200]
            await self.db.commit()

    async def list_sessions(
        self,
        limit: int = MAX_SESSIONS,
        user_id: Optional[str] = None,
        offset: int = 0,
    ) -> list[Conversation]:
        """匿名调用方拿不到列表；认证用户只看自己的会话。"""
        if _is_anonymous(user_id):
            return []
        stmt = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .offset(offset)
            .limit(limit)
        )
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def count_sessions(self, user_id: Optional[str] = None) -> int:
        """Count the same owner-only scope used by list_sessions."""
        if _is_anonymous(user_id):
            return 0
        return int((await self.db.execute(
            select(func.count()).select_from(Conversation).where(
                Conversation.user_id == user_id
            )
        )).scalar_one())

    @staticmethod
    def _authorize(
        conv: Optional[Conversation],
        user_id: Optional[str],
        owner_token: Optional[str],
    ) -> Optional[Conversation]:
        """SEC-08/S31/S32 ownership predicate shared by ``get_session`` and
        ``get_session_meta`` so the guard semantics can never diverge.

        - 会话 user_id 已绑定：仅原用户可见（认证用户校验）
        - 会话 user_id IS NULL（匿名会话）：
          - owner_token 已设置：调用方必须提供匹配的 owner_token（SEC-08），
            否则视为不存在（防止 session_id 泄漏后被任意人读取）
          - owner_token IS NULL（#1109）：legacy 记录一律拒绝。旧 grandfather
            （知道 session_id 即可访问）是可枚举 IDOR——任何持有效 Bearer 的
            用户都能读/删这些会话与上传。迁移 g1109 已为存量行铸造随机
            owner_token；此处 fail-closed 兜底未迁移行（含并发窗口）。
        - 不存在或越权：均返回 None（统一处理为 404，避免存在性泄露）
        """
        if conv is None:
            return None
        if conv.user_id is None:
            # SEC-08：匿名会话。若 owner_token 已设置则要求调用方提供匹配值；
            # 常量时间比较防时序侧信道（owner_token_matches；#1711 起非 ASCII
            # 输入 fail-closed 而非 TypeError 500）。
            if conv.owner_token is None:
                # #1109: legacy NULL/NULL — fail closed.
                return None
            if not owner_token or not owner_token_matches(
                conv.owner_token, owner_token
            ):
                return None
            return conv
        if _is_anonymous(user_id):
            return None
        if conv.user_id != user_id:
            return None
        return conv

    async def get_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> Optional[Conversation]:
        """带所有权检查的会话取回（含消息集合，用于需要完整历史的调用方）。"""
        stmt = select(Conversation).where(Conversation.id == session_id)
        result = await self.db.execute(stmt)
        conv = self._authorize(result.scalar_one_or_none(), user_id, owner_token)
        if conv is None:
            return None
        messages = (await self.db.execute(select(Message).where(
            Message.conversation_id == session_id).order_by(Message.id.desc()).limit(1001))).scalars().all()
        from sqlalchemy.orm.attributes import set_committed_value
        conv.history_truncated = len(messages) > 1000
        set_committed_value(conv, "messages", list(reversed(messages[:1000])))
        return conv

    async def get_session_meta(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> Optional[Conversation]:
        """#525: 所有权守卫专用变体 —— 只取 Conversation 行（id/user_id/
        owner_token 等元数据列），绝不 selectinload messages 集合。

        守卫路径（verify_session_owner 及其 ~30 个调用点、任务中心 3s 轮询）
        只关心"存在且属于调用方"，为 O(messages) 的全行传输 + JSON 解码付费
        纯属浪费：会话越长每次轮询越重。返回的 Conversation 不带 .messages
        惰性加载（async 下会 MissingGreenlet），需要消息的调用方必须显式加载
        （见 chat.get_session_detail）。安全语义与 get_session 完全一致
        （共享 _authorize）。
        """
        stmt = select(Conversation).where(Conversation.id == session_id)
        result = await self.db.execute(stmt)
        conv = result.scalar_one_or_none()
        return self._authorize(conv, user_id, owner_token)

    async def delete_session(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> bool:
        """所有权检查后删除；返回是否真正删除（用于路由层决定 404 vs 204）。"""
        conv = await self.db.get(Conversation, session_id)
        if conv is None:
            return False
        if conv.user_id is not None:
            if _is_anonymous(user_id) or conv.user_id != user_id:
                return False
        else:
            # SEC-08：匿名会话删除同样受 owner_token 保护（与 get_session 对齐）。
            # #1109: legacy NULL/NULL rows are fail-closed here too — the old
            # grandfather comment was a latent trap for future internal
            # callers (all current call sites pre-guard via _authorize).
            if conv.owner_token is None:
                return False
            # #1711: 非 ASCII token fail-closed（见 owner_token_matches）。
            if not owner_token or not owner_token_matches(
                conv.owner_token, owner_token
            ):
                return False
        await self.db.delete(conv)
        await self.db.commit()
        return True

    async def delete_history(
        self,
        session_id: str,
        user_id: Optional[str] = None,
        owner_token: Optional[str] = None,
    ) -> bool:
        """HistoryStoreProtocol seam — 与 delete_session 同守卫（SEC-08）。"""
        return await self.delete_session(
            session_id, user_id=user_id, owner_token=owner_token)

    async def summarize_session_title(self, session_id: str) -> Optional[str]:
        """返回持久化标题；LLM 标题生成在 chat engine（`_generate_title`），
        store 层只做诚实读取，不在此新造生成路径。"""
        conv = await self.db.get(Conversation, session_id)
        return conv.title if conv else None

    async def _enforce_cap(
        self, user_id: Optional[str] = None, owner_token: Optional[str] = None
    ) -> list[str]:
        """会话数上限驱逐 —— 按 user 分桶（多租户隔离）。

        只统计并驱逐当前调用方自己桶内最旧的会话，因此其他用户新建会话绝不
        会驱逐另一用户的历史。匿名调用方按 SEC-08 的 ``owner_token`` 分桶：
        同一个 owner_token 下（同一匿名会话链）才共享 1000 槽；不同匿名用户
        各占自己的桶。NULL-token 的历史匿名会话（SEC-08 之前的旧记录）落在
        独立的 legacy 桶里，同样不会被新匿名会话驱逐。

        返回被驱逐的 session_id 列表（调用方在提交事务后执行
        clear_session 协议清理这些会话）。删除仍在当前事务内，与新建行原子
        生效；失败回滚时驱逐也一并回滚，不会发生"行还在、缓存已清"的撕裂。
        """
        if user_id is None:
            # New anonymous tokens are distinct capabilities, so enforce an
            # admission cap across the anonymous population without evicting
            # another anonymous owner's still-valid history.
            total_anonymous = (await self.db.execute(select(func.count()).select_from(Conversation).where(
                Conversation.user_id.is_(None)
            ))).scalar_one()
            if total_anonymous > MAX_SESSIONS:
                from app.core.errors import PlatformError, ErrorCategory
                raise PlatformError("anonymous session capacity exhausted", category=ErrorCategory.QUOTA)
        if user_id is not None:
            bucket = Conversation.user_id == user_id
        elif owner_token:
            bucket = (Conversation.user_id.is_(None)) & (
                Conversation.owner_token == owner_token
            )
        else:
            # legacy 匿名会话（SEC-08 之前签发，owner_token 为 NULL）
            bucket = (Conversation.user_id.is_(None)) & (
                Conversation.owner_token.is_(None)
            )
        total_result = await self.db.execute(
            select(func.count()).select_from(Conversation).where(bucket)
        )
        total = total_result.scalar_one()
        if total <= MAX_SESSIONS:
            return []
        overflow = total - MAX_SESSIONS
        stmt = (
            select(Conversation)
            .where(bucket)
            .order_by(Conversation.updated_at.asc())
            .limit(overflow)
        )
        result = await self.db.execute(stmt)
        oldest = result.scalars().all()
        evicted: list[str] = []
        for conv in oldest:
            evicted.append(conv.id)
            await self.db.delete(conv)
        # No commit here — caller commits
        return evicted

    async def _run_eviction_protocol(self, session_id: str) -> None:
        """#522: cap 驱逐必须走 clear_session 协议，而不是裸 delete。

        RedisSessionStore.cleanup_idle_sessions 走的是完整 clear_session
        （取消在途 turn + 回收 session-data/disk）；此前的 _enforce_cap 裸
        delete 绕过了它 —— 被驱逐会话的在途 turn 之后写 Message 时 Postgres
        FK IntegrityError 被 _save_msg_async 的宽 except 静默吞掉，历史静默
        丢失。这里的协议：置 clearing 标记（抑制在途 turn 的 DB 写）→ 取消并
        有界 quiesce 在途 turn → 回收 session-data（Redis 键 + 盘上 mapspec/
        checkpoint）→ 清标记。调用方必须在该会话的驱逐事务提交之后再调用，
        保证失败的 create 回滚驱逐时不会先清掉还在的会话状态。每一步独立
        容错：Redis 抖动 / 引擎未初始化都不能让会话创建失败。
        """
        try:
            from app.services.chat.execution_engine import ChatExecutionEngine

            # 标记是 class 级共享的（#407）：任一引擎实例的 _save_msg_async /
            # _reject_if_clearing 都会读到，在途 turn 的写被抑制而非撞 FK。
            ChatExecutionEngine._clearing_sessions.add(session_id)
            try:
                import asyncio as _asyncio
                from app.services.session_data import session_data_manager
                await _asyncio.wait_for(
                    session_data_manager.set_session_clearing(session_id),
                    timeout=2.0,
                )
            except Exception as e:  # noqa: BLE001 - marker is best-effort
                logger.warning("cap eviction: clearing marker publish failed: %s", e)
            try:
                # E-2（#893）：经 services 层持有器取 engine（此前反向
                # import api 路由模块拿 chat.engine）
                from app.services.chat.engine_instance import try_get_chat_engine

                engine = try_get_chat_engine()
                if engine is not None:
                    await engine.cancel_inflight_turn(session_id)
            except Exception as e:  # noqa: BLE001 清理失败不阻断会话创建
                logger.warning(
                    "cap eviction: in-flight turn cancellation failed for %s: %s",
                    session_id, e,
                )
            try:
                from app.services.session_data import session_data_manager

                await session_data_manager.clear_session(session_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "cap eviction: session-data cleanup failed for %s: %s",
                    session_id, e,
                )
        finally:
            from app.services.chat.execution_engine import ChatExecutionEngine

            ChatExecutionEngine._clearing_sessions.discard(session_id)
