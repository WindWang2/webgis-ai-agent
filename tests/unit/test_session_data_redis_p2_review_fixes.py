"""Regression tests for review-swarm P2 findings in session_data_redis.py.

Covers:
- update_layer_in_state: non-list ``layers`` / non-dict elements degrade to
  False instead of leaking AttributeError/TypeError.
- overwrite: a WatchError (concurrent get() recency bump / control-ref write)
  is retried instead of being swallowed as a failed Redis write.
- get_ref_descriptor fallback: a descriptor computed from a payload that an
  overwrite superseded must not be cached (stale shape + new revision).
"""
import asyncio
import json

import fakeredis.aioredis
import pytest
import redis.asyncio as aioredis

from app.services.session_data_redis import RedisSessionStore


def _store() -> RedisSessionStore:
    return RedisSessionStore(
        redis_url="redis://unused",
        redis=fakeredis.aioredis.FakeRedis(decode_responses=False),
    )


def _fc(n: int) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"n": i},
                "geometry": {
                    "type": "Point",
                    "coordinates": [116.0 + i * 0.001, 39.9],
                },
            }
            for i in range(n)
        ],
    }


# ── update_layer_in_state: malformed layers shape degrades ────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "layers_value",
    [{"id": "L1"}, ["not-a-dict"], 42],
    ids=["json-dict", "non-dict-element", "non-list-scalar"],
)
async def test_update_layer_in_state_malformed_layers_returns_false(layers_value):
    store = _store()
    sid = "sess-layer-shape"
    state_key = store._state_key(sid)
    await store._r.hset(state_key, "layers", json.dumps(layers_value))

    ok = await store.update_layer_in_state(sid, "L1", {"opacity": 0.5})

    assert ok is False
    # No write must be attempted for malformed state.
    assert json.loads(await store._r.hget(state_key, "layers")) == layers_value


# ── overwrite: WatchError is a retryable conflict, not a write failure ─────

class _WatchErrorOncePipe:
    def __init__(self, parent, inner):
        self._parent = parent
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self._inner.__aexit__(*exc)

    async def execute(self, *args, **kwargs):
        if self._parent.watch_errors == 0:
            self._parent.watch_errors += 1
            raise aioredis.WatchError("simulated concurrent modification")
        return await self._inner.execute(*args, **kwargs)


class _WatchErrorOnceRedis:
    """Delegates to fakeredis; the first pipeline EXEC raises WatchError."""

    def __init__(self, inner):
        self._inner = inner
        self.watch_errors = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def pipeline(self, *args, **kwargs):
        return _WatchErrorOncePipe(self, self._inner.pipeline(*args, **kwargs))


@pytest.mark.asyncio
async def test_overwrite_retries_watch_error_and_succeeds():
    raw = fakeredis.aioredis.FakeRedis(decode_responses=False)
    store = RedisSessionStore(redis_url="redis://unused", redis=raw)
    sid = "sess-overwrite-watch"
    ref = await store.store(sid, {"v": 1})

    wrapped = _WatchErrorOnceRedis(raw)
    store._r = wrapped

    ok = await store.overwrite(sid, ref, {"v": 2})

    assert wrapped.watch_errors == 1, "WatchError was not raised by the fixture"
    assert ok is True, "WatchError must be retried, not reported as a failed write"
    assert json.loads(await raw.get(store._data_key(sid, ref))) == {"v": 2}


# ── get_ref_descriptor fallback: never cache a superseded payload ──────────

