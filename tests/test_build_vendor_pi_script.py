"""scripts/build-vendor-pi.sh 行为锁定（ADR-0326 WP2，goal P5）。

上游 `npm run build` 首段 `generate-models --strict` 联网抓六个模型目录且
无超时/无重试；宿主脚本默认走仓库内缓存（vendor-build-cache/models/<key>）
+ 上游官方 `build:offline` 通道。本文件以 **bash -n + 沙盒桩 npm/node** 锁
四条行为契约（不跑真实 npm 构建，秒级）：

1. 缓存命中 → `build:offline`、零联网（桩 npm 对 `run build` 直接 exit 99
   双保险）、data 目录被 seed、manifest 记 ``model_data_mode=cache``；
2. 缓存缺失 + 断网（探针失败）→ **非零退出**并打印「模型目录不可用」，
   绝不静默跳过、绝不落占位数据；
3. 缓存缺失 + 联网 → `npm run build` 一次、收割缓存（SHA256SUMS + 数据文件）；
4. 缓存损坏 → 诚实按 miss 处理（断网时同样非零退出，不用坏缓存装绿）。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "build-vendor-pi.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("git") is None,
    reason="behavior tests need bash + git on PATH",
)


def _sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _sandbox_pin(sandbox: SimpleNamespace, *, length: int = 12) -> str:
    out = subprocess.run(
        ["git", "-C", str(sandbox.repo / "vendor/pi"), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()[:length]


def _sandbox_aggregator_sha(sandbox: SimpleNamespace) -> str:
    return hashlib.sha256(
        (sandbox.repo / "vendor/pi/packages/ai/src/models.generated.ts").read_bytes()
    ).hexdigest()


def _write_source(cache_dir: Path, sandbox: SimpleNamespace, *, pin: str,
                  aggregator: str | None = None, source: str = "online-harvest") -> None:
    """写 ADR-0366 来源指纹（与 build-vendor-pi.sh harvest 同构）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    agg = aggregator if aggregator is not None else _sandbox_aggregator_sha(sandbox)
    cache_dir.joinpath("SOURCE").write_text(
        f"pin={pin}\n"
        f"describe=fixture\n"
        f"aggregator_sha256={agg}\n"
        f"lockfile_sha256=none\n"
        f"source={source}\n"
        f"created_at=2026-12-30T00:00:00Z\n",
        encoding="utf-8",
    )


def _write_cache(cache_dir: Path, files: dict[str, str]) -> None:
    """写缓存文件 + 宿主自校验和（与 build-vendor-pi.sh harvest 同构）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, content in files.items():
        (cache_dir / name).write_text(content, encoding="utf-8")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        lines.append(f"{digest}  {name}")
    (cache_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


NPM_STUB = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    set -u
    LOG="${NPM_LOG:?}"
    echo "$*" >> "$LOG"
    case "$1" in
      ci|install)
        mkdir -p node_modules
        printf '{}'\\n > node_modules/.package-lock.json
        exit 0 ;;
    esac
    case "$1 $2" in
      "run build:offline")
        if [[ "${STUB_OFFLINE_EXIT:-0}" != "0" ]]; then
          echo "stub: offline build failed on purpose" >&2
          exit "${STUB_OFFLINE_EXIT}"
        fi
        mkdir -p packages/coding-agent/dist/bundle packages/coding-agent/dist
        echo "//offline bundle" > packages/coding-agent/dist/bundle/rpc-entry.js
        echo "//offline dist" > packages/coding-agent/dist/rpc-entry.js
        exit 0 ;;
      "run build")
        if [[ "${STUB_ALLOW_ONLINE:-0}" != "1" ]]; then
          echo "STUB FORBIDDEN: npm run build (online chain) must not run in cache/offline mode" >&2
          exit 99
        fi
        mkdir -p packages/ai/src/providers/data packages/coding-agent/dist/bundle packages/coding-agent/dist
        printf '{}'\\n > packages/ai/src/providers/data/.manifest.json
        printf 'alpha-data\\n' > packages/ai/src/providers/data/alpha.json
        printf 'beta-data\\n' > packages/ai/src/providers/data/beta.json
        echo "//online bundle" > packages/coding-agent/dist/bundle/rpc-entry.js
        echo "//online dist" > packages/coding-agent/dist/rpc-entry.js
        exit 0 ;;
      *)
        exit 0 ;;
    esac
    """
)

