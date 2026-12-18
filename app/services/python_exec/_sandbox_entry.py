"""Standalone isolated subprocess entrypoint for user Python execution.

This script is executed via ``python -I -B _sandbox_entry.py <exec_spec> <meta_out>``.
It uses stdlib only and NEVER uses ``print()`` (enforced by ruff T20).
"""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import sys
import traceback
from typing import Optional


def _apply_posix_rlimits(timeout_s: int, rlimit_as_bytes: int) -> list[str]:
    warnings: list[str] = []
    if os.name == "nt":
        return warnings
    try:
        import resource
    except ImportError:
        return warnings

    cpu_soft = max(1, int(timeout_s) + 2)
    try:
        _, cpu_hard = resource.getrlimit(resource.RLIMIT_CPU)
        new_hard = cpu_hard if cpu_hard == resource.RLIM_INFINITY else min(cpu_hard, cpu_soft + 2)
        new_soft = cpu_soft if new_hard == resource.RLIM_INFINITY else min(cpu_soft, new_hard)
        resource.setrlimit(resource.RLIMIT_CPU, (new_soft, new_hard))
    except (OSError, ValueError) as exc:
        warnings.append(f"RLIMIT_CPU: {exc}")

    if rlimit_as_bytes > 0:
        try:
            _, as_hard = resource.getrlimit(resource.RLIMIT_AS)
            target_as = rlimit_as_bytes if as_hard == resource.RLIM_INFINITY else min(rlimit_as_bytes, as_hard)
            resource.setrlimit(resource.RLIMIT_AS, (target_as, as_hard))
        except (OSError, ValueError) as exc:
            warnings.append(f"RLIMIT_AS: {exc}")

    fsize_limit = 128 * 1024 * 1024
    try:
        _, fs_hard = resource.getrlimit(resource.RLIMIT_FSIZE)
        target_fs = fsize_limit if fs_hard == resource.RLIM_INFINITY else min(fsize_limit, fs_hard)
        resource.setrlimit(resource.RLIMIT_FSIZE, (target_fs, fs_hard))
    except (OSError, ValueError) as exc:
        warnings.append(f"RLIMIT_FSIZE: {exc}")
    return warnings


def _sanitize_sys_path(workspace_root: Path, repo_root: Path, run_tmp_dir: Path) -> None:
    sandbox_dir = Path(os.path.realpath(__file__)).parent
    forbidden = {
        Path(os.path.realpath(repo_root)),
        sandbox_dir,
        sandbox_dir.parent,
        sandbox_dir.parent.parent,
        Path(os.path.realpath(run_tmp_dir)),
    }
    cleaned: list[str] = []
    seen: set[str] = set()
    for entry in sys.path:
        if not entry or entry == ".":
            continue
        try:
            resolved = Path(os.path.realpath(entry))
        except OSError:
            continue
        if resolved in forbidden:
            continue
        norm = str(resolved)
        if norm not in seen:
            seen.add(norm)
            cleaned.append(entry)
    ws_str = str(Path(os.path.realpath(workspace_root)))
    sys.path[:] = [ws_str, *cleaned]


def _redact_text(text: str, run_tmp_dir: str, repo_root: str, workspace_root: str) -> str:
    out = text
    for needle, replacement in (
        (run_tmp_dir, "<tmp>"),
        (repo_root, "<repo>"),
        (workspace_root, "<workspace>"),
    ):
        if needle:
            out = out.replace(needle, replacement)
            out = out.replace(needle.replace("\\", "/"), replacement)
    return out


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue


