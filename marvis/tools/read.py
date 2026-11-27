"""``marvis_read`` 处理器：策略校验路径后读取文档内容，并限制返回长度。"""

from marvis.contracts import INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, ok
from marvis.policy import Policy, PolicyError
from marvis.tools.common import read_text_or_error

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

    if not resolved.is_file():
        return err(
            NOT_FOUND,
            f"文件不存在: {resolved}",
            hint="确认路径指向一个已存在的文件",
        )

    content, failure = read_text_or_error(resolved)
    if failure is not None:
        return failure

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
