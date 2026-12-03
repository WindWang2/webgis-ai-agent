import hashlib
import json
import os
import re
import ast
import importlib.util
import sys
import logging
import stat
import tempfile
import yaml
from pathlib import Path
from app.lib.runtime.file_lock import exclusive_file_lock
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

# audit ISSUE-011（#1337）：运行时 .py 技能的完整性锁。skills-lock.json 的
# "runtime_skills" 段持有 {filename: sha256}；段存在即启用校验 —— 不在锁内
# 或哈希不符的 .py 一律跳过（quarantine），永不 exec_module。
QUARANTINE_DIRNAME = "quarantine"


def _find_skills_lock(skills_dir: str) -> Path | None:
    """从 skills_dir 向上找最近的 skills-lock.json（app/skills → 仓库根）。"""
    current = Path(skills_dir).resolve()
    for directory in (current, *current.parents):
        candidate = directory / "skills-lock.json"
        if candidate.is_file():
            return candidate
    return None


def _runtime_skill_hashes(skills_dir: str) -> dict[str, str]:
    """锁文件 runtime_skills 段 → {filename: sha256}。

    锁文件缺失、无效或 runtime_skills 缺失时返回空表，所有 .py
    都按 quarantine 处理（fail-closed）。
    """
    lock = _find_skills_lock(skills_dir)
    if lock is None:
        logger.error("Missing skills-lock.json: runtime Python skills quarantined")
        return {}
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    section = data.get("runtime_skills") if isinstance(data, dict) else None
    return dict(section) if isinstance(section, dict) else {}


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def approve_runtime_skill(filename: str, file_path: str,
                          skills_dir: str = "app/skills") -> bool:
    """把已审核的 .py 技能哈希写入 skills-lock.json 的 runtime_skills 段。

    admin 上传路径的「批准」动作 = 记录哈希；之后 load_skills 才放行该文件。
    """
    lock = _find_skills_lock(skills_dir)
    if lock is None:
        return False
    try:
        # Atomic replacement changes the lock inode, so serialize on a stable sidecar.
        with lock.with_name(lock.name + ".lock").open("a+b") as lock_file:
            with exclusive_file_lock(lock_file.fileno()):
                data = json.loads(lock.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return False
                section = data.setdefault("runtime_skills", {})
                if not isinstance(section, dict):
                    return False
                section[filename] = _sha256_file(file_path)
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f".{lock.name}.", suffix=".tmp", dir=str(lock.parent),
                )
                try:
                    os.chmod(tmp_name, stat.S_IMODE(lock.stat().st_mode))
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp_name, lock)
                except BaseException:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
    except (OSError, ValueError):
        return False
    return True

