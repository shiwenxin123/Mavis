"""敏感信息脱敏：工具输出在返回给调用方之前去掉密钥中间部分。

匹配常见的 ``key=value`` 赋值、``sk-`` 前缀令牌与 PEM 私钥块。保留前 4 后 4
个字符，其余用 ``*`` 替换；过短的密钥减少保留位数，避免整体泄露。
"""

import re

_KEY_VALUE_RE = re.compile(
    r"(?i)\b(api[_-]?key|apikey|token|secret|password|passwd|pwd)\b"
    r"(\s*[=:]\s*)(['\"]?)([A-Za-z0-9_\-]{8,})"
)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----.*?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    re.DOTALL,
)

_PRIVATE_KEY_PLACEHOLDER = "-----BEGIN PRIVATE KEY-----[REDACTED]-----END PRIVATE KEY-----"


def _mask(secret: str) -> str:
    """保留前 4 后 4，其余掩码；短密钥只保留前 2 后 2。"""
    length = len(secret)
    if length <= 8:
        return secret[:2] + "*" * (length - 4) + secret[-2:]
    return secret[:4] + "*" * (length - 8) + secret[-4:]


def _mask_key_value(match: re.Match[str]) -> str:
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{_mask(match.group(4))}"


def _mask_sk_token(match: re.Match[str]) -> str:
    token = match.group(0)
    return "sk-" + _mask(token[3:])


def redact(text: str) -> str:
    """返回脱敏后的文本；非字符串输入原样返回。"""
    if not isinstance(text, str):
        return text
    text = _PRIVATE_KEY_RE.sub(_PRIVATE_KEY_PLACEHOLDER, text)
    text = _KEY_VALUE_RE.sub(_mask_key_value, text)
    return _SK_TOKEN_RE.sub(_mask_sk_token, text)


def redact_data(value):
    """递归脱敏 dict/list/tuple 中的字符串值，键保持不变。"""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_data(item) for item in value)
    return value