def _to_json_safe(value: object, *, depth: int = 0) -> object:
    if depth > 8:
        return str(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    cls_name = type(value).__name__
    if cls_name in ("NaTType", "NAType"):
        return None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, Decimal):
        fval = float(value)
        return None if (math.isnan(fval) or math.isinf(fval)) else fval
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value[:4096].decode("utf-8", errors="replace")

    mod = getattr(type(value), "__module__", "")
    if mod.startswith("numpy"):
        if hasattr(value, "item") and callable(getattr(value, "item")) and not hasattr(value, "shape"):
            return _to_json_safe(value.item(), depth=depth + 1)  # type: ignore[union-attr]
        if hasattr(value, "shape") and getattr(value, "ndim", 0) == 0 and hasattr(value, "item"):
            return _to_json_safe(value.item(), depth=depth + 1)  # type: ignore[union-attr]
        if hasattr(value, "tolist") and callable(getattr(value, "tolist")):
            return _to_json_safe(value.tolist(), depth=depth + 1)  # type: ignore[union-attr]

    if mod.startswith("pandas"):
        cls_name = type(value).__name__
        if cls_name == "DataFrame" and hasattr(value, "to_dict") and hasattr(value, "shape"):
            rows = value.head(200).to_dict(orient="records")  # type: ignore[union-attr]
            cols = [str(c) for c in getattr(value, "columns", [])]
            shape = list(getattr(value, "shape", (0, 0)))
            return {
                "columns": cols,
                "rows": _to_json_safe(rows, depth=depth + 1),
                "shape": shape,
                "truncated": bool(shape and shape[0] > 200),
            }
        if cls_name == "Series" and hasattr(value, "to_dict"):
            vals = value.head(200).to_dict()  # type: ignore[union-attr]
            total_len = len(value)  # type: ignore[arg-type]
            return {
                "name": str(getattr(value, "name", "")),
                "values": _to_json_safe(vals, depth=depth + 1),
                "length": total_len,
                "truncated": total_len > 200,
            }
        if cls_name == "NaTType":
            return None
        if hasattr(value, "isoformat") and callable(getattr(value, "isoformat")):
            return value.isoformat()  # type: ignore[union-attr]

    if isinstance(value, dict):
        return {
            str(k): _to_json_safe(v, depth=depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_to_json_safe(v, depth=depth + 1) for v in value]

    return str(value)


def _sizeof_summary(value: object) -> dict[str, object]:
    """Size summary WITHOUT invoking user code (exact builtins only)."""
    summary: dict[str, object] = {"bytes": None}
    # sys.getsizeof 会调用用户 __sizeof__；只对精确内置类型调用。
    if type(value) in (list, tuple, set, frozenset, dict, str, bytes):
        try:
            summary["bytes"] = int(sys.getsizeof(value))
        except Exception:  # noqa: BLE001 — 内省逐条容错
            summary["bytes"] = None
        try:
            summary["length"] = len(value)
        except Exception:  # noqa: BLE001
            summary["length"] = None
    return summary


def _collect_run_state(
    module_globals: dict[str, object],
    modules_before: set[str],
) -> dict[str, object]:
    """Post-exec introspection for the workbench state panel (ADR-0348 WP4).

    只提取名称 / 类型名 / 大小摘要 —— 绝不调用用户对象上的任何方法
    （repr/str/len 自定义实现会执行任意代码）。逐条 try/except 吞错，
    保证 meta 写入总能发生；上限 200 变量 / 100 包。
    """
    variables: list[dict[str, object]] = []
    for name, value in module_globals.items():
        if len(variables) >= 200:
            break
        # 用户可写 globals()[非字符串]=...；只接受精确 str，避免子类
        # startswith/__str__ 等 hook。
        if type(name) is not str or name.startswith("__"):
            continue
        if type(value) is type(sys) or value is sys:
            continue
        try:
            type_name = type.__getattribute__(type(value), "__name__")
            if type(type_name) is not str:
                type_name = ""
            entry: dict[str, object] = {
                "name": name[:128],
                "type": type_name[:64],
            }
            entry.update(_sizeof_summary(value))
            variables.append(entry)
        except Exception:  # noqa: BLE001 — 单条失败不拖垮整个 state
            continue

    packages: list[dict[str, object]] = []
    try:
        stdlib = getattr(sys, "stdlib_module_names", frozenset())
        if (
            type(stdlib) not in (frozenset, set, tuple, list)
            or not all(type(item) is str for item in stdlib)
        ):
            stdlib = frozenset()
        else:
            stdlib = frozenset(stdlib)
        imported_now = (
            {m for m in sys.modules.keys() if type(m) is str} - modules_before
            if type(sys.modules) is dict else set()
        )
        top_level: list[str] = []
        seen: set[str] = set()
        for mod in sorted(imported_now):
            top = mod.split(".", 1)[0]
            if top in seen or top in stdlib or top.startswith("_"):
                continue
            seen.add(top)
            top_level.append(top)
        for top in top_level:
            if len(packages) >= 100:
                break
            entry_pkg: dict[str, object] = {"name": top[:128], "version": None}
            try:
                from importlib import metadata

                entry_pkg["version"] = str(metadata.version(top))[:32]
            except Exception:  # noqa: BLE001 — 命名空间包/无 dist 元数据：留空
                entry_pkg["version"] = None
            packages.append(entry_pkg)
    except Exception:  # noqa: BLE001 — 包差集失败不影响变量清单
        pass
    return {"variables": variables, "packages": packages}


def _extract_result(
    module_globals: dict[str, object],
    workspace_root: Path,
    max_result_json_bytes: int,
) -> tuple[object, bool]:
    raw_result: object = None
    has_result = False
    if "RESULT" in module_globals and module_globals["RESULT"] is not None:
        raw_result = module_globals["RESULT"]
        has_result = True
    else:
        fallback_path = workspace_root / "_outputs" / "result.json"
        if fallback_path.is_file():
            try:
                if fallback_path.stat().st_size <= max(max_result_json_bytes * 4, 1024 * 1024):
                    raw_result = json.loads(fallback_path.read_text(encoding="utf-8"))
                    has_result = True
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return {"_result_read_error": str(exc)}, False

    if not has_result:
        return None, False

    safe_val = _to_json_safe(raw_result)
    try:
        encoded = json.dumps(safe_val, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        safe_val = str(raw_result)
        encoded = json.dumps(safe_val, ensure_ascii=False)

    encoded_bytes = encoded.encode("utf-8", errors="replace")
    if len(encoded_bytes) > max_result_json_bytes:
        preview_limit = min(2048, max(256, max_result_json_bytes // 2))
        marker: dict[str, object] = {
            "_truncated": True,
            "original_bytes": len(encoded_bytes),
            "max_bytes": max_result_json_bytes,
            "preview": encoded[:preview_limit],
        }
        return marker, True
    return safe_val, False


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        sys.stderr.write("Sandbox usage error: expected exec_spec and meta_out paths.\n")
        return 2

    exec_spec_path = Path(argv[1])
    meta_out_path = Path(argv[2])

    spec = json.loads(exec_spec_path.read_text(encoding="utf-8"))
    meta_handle = meta_out_path.open("w", encoding="utf-8", errors="replace")

    mode = str(spec.get("mode") or "inline")
    script_label = str(spec.get("script_label") or "<inline>")
    args = [str(a) for a in (spec.get("args") or [])]
    workspace_root = Path(os.path.realpath(str(spec["workspace_root"])))
    repo_root = Path(os.path.realpath(str(spec["repo_root"])))
    run_tmp_dir = Path(os.path.realpath(str(spec["run_tmp_dir"])))
    max_result_json_bytes = int(spec.get("max_result_json_bytes") or 32768)
    posix_rlimit_as_bytes = int(spec.get("posix_rlimit_as_bytes") or 0)
    timeout_s = int(spec.get("timeout_s") or 30)
    #: ADR-0348 WP4：opt-in 运行后内省（变量清单 + 第三方包差集）。
    collect_state = bool(spec.get("collect_state"))
    modules_before: set[str] = set(sys.modules.keys()) if collect_state else set()

    if mode == "inline":
        try:
            exec_spec_path.unlink(missing_ok=True)
        except OSError as exc:
            sys.stderr.write(f"Warning: failed to remove inline spec file: {exc}\n")

    _configure_utf8_stdio()
    _sanitize_sys_path(workspace_root, repo_root, run_tmp_dir)
    sys.argv = [script_label, *args]
    os.chdir(workspace_root)
    _apply_posix_rlimits(timeout_s, posix_rlimit_as_bytes)

    exit_code = 0
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    module_globals: dict[str, object] = {}

    try:
        if mode == "inline":
            source = str(spec.get("code") or "")
            display_filename = "<inline>"
        else:
            target_path = Path(os.path.realpath(str(spec["target_path"])))
            if not target_path.is_relative_to(workspace_root):
                raise PermissionError(f"Target script escapes workspace: {script_label}")
            source = target_path.read_text(encoding="utf-8")
            display_filename = str(target_path)

        module_globals = {
            "__name__": "__main__",
            "__file__": display_filename,
            "__package__": None,
            "__builtins__": __builtins__,
        }
        compiled = compile(source, display_filename, "exec")
        exec(compiled, module_globals)  # nosec B102 — 沙箱入口在 runner.py 启动的隔离子进程内执行用户代码（-I -B、环境白名单、目标脚本限定在工作区内、POSIX rlimit / Win32 Job Object）；exec 即本功能本体，不在请求处理进程内
    except SystemExit as exc:
        if exc.code is None:
            exit_code = 0
        elif isinstance(exc.code, int):
            exit_code = int(exc.code)
        else:
            sys.stderr.write(f"{exc.code}\n")
            exit_code = 1
        if exit_code != 0:
            error_type = "SystemExit"
            error_message = f"Exited with code {exit_code}"
    except BaseException as exc:
        exit_code = 1
        error_type = type(exc).__name__
        tb_text = traceback.format_exc()
        redacted_tb = _redact_text(
            tb_text,
            str(run_tmp_dir),
            str(repo_root),
            str(workspace_root),
        )
        sys.stderr.write(redacted_tb)
        if not redacted_tb.endswith("\n"):
            sys.stderr.write("\n")
        error_message = _redact_text(
            f"{error_type}: {exc}",
            str(run_tmp_dir),
            str(repo_root),
            str(workspace_root),
        )
    finally:
        try:
            result_data, result_truncated = _extract_result(
                module_globals,
                workspace_root,
                max_result_json_bytes,
            )
        except Exception as exc:
            result_data = {"_result_extract_error": f"{type(exc).__name__}: {exc}"}
            result_truncated = False
        meta_payload: dict[str, object] = {
            "exit_code": exit_code,
            "error_type": error_type,
            "error_message": error_message,
            "result_data": result_data,
            "result_truncated": result_truncated,
        }
        if collect_state:
            # 内省失败不拖垮 meta 写入（result_data 随 payload 一起丢会伤及既有面）。
            try:
                meta_payload["state"] = _collect_run_state(module_globals, modules_before)
            except Exception as exc:  # noqa: BLE001 — state 是增值面
                meta_payload["state"] = {
                    "variables": [],
                    "packages": [],
                    "error": type(exc).__name__,
                }
        try:
            meta_handle.seek(0)
            meta_handle.truncate()
            meta_handle.write(json.dumps(meta_payload, ensure_ascii=False, allow_nan=False))
            meta_handle.flush()
        finally:
            meta_handle.close()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
