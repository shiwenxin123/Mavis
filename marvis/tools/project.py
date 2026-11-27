"""``marvis_project`` 处理器：项目扫描、依赖解析与 README 生成。"""

from pathlib import Path

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, ok
from marvis.core import project_scanner
from marvis.policy import Policy, PolicyError

_DEFAULT_MAX_DEPTH = 3


def _resolve_root(args: dict, policy: Policy) -> tuple[Path | None, ToolResult | None]:
    raw = args.get("root")
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            "缺少参数 root",
            hint="提供一个允许访问的项目根目录",
        )
    try:
        resolved = policy.resolve_path(raw)
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)
    if not resolved.is_dir():
        return None, err(
            NOT_FOUND,
            f"目录不存在: {resolved}",
            hint="确认路径指向一个已存在的目录",
        )
    return resolved, None


def project_scan(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    try:
        max_depth = int(args.get("max_depth", _DEFAULT_MAX_DEPTH))
    except (TypeError, ValueError):
        return err(
            INVALID_ARGUMENT,
            "max_depth 必须是整数",
            hint=f"传入一个大于 0 的整数，默认 {_DEFAULT_MAX_DEPTH}",
        )
    if max_depth < 1:
        return err(INVALID_ARGUMENT, "max_depth 必须大于 0", hint=f"默认 {_DEFAULT_MAX_DEPTH}")

    try:
        result = project_scanner.scan_project(str(root), max_depth)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    skipped = result.pop("skipped_outside_links", 0)
    return ok(result, untrusted=True, skipped_outside_links=skipped)


def project_readme(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    try:
        summary = project_scanner.scan_project(str(root))
        readme = project_scanner.generate_readme(summary)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return ok(
        {"readme": readme},
        untrusted=True,
        skipped_outside_links=summary.get("skipped_outside_links", 0),
    )


def project_deps(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    try:
        deps = project_scanner.parse_dependencies(str(root))
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return ok(deps, untrusted=True)
