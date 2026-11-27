"""``marvis_search`` 处理器：策略校验路径后调用核心搜索，并把失败映射为结构化错误。"""

from marvis.contracts import INVALID_ARGUMENT, INTERNAL, NOT_FOUND, ToolResult, err, items
from marvis.core.search import search as core_search
from marvis.policy import Policy, PolicyError


def search(args: dict, policy: Policy) -> ToolResult:
    root = args.get("root")
    if not isinstance(root, str) or not root.strip():
        return err(
            INVALID_ARGUMENT,
            "缺少参数 root",
            hint="提供一个允许访问的搜索根目录",
        )

    mode = args.get("mode", "name")
    pattern = args.get("pattern")
    if mode == "regex" and not (isinstance(pattern, str) and pattern):
        return err(
            INVALID_ARGUMENT,
            "regex 模式缺少 pattern",
            hint="regex 模式需要 pattern",
        )

    try:
        resolved = policy.resolve_path(root)
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)

    try:
        result = core_search(
            str(resolved),
            mode=mode,
            keyword=args.get("keyword"),
            pattern=pattern,
            ext=args.get("ext"),
            min_size_mb=args.get("min_size_mb", 0),
            max_size_mb=args.get("max_size_mb", 0),
            days=args.get("days") or None,
            limit=args.get("limit", 50),
        )
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    message = result.get("error")
    if message:
        return err(NOT_FOUND, message, hint="确认搜索根目录存在且可读")

    results = result.get("results") or []
    count = result.get("count", len(results))
    return items(
        results,
        truncated=count > len(results),
        mode=result.get("mode", mode),
        untrusted=True,
        skipped_outside_links=result.get("skipped_outside_links", 0),
    )
