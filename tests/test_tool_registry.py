"""工具注册框架测试"""
from app.tools.registry import ToolRegistry, tool


def test_register_and_list():
    registry = ToolRegistry()

    @tool(registry, name="test_tool", description="A test tool")
    def my_tool(query: str) -> dict:
        return {"result": query}

    assert "test_tool" in registry.list_tools()


def test_get_schemas():
    registry = ToolRegistry()

    @tool(registry, name="geocode", description="Geocode a location",
           param_descriptions={"query": "Location name"})
    def geocode(query: str) -> dict:
        return {"lat": 0, "lon": 0}

    schemas = registry.get_schemas()
    assert len(schemas) == 1
    s = schemas[0]
    assert s["type"] == "function"
    assert s["function"]["name"] == "geocode"
    assert "query" in s["function"]["parameters"]["properties"]
    assert s["function"]["parameters"]["required"] == ["query"]


async def test_dispatch_sync():
    registry = ToolRegistry()

    @tool(registry, name="add", description="Add numbers")
    def add(a: int, b: int) -> int:
        return a + b

    result = await registry.dispatch("add", {"a": 3, "b": 5})
    assert result == 8


async def test_dispatch_async():
    registry = ToolRegistry()

    @tool(registry, name="async_echo", description="Async echo")
    async def async_echo(msg: str) -> str:
        return msg

    result = await registry.dispatch("async_echo", {"msg": "hello"})
    assert result == "hello"


async def test_dispatch_with_json_string():
    registry = ToolRegistry()

    @tool(registry, name="echo", description="Echo")
    def echo(msg: str) -> str:
        return msg

    result = await registry.dispatch("echo", '{"msg": "hello"}')
    assert result == "hello"


async def test_dispatch_unknown_returns_error():
    registry = ToolRegistry()
    result = await registry.dispatch("nonexistent", {})
    assert result.get("success") is False
    assert "nonexistent" in result.get("message", "") or "unknown" in result.get("message", "").lower()


def test_optional_params_not_required():
    registry = ToolRegistry()

    @tool(registry, name="search", description="Search")
    def search(query: str, limit: int = 10) -> list:
        return []

    schemas = registry.get_schemas()
    required = schemas[0]["function"]["parameters"]["required"]
    assert "query" in required
    assert "limit" not in required


def test_tool_decorator_execution_policy_and_kwargs():
    """ADR-0237 契约变更：注册 kwarg 收紧为显式白名单。

    此前 **kwargs 被静默吞掉（拼写错误的描述符字段无声失效）。V2 起
    未知 kwarg 注册期显式失败 —— tool_a/tool_b 的 extra_option/custom_param
    在旧语义下从未生效，这里改为锁定「拼写错误必须显式失败」+ 合法
    描述符字段照常生效。
    """
    import pytest as _pytest

    from app.tools.registry import ToolExecutionPolicy
    registry = ToolRegistry()

    with _pytest.raises(ValueError, match="未知的描述符字段"):
        @registry.tool(
            name="tool_a",
            description="Tool A",
            execution_policy=ToolExecutionPolicy.INLINE,
            extra_option="foo",
        )
        def tool_a(x: int) -> int:
            return x

    with _pytest.raises(ValueError, match="未知的描述符字段"):
        @tool(
            registry,
            name="tool_b",
            description="Tool B",
            execution_policy=ToolExecutionPolicy.ASYNC,
            custom_param=123,
        )
        async def tool_b(y: int) -> int:
            return y

    @registry.tool(
        name="tool_c",
        description="Tool C",
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="pure",
    )
    def tool_c(x: int) -> int:
        return x

    assert registry.metadata("tool_c")["execution_policy"] == ToolExecutionPolicy.INLINE
    assert registry.descriptor("tool_c").side_effect.value == "pure"



# ── 装饰器错位守卫（#2410 回归：get_township_center 被注册成分级图函数）────

import ast  # noqa: E402


def _is_tool_decorator(node) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return (isinstance(target, ast.Name) and target.id == "tool") or (
        isinstance(target, ast.Attribute) and target.attr == "tool"
    )


def test_stacked_tool_decorators_bind_outer_metadata_to_wrong_callable():
    """失败形态的可执行前提：``@tool`` 原样返回函数（return func），装饰器
    自下而上套用 —— 同一 def 上叠两个 ``@tool(...)`` 时，**外层**的名字会把
    自己的元数据注册到**内层**函数上（参数模型随函数走，不随元数据）。"""
    import asyncio

    registry = ToolRegistry()

    @tool(registry, name="outer_name", description="外层元数据",
          param_descriptions={"p": "外层文档参数"})
    @tool(registry, name="inner_name", description="内层元数据")
    def inner_fn(x: int) -> int:
        return x

    assert registry.get("inner_name") is registry.get("outer_name") is inner_fn
    schemas = {s["function"]["name"]: s for s in registry.get_schemas()}
    assert set(schemas["outer_name"]["function"]["parameters"]["properties"]) == {"x"}
    # 外层按自己文档的参数名调用 → 参数模型拒绝。
    out = asyncio.run(registry.dispatch("outer_name", {"p": 1}))
    assert out["code"] == "VALIDATION_ERROR"


def test_no_function_carries_stacked_tool_decorators():
    """注册面静态不变量：app/ 下任何 def 至多一个 ``@tool(...)`` 装饰器。

    新工具整段（decorator + def）被插进另一工具的 ``@tool(...)`` 与其 def
    之间时，被插者的装饰器会错套到新函数上（#2410 的
    map_local_yearbook_choropleth 插进 get_township_center：外层名字注册成
    分级图函数、按文档传参即 VALIDATION_ERROR、真函数成未注册死代码）。"""
    from pathlib import Path

    app_root = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in sorted(app_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                count = sum(1 for d in node.decorator_list if _is_tool_decorator(d))
                if count > 1:
                    offenders.append(
                        f"{path.relative_to(app_root.parent).as_posix()}:{node.lineno} "
                        f"{node.name} ({count} 个 @tool 装饰器)"
                    )
    assert not offenders, (
        "同一 def 上叠了多个 @tool 装饰器（外层元数据会注册到错误的函数上）: "
        + "; ".join(offenders)
    )