#: 桩 node：带探针标记的调用按 STUB_PROBE_EXIT 退出（0=可达 1=断网，默认断网
#: —— 缓存命中路径根本不该探网）；其余交给真 node（--version 等）。
NODE_STUB_TMPL = """#!/usr/bin/env bash
for arg in "$@"; do
  if [[ "$arg" == *PI_VENDOR_MODEL_DATA_PROBE* ]]; then
    exit "${STUB_PROBE_EXIT:-1}"
  fi
done
exec @REAL_NODE@ "$@"
"""


@pytest.fixture()
def sandbox(tmp_path: Path) -> SimpleNamespace:
    """最小宿主仓沙盒：脚本副本 + 假 vendor/pi git 仓 + 桩 PATH（显式 env）。"""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, repo / "scripts" / "build-vendor-pi.sh")

    vendor = repo / "vendor" / "pi"
    vendor.mkdir(parents=True)
    (vendor / "package.json").write_text('{"name": "pi"}\n', encoding="utf-8")
    (vendor / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    aggregator = vendor / "packages" / "ai" / "src"
    aggregator.mkdir(parents=True)
    (aggregator / "models.generated.ts").write_text(
        "// aggregator fixture\n", encoding="utf-8"
    )
    # submodule 形态检查 + rev-parse 都需要 git 事实
    subprocess.run(["git", "init", "-q", str(vendor)], check=True)
    subprocess.run(
        ["git", "-C", str(vendor), "-c", "user.name=t", "-c", "user.email=t@t",
         "commit", "--allow-empty", "-q", "-m", "pin"],
        check=True,
    )
    (vendor / "node_modules").mkdir()  # 跳过安装段（不在本文件职责内）
    # npm 安装标记（mtime 晚于 lockfile → 安装树视为新鲜）
    (vendor / "node_modules" / ".package-lock.json").write_text("{}", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "npm").write_text(NPM_STUB, encoding="utf-8")
    (bin_dir / "npm").chmod(0o755)
    real_node = shutil.which("node") or "node"
    (bin_dir / "node").write_text(
        NODE_STUB_TMPL.replace("@REAL_NODE@", real_node), encoding="utf-8"
    )
    (bin_dir / "node").chmod(0o755)

    return SimpleNamespace(repo=repo, bin_dir=bin_dir, npm_log=tmp_path / "npm_calls.log")


def _env(sandbox: SimpleNamespace, **extra: str) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if k not in ("PI_VENDOR_MODEL_DATA_ONLINE",)
    }
    env["PATH"] = f"{sandbox.bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["NPM_LOG"] = str(sandbox.npm_log)
    env.update(extra)
    return env


def _run(sandbox: SimpleNamespace, *args: str, **stub_env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["bash", str(sandbox.repo / "scripts" / "build-vendor-pi.sh"), *args],
        cwd=sandbox.repo,
        env=_env(sandbox, **stub_env),
        capture_output=True,
        timeout=120,
    )


def _npm_lines(sandbox: SimpleNamespace) -> list[str]:
    if not sandbox.npm_log.exists():
        return []
    return [line.strip() for line in sandbox.npm_log.read_text().splitlines() if line.strip()]


def _cache_dir(sandbox: SimpleNamespace) -> Path:
    """ADR-0366 复合命名空间：<agg16>-p<pin12>。"""
    aggregator = sandbox.repo / "vendor/pi/packages/ai/src/models.generated.ts"
    key = _sha16(aggregator)
    return sandbox.repo / "vendor-build-cache" / "models" / f"{key}-p{_sandbox_pin(sandbox)}"


def _legacy_cache_dir(sandbox: SimpleNamespace) -> Path:
    aggregator = sandbox.repo / "vendor/pi/packages/ai/src/models.generated.ts"
    return sandbox.repo / "vendor-build-cache" / "models" / _sha16(aggregator)


def _manifest(sandbox: SimpleNamespace) -> dict:
    return json.loads(
        (sandbox.repo / "vendor/pi/.build-manifest.json").read_text(encoding="utf-8")
    )


def test_script_passes_bash_n() -> None:
    proc = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True)
    assert proc.returncode == 0, proc.stderr.decode()