_BLOCKED_IMPORTS = {
    "os", "subprocess", "multiprocessing", "ctypes", "socket", "http",
    "urllib", "ftplib", "smtplib", "telnetlib", "xmlrpc", "shutil",
    "pathlib", "signal", "importlib", "builtins", "sys", "types",
    "code", "io", "pickle", "marshal", "shelve", "tempfile",
    "webbrowser", "antigravity", "asyncio",
    # Issue #399 (P3 defense-in-depth): module aliases that expose the same
    # OS-level capabilities as the entries above. `platform.os` is a verified
    # file-read escape; `_posixsubprocess.fork_exec` a verified process-exec
    # escape; `posix`/`nt` are the raw C modules `os` wraps; `runpy` executes
    # code from files/modules (same family as importlib); `zipimport` loads
    # and executes modules from a zip; `pty.fork` spawns child processes.
    "platform", "_posixsubprocess", "posix", "nt", "runpy", "zipimport",
    "pty",
    # Phase-E review M-2: frame/introspection escapes. `inspect.currentframe()
    # .f_back.f_builtins` retrieves the LOADER frame's unrestricted builtins,
    # defeating the restricted-builtins runtime layer wholesale; `gc` reaches
    # arbitrary objects via the object graph (gc.get_objects → __subclasses__);
    # traceback/bdb/symtable walk frames the same way; weakref/threading
    # enable cross-object and cross-thread reachability.
    "inspect", "gc", "traceback", "bdb", "symtable", "threading", "weakref",
    "_thread",
}
_BLOCKED_BUILTINS = {
    "eval", "exec", "compile", "__import__", "open", "input",
    "getattr", "setattr", "delattr", "globals", "locals", "vars",
    "dir", "breakpoint", "memoryview", "type",
}
_BLOCKED_ATTRS = {
    "system", "popen", "call", "run", "Popen", "exec_module",
    "execl", "execle", "execlp", "execv", "execve", "execvp",
    "spawn", "fork", "startfile",
    # Issue #399: complete the exec*/fork*/spawn* family and dynamic-import
    # primitives (importlib.import_module / reload, runpy.run_path ...).
    "execlpe", "execvpe", "forkpty", "fork_exec",
    "spawnv", "spawnve", "spawnlp", "spawnlpe", "spawnvp", "spawnvpe",
    "spawnl", "spawnle",  # review F1: were missing from the spawn family
    "posix_spawn", "posix_spawnp",
    "getoutput", "getstatusoutput", "check_output", "check_call",
    "import_module", "reload", "run_module", "run_path", "load_module",
    # Dunder attributes that enable MRO chain / sandbox escape
    "__subclasses__", "__globals__", "__init__", "__bases__",
    "__mro__", "__class__", "__import__", "__builtins__",
    "__loader__", "__spec__", "__getattribute__",
}
# Phase-E review M-2: dunder tokens rejected anywhere inside a string
# literal (format-template smuggling: "{0.__init__.__globals__}".format(f)).
_DUNDER_STRING_TOKENS = (
    "__globals__", "__builtins__", "__class__", "__subclasses__", "__mro__",
    "__init__", "__import__", "__loader__", "__spec__", "__code__",
    "__frame", "__self__", "__func__", "__closure__", "__dict__",
)

# Issue #399: attribute-access chains (e.g. `platform.os.open`) bypass the
# bare-name attribute check above. Any segment of a resolved chain that hits
# this set is rejected. The set covers:
#  - module names that alias OS/process/import capabilities (mirror of
#    _BLOCKED_IMPORTS, minus "io"/"types" which legitimately appear as
#    scientific-library submodules, e.g. scipy.io, pandas.api.types);
#  - process-exec / OS-level file-I/O attribute names (system, popen,
#    exec*/fork*/spawn* family, open, ...). Note: attribute `open` is blocked
#    aggressively on purpose (codecs.open / tokenize.open are file-read
#    escapes) — skills that need library-level file open (rasterio.open,
#    xarray.open_dataset) must be individually reviewed by an admin.
_BLOCKED_CHAIN_SEGMENTS = (
    {
        "os", "platform", "posix", "nt", "sys", "ctypes", "subprocess",
        "multiprocessing", "importlib", "builtins", "shutil", "pathlib",
        "tempfile", "pickle", "marshal", "shelve", "code", "signal",
        "socket", "http", "urllib", "webbrowser", "xmlrpc", "ftplib",
        "smtplib", "telnetlib", "runpy", "zipimport", "pty",
        "_posixsubprocess", "asyncio", "antigravity",
    }
    | {
        "system", "popen", "Popen", "call", "run", "startfile", "open",
        "exec_module", "exec", "execv", "execve", "execvp", "execvpe",
        "execl", "execle", "execlp", "execlpe", "fork", "forkpty",
        "fork_exec", "spawn", "spawnv", "spawnve", "spawnlp", "spawnlpe",
        "spawnl", "spawnle",
        "spawnvp", "spawnvpe", "posix_spawn", "posix_spawnp",
        "getoutput", "getstatusoutput", "check_output", "check_call",
        "load_module", "run_module", "run_path", "import_module", "reload",
    }
    | {
        # Phase-E review M-2: frame/traceback walking segments — the
        # inspect.currentframe() escape chain and its tb_* equivalents.
        "currentframe", "f_back", "f_globals", "f_builtins", "f_locals",
        "f_code", "f_frame", "tb_frame", "tb_next", "getobjects",
        "get_objects", "get_referrers", "_getframe",
    }
)

