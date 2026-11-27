"""``marvis_read`` 处理器：策略校验路径后读取文档内容，并限制返回长度。"""

from marvis.contracts import (
    DEPENDENCY_MISSING,
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    ToolResult,
    err,
    ok,
)
from marvis.core import doc_analyzer
from marvis.policy import Policy, PolicyError

DEFAULT_MAX_CHARS = 10000


def read(args: dict, policy: Policy) -> ToolResult:
    path = args.get("path")
    if not isinstance(path, str) or not path.strip():
        return err(
            INVALID_ARGUMENT,
            "缺少参数 path",
            hint="提供一个允许访问的文件路径",
        )

    try:
        resolved = policy.resolve_path(path)
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)

    try:
        if not resolved.is_file():
            return err(
                NOT_FOUND,
                f"文件不存在: {resolved}",
                hint="确认路径指向一个已存在的文件",
            )
        before = set(doc_analyzer._MISSING)
        content = doc_analyzer.read_file(str(resolved))
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    if content is None:
        if set(doc_analyzer._MISSING) != before:
            hint = "；".join(sorted(set(doc_analyzer._MISSING.values())))
            return err(
                DEPENDENCY_MISSING,
                "读取该文件需要未安装的可选依赖",
                hint=hint,
            )
        return err(
            INTERNAL,
            f"无法读取文件内容: {resolved}",
            hint="确认文件非空、未超过读取上限且格式受支持",
        )

    try:
        max_chars = int(args.get("max_chars", DEFAULT_MAX_CHARS))
    except (TypeError, ValueError):
        return err(
            INVALID_ARGUMENT,
            "max_chars 必须是整数",
            hint=f"传入一个 1..100000 之间的整数，默认 {DEFAULT_MAX_CHARS}",
        )

    truncated = len(content) > max_chars
    data = {
        "path": str(resolved),
        "content": content[:max_chars],
        "truncated": truncated,
    }
    return ok(data, untrusted=True)