def test_cache_hit_builds_offline_without_network(sandbox: SimpleNamespace) -> None:
    files = {
        "alpha.json": "alpha-data\n",
        "beta.json": "beta-data\n",
        ".manifest.json": "{}\n",
    }
    _write_cache(_cache_dir(sandbox), files)
    _write_source(_cache_dir(sandbox), sandbox, pin=_sandbox_pin(sandbox, length=40))

    proc = _run(sandbox)

    assert proc.returncode == 0, proc.stderr.decode()
    lines = _npm_lines(sandbox)
    assert "run build:offline" in lines
    assert "run build" not in lines, "cache hit must never run the online chain"
    data_dir = sandbox.repo / "vendor/pi/packages/ai/src/providers/data"
    for name, content in files.items():
        assert (data_dir / name).read_text() == content, "cache must be seeded verbatim"
    manifest = _manifest(sandbox)
    assert manifest["model_data_mode"] == "cache"
    assert manifest["model_data_cache_key"] == _cache_dir(sandbox).name
    assert manifest["model_data_source_pin"] == _sandbox_pin(sandbox, length=40)


def test_cache_missing_and_offline_fails_with_reason(sandbox: SimpleNamespace) -> None:
    proc = _run(sandbox)  # 无缓存 + 探针桩默认断网

    assert proc.returncode != 0, "cache miss + offline must fail loudly"
    err = proc.stderr.decode()
    assert "模型目录不可用" in err and "放置缓存" in err
    lines = _npm_lines(sandbox)
    assert "run build" not in lines and "run build:offline" not in lines


def test_cache_missing_online_builds_and_harvests(sandbox: SimpleNamespace) -> None:
    proc = _run(sandbox, STUB_PROBE_EXIT="0", STUB_ALLOW_ONLINE="1")

    assert proc.returncode == 0, proc.stderr.decode()
    lines = _npm_lines(sandbox)
    assert "run build" in lines, "online path must go through the upstream chain once"
    assert "run build:offline" not in lines
    cache = _cache_dir(sandbox)
    for name in ("alpha.json", "beta.json", ".manifest.json", "SHA256SUMS", "SOURCE"):
        assert (cache / name).is_file(), f"harvest must persist {name}"
    sums = (cache / "SHA256SUMS").read_text()
    assert "alpha.json" in sums and ".manifest.json" in sums
    src = (cache / "SOURCE").read_text()
    assert f"pin={_sandbox_pin(sandbox, length=40)}" in src, "harvest must record provenance pin"
    assert _manifest(sandbox)["model_data_mode"] == "online"


def test_corrupted_cache_is_honest_miss_not_silent_reuse(sandbox: SimpleNamespace) -> None:
    _write_cache(_cache_dir(sandbox), {"alpha.json": "good\n", ".manifest.json": "{}\n"})
    _write_source(_cache_dir(sandbox), sandbox, pin=_sandbox_pin(sandbox))
    # 缓存文件被篡改 → sha256sum -c 必失败
    (_cache_dir(sandbox) / "alpha.json").write_text("tampered\n", encoding="utf-8")

    proc = _run(sandbox)  # 探针桩默认断网

    assert proc.returncode != 0, "corrupted cache + offline must fail, not fake-green"
    assert "模型目录不可用" in proc.stderr.decode()
    data_dir = sandbox.repo / "vendor/pi/packages/ai/src/providers/data"
    assert not (data_dir / "alpha.json").exists(), "tampered cache must never be seeded"


# ── ADR-0366：缓存来源绑定（键同来源异拒绝复用） ──────────────────────────


def test_legacy_entry_without_source_is_refused(sandbox: SimpleNamespace) -> None:
    """ADR-0326 时代的遗留条目（只有 SHA256SUMS，无 SOURCE）→ 拒绝，不静默供给。"""
    _write_cache(
        _legacy_cache_dir(sandbox),
        {"alpha.json": "alpha-data\n", ".manifest.json": "{}\n"},
    )

    proc = _run(sandbox)  # 探针桩默认断网

    assert proc.returncode != 0, "legacy provenance-less entry must be refused offline"
    err = proc.stderr.decode()
    assert "模型目录不可用" in err
    assert "without provenance SOURCE" in err, "typed refusal reason must surface"
    data_dir = sandbox.repo / "vendor/pi/packages/ai/src/providers/data"
    assert not (data_dir / "alpha.json").exists(), "legacy entry must never be seeded"