# In-memory store for .md skill files: {name: {description, body, filename}}
_md_skills: dict[str, dict] = {}


def _parse_md_frontmatter(text: str) -> tuple[dict, str]:
    """Parse YAML frontmatter from a markdown string.

    Returns (metadata_dict, body_text). If no valid frontmatter is found,
    returns ({}, text) gracefully.
    """
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)", text, re.DOTALL)
    if not match:
        return {}, text
    yaml_str, body = match.group(1), match.group(2)
    try:
        meta = yaml.safe_load(yaml_str)
        if not isinstance(meta, dict):
            return {}, text
    except yaml.YAMLError:
        return {}, text
    return meta, body


def list_md_skills() -> list[dict]:
    """Return a list of all loaded .md skills as [{name, description}, ...]."""
    return [{"name": k, "description": v["description"]} for k, v in _md_skills.items()]


def get_md_skill(name: str) -> dict | None:
    """Return the full skill data dict for the given name, or None."""
    return _md_skills.get(name)


def _load_md_skill(file_path: str, filename: str):
    """Read a .md file, parse frontmatter, and store in _md_skills."""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            text = f.read()
        meta, body = _parse_md_frontmatter(text)
        name = meta.get("name")
        if not name:
            logger.warning(f"Skipping {filename}: no 'name' in frontmatter")
            return
        description = meta.get("description", "")
        _md_skills[name] = {
            "description": description,
            "body": body.strip(),
            "filename": filename,
        }
        logger.info(f"Loaded .md skill '{name}' from {filename}")
    except OSError as e:
        logger.error(f"Failed to load .md skill {filename}: {e}")


def _attr_chain(node: ast.Attribute) -> str:
    """Resolve an Attribute chain to its dotted form, e.g. `platform.os.open`.

    Non-attribute bases (calls, subscripts, ...) are rendered as a literal
    placeholder so the remaining segments still get checked.
    """
    parts = [node.attr]
    cur = node.value
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    elif isinstance(cur, ast.Call):
        parts.append("<call>")
    else:
        parts.append("<expr>")
    return ".".join(reversed(parts))


