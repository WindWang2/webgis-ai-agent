"""lease 文件（advisory flock 互斥令牌）的 inode 安全原语（F398 follow-up）。

F398 把 release 改成只 ``LOCK_UN`` + close、锁文件常驻，堵住了「unlink 后
close 之间同路径出现新 inode → 双持有者」的窗口。代价是 lease 键按
proposal / snapshot 逐个生成（``g10p-{id}-exec`` / ``-adopt``、
``<snapshot>.json.resume-lease``），文件只增不减、每次目录 glob 都要遍历。
回收重新打开同一个窗口，所以回收与获取两端都必须 inode 安全：

- **回收**（:func:`reclaim_lease_file`）：``open`` 不带 ``O_CREAT`` →
  ``LOCK_EX | LOCK_NB`` 成功（此刻无人持有）→ 复核 ``fstat(fd).st_ino ==
  stat(path).st_ino``（路径仍指向我们锁住的 inode）→ **持锁** unlink → close。
- **获取**（:func:`acquire_lease_fd`）：``flock`` 成功后同样复核 inode，不等
  则 close 重试。少了这一步，回收方 unlink 之后再在旧 inode 上抢到锁的
  acquire 会自认持有租约（路径已不存在），而下一个 ``open(O_CREAT)`` 又在
  新 inode 上加锁成功——同路径双持有者，正是 F398 的原始窗口。

一律非阻塞。``fcntl`` 不可用的平台（Windows）由调用方把 ``ImportError``
如实转成「advisory file locks unavailable」。
"""
from __future__ import annotations

import os
from typing import Optional

#: acquire 遇到 inode 漂移（锁住的是刚被回收的旧 inode）时的重试次数。
_LEASE_ACQUIRE_RETRIES = 4


def _path_inode(path: str) -> Optional[int]:
    try:
        return os.stat(path).st_ino
    except OSError:
        return None


def acquire_lease_fd(path: str, *, retries: int = _LEASE_ACQUIRE_RETRIES) -> Optional[int]:
    """获取 lease：成功返回持锁 fd（调用方负责 close）；被他人持有 → None。

    inode 漂移时重试，重试耗尽也返回 ``None``（调用方按「已在运行」处理）。
    无 ``fcntl`` 时 ``ImportError`` 原样抛出。
    """
    import fcntl

    for _ in range(max(1, int(retries))):
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        if os.fstat(fd).st_ino == _path_inode(path):
            return fd
        # 路径已指向别的 inode（或已不存在）：锁住的是被回收的旧 inode，重来。
        os.close(fd)
    return None


def reclaim_lease_file(path: str) -> bool:
    """回收一个**此刻无人持有**的 lease 文件（inode 安全）；返回是否已删除。

    任何不确定（文件不存在 / 被持有 / 路径已换成别的 inode / unlink 失败 /
    无 ``fcntl``）都不删，返回 ``False``。
    """
    try:
        import fcntl
    except ImportError:
        return False
    try:
        fd = os.open(path, os.O_RDWR)  # 不带 O_CREAT：只回收已存在的文件
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    try:
        if os.fstat(fd).st_ino != _path_inode(path):
            # 路径已被换成别的 inode（可能正被其持有者使用）：不动它。
            return False
        try:
            os.unlink(path)
            return True
        except OSError:
            return False
    finally:
        os.close(fd)
