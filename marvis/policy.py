"""策略层：路径边界、平台支持、执行/网络门控与一次性确认令牌。

工具处理器只通过本模块判定是否允许某个动作；所有拒绝都抛 :class:`PolicyError`，
由工具层转换成结构化错误。这里刻意不依赖 ``marvis.contracts``，避免策略层与契约层耦合。
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

INVALID_ARGUMENT = "INVALID_ARGUMENT"
POLICY_DENIED = "POLICY_DENIED"
UNSUPPORTED_PLATFORM = "UNSUPPORTED_PLATFORM"

TOKEN_TTL_SECONDS = 300

_PLATFORM_NAMES = {"win32": "windows", "linux": "linux", "darwin": "darwin"}

# 原始输入以两个斜杠开头即视为 UNC 或设备路径（同时覆盖 // 与 \\ 两种写法）。
_UNC_OR_DEVICE_PREFIX = re.compile(r"^(?:\\\\|//)")

_TOKEN_KEY = secrets.token_bytes(32)
_TOKEN_LOCK = threading.Lock()
_USED_TOKENS: set[str] = set()
_TOKEN_DIGITS_RE = re.compile(r"^[0-9]+$")
_TOKEN_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")

_POSIX_WRITE_DENY = ("/etc", "/bin", "/sbin", "/usr", "/boot", "/sys", "/proc", "/dev")
_DARWIN_WRITE_DENY = ("/System", "/Library", "/Applications", "/usr", "/bin", "/sbin", "/etc")


def _platform_name() -> str:
    return _PLATFORM_NAMES.get(sys.platform, sys.platform)


def _dedupe_resolved_roots(candidates: list[Path]) -> tuple[Path, ...]:
    seen: set[str] = set()
    roots: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        roots.append(resolved)
    return tuple(roots)


def _system_write_deny_roots(platform_name: str | None = None) -> tuple[Path, ...]:
    current = platform_name or _platform_name()
    if current == "windows":
        candidates = [Path(os.environ.get("SystemRoot", r"C:\Windows"))]
        program_files = os.environ.get("ProgramFiles")
        candidates.append(Path(program_files) if program_files else Path(r"C:\Program Files"))
        program_files_x86 = os.environ.get("ProgramFiles(x86)")
        if program_files_x86:
            candidates.append(Path(program_files_x86))
        program_data = os.environ.get("ProgramData")
        candidates.append(Path(program_data) if program_data else Path(r"C:\ProgramData"))
        return _dedupe_resolved_roots(candidates)
    paths = _DARWIN_WRITE_DENY if current == "darwin" else _POSIX_WRITE_DENY
    return _dedupe_resolved_roots([Path(path) for path in paths])


# 写操作永远不允许落在系统目录内，即使它同时位于某个显式写根中。
SYSTEM_WRITE_DENY_ROOTS: tuple[Path, ...] = _system_write_deny_roots()


class PolicyError(Exception):
    """策略拒绝。``code`` 供工具层映射为结构化错误码，``hint`` 始终非空。"""

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint or message or "operation denied by policy"


def _normalize_root(root: Path | str) -> Path:
    return Path(root).expanduser().resolve()


def _roots_from_env(name: str) -> tuple[Path, ...]:
    raw = os.environ.get(name, "")
    return tuple(Path(part) for part in raw.split(os.pathsep) if part.strip())


def _is_within(root: Path, target: Path) -> bool:
    try:
        common = os.path.normcase(os.path.commonpath([str(root), str(target)]))
    except ValueError:  # 不同盘符或混合绝对/相对路径
        return False
    return common == os.path.normcase(str(root))


def _canonical_plan(plan: dict) -> str:
    try:
        return json.dumps(plan, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise PolicyError(
            INVALID_ARGUMENT,
            "plan is not JSON serializable",
            hint="pass a plain JSON-compatible dict",
        ) from exc


def _sign(action_id: str, expiry: str, nonce: str, plan: dict) -> str:
    message = f"{action_id}\n{expiry}\n{nonce}\n{_canonical_plan(plan)}"
    return hmac.new(_TOKEN_KEY, message.encode("utf-8"), hashlib.sha256).hexdigest()


def _token_expiry(token: str) -> int | None:
    parts = token.split(".")
    if len(parts) != 4:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def _prune_used_locked(now: float) -> None:
    for used in list(_USED_TOKENS):
        expiry = _token_expiry(used)
        if expiry is None or expiry < now:
            _USED_TOKENS.discard(used)


class Policy:
    def __init__(
        self,
        *,
        cwd: Path | str,
        allowed_roots: tuple[Path | str, ...],
        write_roots: tuple[Path | str, ...],
        allow_write: bool,
        allow_exec: bool,
        allow_network: bool,
    ) -> None:
        self.cwd = _normalize_root(cwd)
        self.allowed_roots = tuple(_normalize_root(root) for root in allowed_roots)
        self.write_roots = tuple(_normalize_root(root) for root in write_roots)
        self.allow_write = bool(allow_write)
        self.allow_exec = bool(allow_exec)
        self.allow_network = bool(allow_network)
        self.platform = _platform_name()

    @classmethod
    def from_env(
        cls,
        cwd: str | None = None,
        allowed_roots: tuple[Path, ...] | None = None,
        write_roots: tuple[Path, ...] | None = None,
    ) -> "Policy":
        cwd_path = Path(cwd) if cwd is not None else Path.cwd()
        allowed = (
            allowed_roots
            if allowed_roots is not None
            else (_roots_from_env("MARVIS_ALLOWED_ROOTS") or (cwd_path, Path.home()))
        )
        writes = (
            write_roots
            if write_roots is not None
            else (_roots_from_env("MARVIS_WRITE_ROOTS") or (cwd_path,))
        )
        return cls(
            cwd=cwd_path,
            allowed_roots=allowed,
            write_roots=writes,
            allow_write=os.environ.get("MARVIS_ALLOW_WRITE") != "0",
            allow_exec=os.environ.get("MARVIS_ALLOW_EXEC") == "1",
            allow_network=os.environ.get("MARVIS_ALLOW_NETWORK") != "0",
        )

    def resolve_path(self, path: str, *, for_write: bool = False) -> Path:
        if not isinstance(path, str) or not path.strip():
            raise PolicyError(
                INVALID_ARGUMENT,
                "path must be a non-empty string",
                hint="pass a non-empty filesystem path",
            )
        if "\x00" in path:
            raise PolicyError(
                INVALID_ARGUMENT,
                "path contains a NUL byte",
                hint="remove NUL bytes from the path",
            )
        # 前导空白会让 resolve() 把 ``\\?\`` / ``\\.\`` 规范化成另一条路径，故先剥空白再判断。
        if _UNC_OR_DEVICE_PREFIX.match(path.lstrip()):
            raise PolicyError(
                POLICY_DENIED,
                "UNC and device paths are not allowed",
                hint="use a path inside the configured allowed roots",
            )
        try:
            target = Path(path).expanduser().resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyError(
                INVALID_ARGUMENT,
                "path could not be resolved",
                hint="check the path syntax and permissions",
            ) from exc
        if not any(_is_within(root, target) for root in self.allowed_roots):
            raise PolicyError(
                POLICY_DENIED,
                "path is outside the allowed roots",
                hint="use a path inside one of the allowed roots",
            )
        if for_write:
            deny_roots = (
                SYSTEM_WRITE_DENY_ROOTS
                if self.platform == _platform_name()
                else _system_write_deny_roots(self.platform)
            )
            if any(_is_within(root, target) for root in deny_roots):
                raise PolicyError(
                    POLICY_DENIED,
                    "writing to system directories is not allowed",
                    hint="writing to system directories is not allowed",
                )
        if for_write and not any(_is_within(root, target) for root in self.write_roots):
            raise PolicyError(
                POLICY_DENIED,
                "path is outside the write roots",
                hint="use a path inside one of the write roots",
            )
        return target

    def check_platform(self, platforms: tuple[str, ...]) -> None:
        if self.platform not in platforms:
            raise PolicyError(
                UNSUPPORTED_PLATFORM,
                f"action is not supported on platform {self.platform!r}",
                hint=f"supported platforms: {', '.join(platforms) or 'none'}",
            )

    def require_write(self) -> None:
        if not self.allow_write:
            raise PolicyError(
                POLICY_DENIED,
                "write operations are disabled",
                hint="set MARVIS_ALLOW_WRITE=1 to enable writes",
            )

    def require_exec(self) -> None:
        if not self.allow_exec:
            raise PolicyError(
                POLICY_DENIED,
                "command execution is disabled",
                hint="set MARVIS_ALLOW_EXEC=1 to enable command execution",
            )

    def require_network(self) -> None:
        if not self.allow_network:
            raise PolicyError(
                POLICY_DENIED,
                "network access is disabled",
                hint="unset MARVIS_ALLOW_NETWORK=0 to enable network access",
            )

    def make_confirm_token(self, action_id: str, plan: dict) -> str:
        expiry = str(int(time.time()) + TOKEN_TTL_SECONDS)
        nonce = secrets.token_hex(16)
        signature = _sign(action_id, expiry, nonce, plan)
        return f"v1.{expiry}.{nonce}.{signature}"

    def consume_confirm_token(self, action_id: str, plan: dict, token: str) -> None:
        now = time.time()
        with _TOKEN_LOCK:
            _prune_used_locked(now)
            if not isinstance(token, str):
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token is malformed",
                    hint="request a fresh dry-run plan and token",
                )
            parts = token.split(".")
            if len(parts) != 4 or parts[0] != "v1":
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token is malformed",
                    hint="request a fresh dry-run plan and token",
                )
            _, expiry_text, nonce, signature = parts
            if not (
                _TOKEN_DIGITS_RE.match(expiry_text)
                and _TOKEN_HEX_RE.match(nonce)
                and _TOKEN_HEX_RE.match(signature)
            ):
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token is malformed",
                    hint="request a fresh dry-run plan and token",
                )
            expiry = int(expiry_text)
            expected = _sign(action_id, expiry_text, nonce, plan)
            if not hmac.compare_digest(expected, signature):
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token does not match this action",
                    hint="request a fresh dry-run plan and token",
                )
            if now > expiry:
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token has expired",
                    hint="request a fresh dry-run plan and token",
                )
            if token in _USED_TOKENS:
                raise PolicyError(
                    POLICY_DENIED,
                    "confirm token has already been used",
                    hint="request a fresh dry-run plan and token",
                )
            _USED_TOKENS.add(token)