def _validate_skill_code(code: str) -> list[str]:
    """Validate skill code for dangerous patterns. Returns list of errors.

    Defense-in-depth (issues #399, #916): beyond bare-name checks,
    attribute-access chains are resolved to their full dotted name
    (`platform.os.open`, `_posixsubprocess.fork_exec`) and rejected if any
    segment hits the dangerous set. Computed/dynamic imports via
    ``getattr(builtins, "__import__")`` / ``__builtins__.__import__`` are
    also detected via a dedicated dunder-import probe. This is still a
    deny-list — NOT a security boundary; admin-only + ALLOW_DYNAMIC_SKILLS
    + tier-3 gate are the real boundary.
    """
    errors = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"Syntax error: {e}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod in _BLOCKED_IMPORTS:
                    errors.append(f"Blocked import: {alias.name}")

        if isinstance(node, ast.ImportFrom):
            if node.module:
                root_mod = node.module.split(".")[0]
                if root_mod in _BLOCKED_IMPORTS:
                    errors.append(f"Blocked import: {node.module}")
            # Review F1: ``from pandas.io.common import os as o`` passed because
            # only the module root was checked — the imported NAMES can be
            # blocked modules re-exported by an allowed package.
            for alias in node.names:
                if alias.name in _BLOCKED_IMPORTS or alias.name in _BLOCKED_CHAIN_SEGMENTS:
                    errors.append(
                        f"Blocked import name: {alias.name} from {node.module or '.'}"
                    )

        # Block dunder attribute/name access on any node (MRO chain / sandbox escape)
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            errors.append(f"Blocked dunder attribute: {node.attr}")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            errors.append(f"Blocked dunder name: {node.id}")

        # Issue #399: resolve attribute chains (platform.os.open) and reject
        # any chain whose segment hits the dangerous set. Catches aliased
        # os/module access and exec/fork/spawn/open attribute chains that the
        # bare-name checks below cannot see.
        if isinstance(node, ast.Attribute):
            chain = _attr_chain(node)
            for seg in chain.split("."):
                if seg in _BLOCKED_CHAIN_SEGMENTS:
                    errors.append(
                        f"Blocked attribute chain: {chain} (segment: {seg})"
                    )
                    break

        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BLOCKED_BUILTINS:
                errors.append(f"Blocked builtin: {func.id}")
            if isinstance(func, ast.Attribute) and func.attr in _BLOCKED_ATTRS:
                errors.append(f"Blocked attribute: {func.attr}")
            # #916: getattr(builtins, "__import__") / getattr(__builtins__, "eval")
            # is a verified bypass — the string literal carries a dunder that
            # the attribute checks above cannot see (the dunder is a Constant,
            # not an Attribute node). Probe Call(getattr) string args for dunders.
            if isinstance(func, ast.Name) and func.id == "getattr":
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("__"):
                        errors.append(f"Blocked getattr dunder arg: {arg.value!r}")

        # #916: string-literal dunder smuggling outside Call(getattr) —
        # e.g. ``x = "__import__"; getattr(b, x)`` or ``__import__("os")`` via
        # a computed string variable. A bare "__import__" literal anywhere in
        # skill code is a strong bypass signal; reject it with a correction hint.
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # #1113 P3-2: any dunder string literal can smuggle getattr/globals
            # escapes (e.g. "__globals__"); deny-list is startswith("__").
            if node.value.startswith("__"):
                errors.append(f"Blocked dunder string literal: {node.value!r}")
            # Phase-E review M-2: format templates ("{0.__init__.__globals__}"
            # ".format(f)") smuggle dunder access inside a string that does NOT
            # start with "__" — the dunder is consumed later by str.format.
            # Reject any string literal containing an escape-relevant dunder
            # token (strict by design: skill code is attacker-controlled LLM
            # output; legitimate skills have no reason to reference these).
            elif any(tok in node.value for tok in _DUNDER_STRING_TOKENS):
                errors.append(
                    f"Blocked dunder token in string literal: {node.value[:40]!r}"
                )

    # Deduplicate while preserving order
    seen: set[str] = set()
    deduped: list[str] = []
    for e in errors:
        if e not in seen:
            seen.add(e)
            deduped.append(e)
    return deduped


def _static_builtin_whitelist_errors(code: str) -> list[str]:
    """Review F1: static replacement for the removed in-process dry-run.

    Reports builtin names that are *read* by the module but are not in the
    restricted-builtins whitelist and are not bound anywhere in the module
    (assignment, def/class, argument, import). Those would raise NameError at
    load time under ``_restricted_skill_builtins``.
    """
    import builtins as _builtins

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    allowed = set(_restricted_skill_builtins())
    bound: set[str] = set()
    loaded: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                loaded.append(node.id)
            else:
                bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
    out: list[str] = []
    for name in loaded:
        if name in bound or name in allowed or name in out:
            continue
        if hasattr(_builtins, name):
            out.append(f"non-whitelisted builtin '{name}'")
    return out


def register_skill_tools(registry: ToolRegistry):
    """注册用于管理和创建技能的元工具"""
    
    registry.register(
        name="create_new_skill",
        capabilities=['meta_tool_surface'],
        description="【核心进化】为 Agent 开发并部署一个新的技能脚本。你可以根据需要编写 Python 代码来实现复杂的地理分析逻辑。代码将自动部署并立即生效。",
        func=create_new_skill,
        # 破坏性工具，仅在用户明确请求时由 catalog 注入
        tier=3,
        domains=["meta"],
        param_descriptions={
            "module_name": "技能模块名称 (如 hydrology_analysis, change_detection)",
            "code": "完整的 Python 代码块。必须包含 register_skills(registry) 函数来注册在该模块内定义的工具。",
            "description": "对该技能功能的简要描述"
        },
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="small",
        tags=["技能", "创建", "skill", "动态工具", "代码部署", "进化"],
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=["artifact_write"],
        failure_modes=["invalid_args"],
    )