@pytest.mark.asyncio
async def test_descriptor_fallback_does_not_cache_superseded_payload(monkeypatch):
    store = _store()
    sid = "sess-descriptor-race"
    ref = await store.store(sid, _fc(1))
    await store._r.delete(store._descriptor_key(sid, ref))

    from app.schemas import ref_descriptor

    orig_compute = ref_descriptor.compute_descriptor
    loop = asyncio.get_running_loop()
    calls = {"n": 0}

    def racing_compute(ref_id, data):
        calls["n"] += 1
        if calls["n"] == 1:
            # The fallback has already read the OLD payload; the overwrite
            # commits (new payload + revision, descriptor delete) before the
            # fallback gets to write its descriptor.
            fut = asyncio.run_coroutine_threadsafe(
                store.overwrite(sid, ref, _fc(3)), loop
            )
            fut.result(timeout=10)
        return orig_compute(ref_id, data)

    monkeypatch.setattr(ref_descriptor, "compute_descriptor", racing_compute)

    d = await store.get_ref_descriptor(sid, ref)

    assert calls["n"] >= 2, "stale fallback descriptor was not recomputed"
    assert d is not None
    assert d["feature_count"] == 3, "descriptor served from the superseded payload"
    assert d["content_revision"] == 2

    raw = await store._r.get(store._descriptor_key(sid, ref))
    assert raw is not None, "descriptor cache was not repopulated from the new payload"
    cached = json.loads(raw)
    assert cached["feature_count"] == 3, "stale shape metadata was cached"
    assert cached["content_revision"] == 2, "stale shape metadata carries the new revision"


# ── ref_exists: WatchError is a retryable conflict, not a missing ref ──────

@pytest.mark.asyncio
async def test_ref_exists_retries_watch_error_and_succeeds():
    raw = fakeredis.aioredis.FakeRedis(decode_responses=False)
    store = RedisSessionStore(redis_url="redis://unused", redis=raw)
    sid = "sess-ref-exists-watch"
    ref = await store.store(sid, {"v": 1})

    wrapped = _WatchErrorOnceRedis(raw)
    store._r = wrapped

    assert await store.ref_exists(sid, ref) is True
    assert wrapped.watch_errors == 1, "WatchError was not raised by the fixture"
    assert await raw.exists(store._data_key(sid, ref)) == 1


# ── commit_mapspec_state: invalid fields return False before any write ─────

@pytest.mark.asyncio
async def test_commit_mapspec_state_unserializable_field_returns_false():
    store = _store()
    sid = "sess-mapspec-invalid-payload"

    ok = await store.commit_mapspec_state(
        sid, {"valid": {"x": 1}, "invalid": object()},
    )

    assert ok is False
    state_key = store._state_key(sid)
    assert await store._r.hget(state_key, "valid") is None
    assert await store._r.hget(state_key, "invalid") is None


def _loads(raw):
    if isinstance(raw, bytes):
        raw = raw.decode()
    return json.loads(raw)


class _FencePipe:
    """Delegates to fakeredis. Records HSETs and whether EXEC committed them."""

    def __init__(self, parent, inner, record):
        self._parent = parent
        self._inner = inner
        self._record = record

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def hset(self, *args, **kwargs):
        mapping = kwargs.get("mapping")
        if mapping is not None:
            self._record["hset_mappings"].append(dict(mapping))
        return self._inner.hset(*args, **kwargs)

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self._inner.__aexit__(*exc)

    async def execute(self, *args, **kwargs):
        self._record["executed"] = True
        self._parent.exec_count += 1
        if self._parent.exec_count == 1 and self._parent.on_first_exec is not None:
            await self._parent.on_first_exec()
        result = await self._inner.execute(*args, **kwargs)
        self._record["committed"] = True
        self._parent.committed.extend(self._record["hset_mappings"])
        return result


class _FenceRedis:
    """fakeredis whose first pipeline EXEC can apply an external HSET first.

    ``committed`` is only HSET mappings whose EXEC returned (WatchError does
    not count). A retry that refuses the write never reaches EXEC.
    """

    def __init__(self, inner, on_first_exec=None):
        self._inner = inner
        self.on_first_exec = on_first_exec
        self.exec_count = 0
        self.committed: list = []
        self.attempts: list = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def pipeline(self, *args, **kwargs):
        record = {
            "hset_mappings": [],
            "executed": False,
            "committed": False,
        }
        self.attempts.append(record)
        return _FencePipe(
            self, self._inner.pipeline(*args, **kwargs), record,
        )


