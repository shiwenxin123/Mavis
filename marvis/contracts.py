"""统一工具结果契约：所有 Marvis 工具处理器都返回同一种响应形状。"""

from dataclasses import dataclass, field
from typing import Iterable

INVALID_ARGUMENT = "INVALID_ARGUMENT"
NOT_FOUND = "NOT_FOUND"
PERMISSION_DENIED = "PERMISSION_DENIED"
POLICY_DENIED = "POLICY_DENIED"
UNSUPPORTED_PLATFORM = "UNSUPPORTED_PLATFORM"
DEPENDENCY_MISSING = "DEPENDENCY_MISSING"
TIMEOUT = "TIMEOUT"
INTERNAL = "INTERNAL"
UNKNOWN_TOOL = "UNKNOWN_TOOL"

ERROR_CODES: frozenset[str] = frozenset(
    {
        INVALID_ARGUMENT,
        NOT_FOUND,
        PERMISSION_DENIED,
        POLICY_DENIED,
        UNSUPPORTED_PLATFORM,
        DEPENDENCY_MISSING,
        TIMEOUT,
        INTERNAL,
        UNKNOWN_TOOL,
    }
)


@dataclass
class ToolError:
    code: str
    message: str
    hint: str | None = None
    retryable: bool = False

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
            "retryable": self.retryable,
        }


@dataclass
class ToolResult:
    ok: bool
    data: object = None
    error: ToolError | None = None
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "data": self.data,
            "error": None if self.ok else (self.error.to_dict() if self.error else None),
            "meta": self.meta,
        }


def ok(data: object = None, **meta: object) -> ToolResult:
    return ToolResult(ok=True, data=data, meta=meta)


def err(
    code: str,
    message: str,
    hint: str | None = None,
    retryable: bool = False,
    **meta: object,
) -> ToolResult:
    return ToolResult(
        ok=False,
        data=None,
        error=ToolError(code=code, message=message, hint=hint, retryable=retryable),
        meta=meta,
    )


def items(values: Iterable[object], truncated: bool = False, **meta: object) -> ToolResult:
    values = list(values)
    return ok({"items": values, "count": len(values), "truncated": truncated}, **meta)