async def create_new_skill(module_name: str, code: str, description: str) -> str:
    """Agent 调用的创建技能函数。

    审计 SEC-02：AST 沙箱（_validate_skill_code）是 deny-list，**不能**
    防止有经验的攻击者逃逸（Python 对象图可通过无数非 dunder 路径到达
    os/subprocess）。此工具默认禁用，需显式设置 ALLOW_DYNAMIC_SKILLS=true
    才可用 —— 此时运维明确承担风险。

    正确的沙箱方案（separate subprocess + seccomp / wasm）是独立大工作。
    """
    if os.getenv("ALLOW_DYNAMIC_SKILLS", "").lower() != "true":
        return (
            "动态技能创建已禁用（ALLOW_DYNAMIC_SKILLS 未设置）。\n"
            "此功能在主进程中执行 importlib.exec_module，等同 RCE。\n"
            "如需启用，设置 ALLOW_DYNAMIC_SKILLS=true 并确保 only trusted users "
            "有 admin 权限。"
        )

    import hashlib as _hashlib

    errors = _validate_skill_code(code)
    if errors:
        return "Skill validation failed:\n" + "\n".join(f"- {e}" for e in errors) + "\nPlease revise your code to remove dangerous patterns."

    # #1113 P3-2 follow-up (review F1): the old "dry-run" exec_module'd the
    # LLM-written module IN-PROCESS before quarantine, which voided the
    # ISSUE-011 guarantee ("code not in skills-lock.json is never executed").
    # Validation is now purely static: compile() for syntax, plus a static
    # check that every builtin referenced is inside the restricted whitelist
    # (the NameError the dry-run used to surface).
    try:
        compile(code, f"<skill:{module_name}>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as e:
        return f"Skill validation failed: syntax error: {e}"
    builtin_errors = _static_builtin_whitelist_errors(code)
    if builtin_errors:
        return (
            "Skill static check failed under the sandbox builtins whitelist: "
            + ", ".join(builtin_errors)
            + ". Only whitelisted builtins (abs/all/any/hasattr/len/sorted/... and "
            "common exception types) are available; revise the code and retry."
        )

    # #916 audit log: sha256 + truncated description + module name for forensics
    try:
        sha = _hashlib.sha256(code.encode()).hexdigest()[:16]
        logger.warning("[skill-audit] create_new_skill module=%s sha256=%s size=%d desc=%r", module_name, sha, len(code), description[:200])
    except Exception:
        pass

    from app.services.skill_creator import skill_creator
    # E-2（#893）：经 services 层持有器取 registry（此前反向 import 路由层）
    from app.services.chat.engine_instance import try_get_app_registry

    # audit ISSUE-011：agent 产出默认进 quarantine 子目录 —— 不在
    # skills-lock.json runtime_skills 登记的技能永不 exec_module。批准路径：
    # admin 上传端点（写文件同时记哈希）或手工 approve_runtime_skill。
    quarantine_dir = os.path.join(skill_creator.skills_dir, QUARANTINE_DIRNAME)
    os.makedirs(quarantine_dir, exist_ok=True)
    result = skill_creator.create_skill(
        module_name, code, description, target_dir=quarantine_dir,
    )
    app_registry = try_get_app_registry()
    if app_registry is not None:
        # 刷新 .md 技能面；quarantine 子目录不被扫描，.py 不会被执行。
        # F1（R1-B）：async 工具内同步 load_skills（含 anchored 编译）会
        # 阻塞事件循环 —— 入线程。
        import asyncio

        await asyncio.to_thread(load_skills, app_registry)
    return (
        f"{result}\n"
        f"注意：技能已写入 quarantine 目录（{quarantine_dir}），需管理员将其 "
        "sha256 登记进 skills-lock.json 的 runtime_skills 后才会被加载执行。"
    )


def _safe_skill_import(name, globals=None, locals=None, fromlist=(), level=0):
    """Runtime import gate mirroring _BLOCKED_IMPORTS (P3-2 / #1113).

    Review F1: also rejects ``from <allowed> import <blocked module>``
    re-exports (``from pandas.io.common import os``) by inspecting the
    objects bound through ``fromlist``.
    """
    import types as _types

    root = (name or "").split(".")[0]
    if root in _BLOCKED_IMPORTS:
        raise ImportError(f"Blocked import: {name}")
    module = __import__(name, globals, locals, fromlist, level)
    for item in fromlist or ():
        if item == "*":
            raise ImportError(f"Blocked star import from {name}")
        obj = getattr(module, item, None)
        if isinstance(obj, _types.ModuleType):
            mod_root = (obj.__name__ or "").split(".")[0]
            if mod_root in _BLOCKED_IMPORTS or item in _BLOCKED_IMPORTS:
                raise ImportError(f"Blocked import: {item} from {name}")
    return module


def _restricted_skill_builtins() -> dict:
    """Whitelist builtins for dynamic skill exec_module (P3-2 / #1113).

    Primary runtime defense against alias+getattr bypass of the AST deny-list.
    Keeps a filtered __import__ so legitimate scientific imports still work.
    """
    import builtins as _builtins

    allowed = {
        "abs", "all", "any", "bin", "bool", "bytearray", "bytes", "callable",
        "chr", "classmethod", "complex", "dict", "divmod", "enumerate",
        "filter", "float", "format", "frozenset", "hasattr", "hash", "hex",
        "id", "int", "isinstance", "issubclass", "iter", "len", "list", "map",
        "max", "min", "next", "object", "oct", "ord", "pow", "print",
        "property", "range", "repr", "reversed", "round", "set", "slice",
        "sorted", "staticmethod", "str", "sum", "super", "tuple", "zip",
        "__build_class__", "__name__",
        "BaseException", "ArithmeticError", "AssertionError", "AttributeError",
        "BufferError", "EOFError", "Exception", "GeneratorExit",
        "ImportError", "ModuleNotFoundError", "IndexError", "KeyError",
        "LookupError", "MemoryError", "NameError", "NotADirectoryError",
        "NotImplementedError", "OSError", "FileExistsError", "FileNotFoundError",
        "InterruptedError", "IsADirectoryError", "PermissionError",
        "TimeoutError", "OverflowError", "RecursionError", "ReferenceError",
        "RuntimeError", "StopIteration", "SystemError", "TypeError",
        "UnboundLocalError", "UnicodeError", "UnicodeDecodeError",
        "UnicodeEncodeError", "ValueError", "ZeroDivisionError",
        "Warning", "UserWarning", "DeprecationWarning", "RuntimeWarning",
        "True", "False", "None",
    }
    out = {name: getattr(_builtins, name) for name in allowed if hasattr(_builtins, name)}
    out["__import__"] = _safe_skill_import
    return out


def _load_single_skill(registry: ToolRegistry, file_path: str, filename: str,
                       lock_hashes: dict[str, str] | None = None):
    """Load or reload a single skill file into the registry."""
    # audit ISSUE-011：锁启用时先做完整性闸 —— 未登记/篡改的 .py 永不执行。
    if lock_hashes is None:
        lock_hashes = _runtime_skill_hashes(str(Path(file_path).parent))
    expected = lock_hashes.get(filename)
    actual = _sha256_file(file_path)
    if expected is None:
        logger.error(
            "Skill %s quarantined: not listed in skills-lock.json "
            "runtime_skills (approve via approve_runtime_skill)", filename,
        )
        return
    if expected != actual:
        logger.error(
            "Skill %s quarantined: sha256 mismatch vs skills-lock.json "
            "(expected %s…, got %s…)", filename, expected[:12], actual[:12],
        )
        return
    module_name = f"app.skills.{filename[:-3]}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, file_path)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            # #1113 P3-2: restrict builtins at exec time — AST deny-list alone
            # is bypassable via aliases (e=eval; e(...)).
            module.__dict__["__builtins__"] = _restricted_skill_builtins()
            sys.modules[module_name] = module
            spec.loader.exec_module(module)

            if hasattr(module, "register_skills"):
                module.register_skills(registry)
                logger.info(f"Loaded skill from {filename} via register_skills")
            elif hasattr(module, "register"):
                module.register(registry)
                logger.info(f"Loaded skill from {filename} via register")
            else:
                logger.warning(f"Skill {filename} has no 'register' or 'register_skills' function.")
    except Exception as e:  # noqa: BLE001
        # One poisoned skill file (e.g. NameError from restricted builtins)
        # must not abort the whole load_skills loop and unload healthy skills.
        logger.error(f"Failed to load skill {filename}: {type(e).__name__}: {e}")


def load_skills(registry: ToolRegistry, skills_dir: str = "app/skills"):
    """Load all skill scripts from the skills directory.

    #1062: .md 技能按目录重建 —— 已删除的 .md 文件此前永远残留在
    ``_md_skills``（无任何驱逐路径），list_md_skills 会持续广告幽灵技能。
    """
    if not os.path.exists(skills_dir):
        os.makedirs(skills_dir, exist_ok=True)
        return

    _md_skills.clear()
    lock_hashes = _runtime_skill_hashes(skills_dir)
    for filename in os.listdir(skills_dir):
        if filename.endswith(".py") and not filename.startswith("__"):
            _load_single_skill(registry, os.path.join(skills_dir, filename),
                               filename, lock_hashes)
        elif filename.endswith(".md"):
            _load_md_skill(os.path.join(skills_dir, filename), filename)

    # 能力代际（GOAL-20261130-01 / ADR-0286 D4 对齐）：技能驱动的 registry
    # 变化必须重算权威投影（runtime manifest fingerprint = registry
    # generation），否则 turn 边界的代漂移回收对技能注册永久失明 —— native
    # schema 面的换代只能靠各调用点各自碰运气。仅锚定后生效（见该函数契约，
    # 启动序 no-op）；失败 best-effort —— 技能加载本身绝不因此失败。
    try:
        from app.lib.gis.runtime_manifest import refresh_runtime_manifest_if_anchored

        refresh_runtime_manifest_if_anchored(registry)
    except Exception:  # noqa: BLE001 — 代际投影绝不阻断技能加载
        logger.debug("[skills] anchored manifest refresh skipped", exc_info=True)

def watch_skills(registry: ToolRegistry, skills_dir: str = "app/skills"):
    """Poll-based file watcher for hot-reloading skills.

    Tracks file modification times. Returns a check function that can be
    called periodically (e.g., every 5s) to detect new or changed skill files.
    Only reloads files that actually changed.

    #1062 NOTE: zero callers in app/ and tests/ — production reload goes
    through ``create_new_skill`` → ``load_skills``. Retained as a public
    helper for operational scripts; do not extend without wiring a caller.
    """
    _mtimes: dict[str, float] = {}

    def _check():
        if not os.path.exists(skills_dir):
            return
        for filename in os.listdir(skills_dir):
            if filename.startswith("__"):
                continue
            if not (filename.endswith(".py") or filename.endswith(".md")):
                continue
            filepath = os.path.join(skills_dir, filename)
            try:
                mtime = os.path.getmtime(filepath)
            except OSError:
                continue
            if filepath not in _mtimes or _mtimes[filepath] < mtime:
                _mtimes[filepath] = mtime
                if filename.endswith(".py"):
                    _load_single_skill(registry, filepath, filename,
                                       _runtime_skill_hashes(skills_dir))
                else:
                    _load_md_skill(filepath, filename)

    _check()
    return _check

async def fetch_remote_skills(registry: ToolRegistry, repo_url: str):
    """
    从远端仓库拉取技能清单并加载。
    目前为 Mock 实现，实际可对接 GitHub Gist 或专用 Skills Hub。
    """
    logger.info(f"Fetching remote skills from {repo_url}...")
    # 模拟远程获取并写入本地 app/skills/remote_xxx.py
    # ...
    from app.services.chat.engine_instance import try_get_app_registry

    app_registry = try_get_app_registry()
    if app_registry is not None:
        # F1（R1-B）残面：async 工具内同步 load_skills（含 anchored 编译）
        # 会阻塞事件循环 —— 入线程（stub 面同样守纪律）。
        import asyncio

        await asyncio.to_thread(load_skills, app_registry)
    return {"status": "success", "count": 0}