@pytest.mark.asyncio
async def test_commit_mapspec_state_no_conflict_returns_true():
    store = _store()
    sid = "sess-mapspec-fence-ok"
    ok = await store.commit_mapspec_state(sid, {"mapspec": {"v": 1}})
    assert ok is True
    stored = _loads(await store._r.hget(store._state_key(sid), "mapspec"))
    assert stored == {"v": 1}


@pytest.mark.asyncio
async def test_commit_mapspec_state_watch_error_does_not_clobber_newer_fields():
    """A concurrent HSET of mapspec between WATCH and EXEC must not be overwritten.

    First EXEC raises WatchError after the external write. The retry sees a
    different field pre-image and must return False without HSETing the stale
    pre_serialized mapspec (or a sibling field / merged layers).
    """
    raw = fakeredis.aioredis.FakeRedis(decode_responses=False)
    store = RedisSessionStore(redis_url="redis://unused", redis=raw)
    sid = "sess-mapspec-fence-lost"
    state_key = store._state_key(sid)
    await raw.hset(
        state_key,
        mapping={
            "mapspec": json.dumps({"v": 1}),
            "_cartographic_mutation_revision": json.dumps(1),
            "layers": json.dumps([{"id": "a", "visible": True}]),
        },
    )
    newer = json.dumps({"v": 9, "from": "set_map_state_fields"})

    async def _external_hset():
        # set_map_state_fields writes the hash with no WATCH.
        await raw.hset(state_key, "mapspec", newer)

    fence = _FenceRedis(raw, on_first_exec=_external_hset)
    store._r = fence

    ok = await store.commit_mapspec_state(
        sid,
        {
            "mapspec": {"v": 1, "stale": True},
            "_cartographic_mutation_revision": 2,
        },
        layer_op=("upsert", "b", {"visible": False}),
    )

    assert ok is False
    assert len(fence.attempts) == 2
    assert fence.attempts[0]["executed"] is True
    assert fence.attempts[0]["committed"] is False
    assert fence.attempts[1]["executed"] is False
    assert fence.attempts[1]["hset_mappings"] == []
    assert fence.committed == []
    assert _loads(await raw.hget(state_key, "mapspec")) == {
        "v": 9,
        "from": "set_map_state_fields",
    }
    assert _loads(await raw.hget(state_key, "_cartographic_mutation_revision")) == 1
    assert _loads(await raw.hget(state_key, "layers")) == [
        {"id": "a", "visible": True},
    ]


@pytest.mark.asyncio
async def test_commit_mapspec_state_retries_layer_merge_when_fields_unchanged():
    """WatchError from a layers-only write still re-reads and merges."""
    raw = fakeredis.aioredis.FakeRedis(decode_responses=False)
    store = RedisSessionStore(redis_url="redis://unused", redis=raw)
    sid = "sess-mapspec-fence-layers"
    state_key = store._state_key(sid)
    await raw.hset(
        state_key,
        mapping={
            "mapspec": json.dumps({"v": 1}),
            "layers": json.dumps([{"id": "a", "visible": True}]),
        },
    )

    async def _external_layers():
        await raw.hset(
            state_key,
            "layers",
            json.dumps([
                {"id": "a", "visible": True},
                {"id": "c", "source": "ws"},
            ]),
        )

    fence = _FenceRedis(raw, on_first_exec=_external_layers)
    store._r = fence

    ok = await store.commit_mapspec_state(
        sid,
        {"mapspec": {"v": 1, "committed": True}},
        layer_op=("upsert", "b", {"visible": False}),
    )

    assert ok is True
    assert fence.exec_count == 2
    assert fence.attempts[1]["committed"] is True
    assert _loads(await raw.hget(state_key, "mapspec")) == {
        "v": 1,
        "committed": True,
    }
    layers = _loads(await raw.hget(state_key, "layers"))
    assert [layer["id"] for layer in layers] == ["a", "c", "b"]
    assert layers[-1]["visible"] is False