def test_legacy_entry_with_matching_pin_source_migrates_and_hits(sandbox: SimpleNamespace) -> None:
    """遗留条目 + SOURCE pin 与当前 pin 一致 → 迁移进复合命名空间并命中。"""
    legacy = _legacy_cache_dir(sandbox)
    files = {"alpha.json": "alpha-data\n", ".manifest.json": "{}\n"}
    _write_cache(legacy, files)
    _write_source(legacy, sandbox, pin=_sandbox_pin(sandbox, length=40))

    proc = _run(sandbox)

    assert proc.returncode == 0, proc.stderr.decode()
    comp = _cache_dir(sandbox)
    assert (comp / "SOURCE").is_file(), "migration must carry SOURCE into composite namespace"
    assert (comp / "alpha.json").read_text() == "alpha-data\n"
    lines = _npm_lines(sandbox)
    assert "run build:offline" in lines and "run build" not in lines
    assert _manifest(sandbox)["model_data_cache_key"] == comp.name


def test_same_key_different_pin_source_is_refused(sandbox: SimpleNamespace) -> None:
    """键同来源异（同一聚合器 digest，SOURCE 记别的 pin）→ 拒绝复用旧数据。"""
    files = {"alpha.json": "stale-data\n", ".manifest.json": "{}\n"}
    _write_cache(_legacy_cache_dir(sandbox), files)
    _write_source(
        _legacy_cache_dir(sandbox), sandbox,
        pin="0" * 40,  # 另一个 pin 的收获
    )

    proc = _run(sandbox)  # 探针桩默认断网

    assert proc.returncode != 0, "cross-pin provenance must be refused offline"
    err = proc.stderr.decode()
    assert "provenance mismatch" in err, "typed refusal must name the pin mismatch"
    data_dir = sandbox.repo / "vendor/pi/packages/ai/src/providers/data"
    assert not (data_dir / "alpha.json").exists(), "stale-pin data must never be seeded"


def test_same_key_different_aggregator_digest_is_refused(sandbox: SimpleNamespace) -> None:
    """SOURCE 聚合器摘要与当前聚合器实算不一致 → 拒绝（聚合器漂移防线）。"""
    files = {"alpha.json": "alpha-data\n", ".manifest.json": "{}\n"}
    _write_cache(_legacy_cache_dir(sandbox), files)
    _write_source(
        _legacy_cache_dir(sandbox), sandbox,
        pin=_sandbox_pin(sandbox, length=40),
        aggregator="f" * 64,
    )

    proc = _run(sandbox)

    assert proc.returncode != 0
    assert "aggregator digest drift" in proc.stderr.decode()


def test_unknown_argument_rejected(sandbox: SimpleNamespace) -> None:
    proc = _run(sandbox, "--bogus")
    assert proc.returncode == 2
    assert "unknown argument" in proc.stderr.decode()


def test_stale_install_tree_triggers_npm_ci(sandbox: SimpleNamespace) -> None:
    # pin 变更后 checkout 刷新 lockfile（mtime 更新），安装树还是旧 lockfile
    # 的产物 → 必须自动 npm ci（v1.7.0→v1.8.0 durable 新增 pi-images 依赖时
    # 旧树缺包的实证教训）。seed 缓存使构建段走离线通道。
    _write_cache(
        _cache_dir(sandbox),
        {"alpha.json": "alpha-data\n", ".manifest.json": "{}\n"},
    )
    _write_source(_cache_dir(sandbox), sandbox, pin=_sandbox_pin(sandbox, length=40))
    lock = sandbox.repo / "vendor/pi/package-lock.json"
    nm_marker = sandbox.repo / "vendor/pi/node_modules/.package-lock.json"
    # lockfile 比 node_modules/.package-lock.json 新 10s（mtime 秒级粒度，显式错开）
    nm_mtime = int(nm_marker.stat().st_mtime)
    os.utime(lock, (nm_mtime + 10, nm_mtime + 10))

    proc = _run(sandbox)
    assert proc.returncode == 0, proc.stderr.decode()
    lines = _npm_lines(sandbox)
    assert any(x == "ci" or x.startswith("ci ") for x in lines), "stale tree must run npm ci"

    # ci 后安装标记刷新 → 第二遍不再安装（lockfile 挪回过去，模拟时间前进）
    sandbox.npm_log.write_text("", encoding="utf-8")
    nm_mtime2 = int(nm_marker.stat().st_mtime)
    os.utime(lock, (nm_mtime2 - 10, nm_mtime2 - 10))
    proc2 = _run(sandbox)
    assert proc2.returncode == 0, proc2.stderr.decode()
    lines2 = _npm_lines(sandbox)
    assert not any(x == "ci" or x.startswith("ci ") for x in lines2), "fresh tree must skip install"
