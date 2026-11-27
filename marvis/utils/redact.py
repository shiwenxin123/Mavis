"""敏感信息脱敏：工具输出在返回给调用方之前去掉密钥中间部分。

匹配常见的 ``key=value`` / ``key: value`` / ``key value`` 赋值、JSON 风格
``"key": "value"``、``sk-`` 前缀令牌与 PEM 私钥块。保留前 4 后 4 个字符，其余用
``*`` 替换；过短的密钥整体掩码。``redact_data`` 还会按键名识别
``PASSWORD`` / ``TOKEN`` / ``SECRET`` 等映射项，直接掩码其字符串值。
"""

import re

_KEY_NAME = (
    r"(?:api[_-]?key|apikey|access[_-]?key|secret[_-]?key|secret|token|"
    r"password|passwd|pwd|credential|url|dsn|conn|uri)"
)
_KEY_VALUE_RE = re.compile(
    r"(?i)(?P<key>" + _KEY_NAME + r"[A-Za-z0-9_\-]*)"
    r"(?P<sep>\s*[\"']?\s*(?:[=:]\s*|\s+))"
    r"(?P<quote>[\"']?)"
    r"(?P<secret>[^\s\"',;}\)\]]{8,})"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:api[_-]?key|apikey|access[_-]?key|token|secret|passwd|password|pwd|"
    r"credential|url|dsn|conn|uri)"
)
_CREDENTIAL_URL_RE = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)"
    r"(?P<user>[^/\s:@]+)"
    r":(?P<password>[^/\s@]+)@"
)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----.*?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    re.DOTALL,
)

_PRIVATE_KEY_PLACEHOLDER = "-----BEGIN PRIVATE KEY-----[REDACTED]-----END PRIVATE KEY-----"


def _mask(secret: str) -> str:
    """保留前 4 后 4，其余掩码；短密钥减少保留位数或整体掩码。"""
    length = len(secret)
    if length <= 4:
        return "*" * length
    if length <= 8:
        return secret[:2] + "*" * (length - 4) + secret[-2:]
    return secret[:4] + "*" * (length - 8) + secret[-4:]


def _mask_key_value(match: re.Match[str]) -> str:
    return (
        match.group("key")
        + match.group("sep")
        + match.group("quote")
        + _mask(match.group("secret"))
    )


def _mask_sk_token(match: re.Match[str]) -> str:
    token = match.group(0)
    return "sk-" + _mask(token[3:])


def _mask_credential_url(match: re.Match[str]) -> str:
    """只掩码带用户名与密码的 URL 连接串中的密码部分。"""
    return (
        match.group("scheme")
        + match.group("user")
        + ":"
        + _mask(match.group("password"))
        + "@"
    )


def redact(text: str) -> str:
    """返回脱敏后的文本；非字符串输入原样返回。"""
    if not isinstance(text, str):
        return text
    text = _PRIVATE_KEY_RE.sub(_PRIVATE_KEY_PLACEHOLDER, text)
    text = _CREDENTIAL_URL_RE.sub(_mask_credential_url, text)
    text = _KEY_VALUE_RE.sub(_mask_key_value, text)
    return _SK_TOKEN_RE.sub(_mask_sk_token, text)


def redact_data(value):
    """递归脱敏 dict/list/tuple 中的字符串值，键保持不变。

    映射键名命中敏感词（如 ``DB_PASSWORD``、``GITHUB_TOKEN``、
    ``AWS_SECRET_ACCESS_KEY``）时，直接掩码该字符串值，而不是按其内容再匹配。
    """
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if (
                isinstance(key, str)
                and _SENSITIVE_KEY_RE.search(key)
                and isinstance(item, str)
            ):
                result[key] = _mask(item)
            else:
                result[key] = redact_data(item)
        return result
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_data(item) for item in value)
    return value
