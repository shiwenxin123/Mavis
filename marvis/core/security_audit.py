"""
Marvis 安全巡检 — 敏感文件扫描、端口检查、账户审计、防火墙检查。

可导入使用：
    from marvis.core.security_audit import (
        check_sensitive_files, check_open_ports,
        check_user_accounts, check_firewall, full_audit
    )
"""

import ipaddress
import json
import os
import re
import subprocess
import sys
from typing import Optional

from marvis.utils.shell import run_powershell


def _run_ps(script: str, timeout: int = 30) -> tuple:
    """运行 PowerShell 脚本（统一走 UTF-8 安全的 shell runner）。"""
    return run_powershell(script, timeout=timeout)


SENSITIVE_PATTERNS = [
    (r"-----BEGIN (RSA |EC |DSA )?PRIVATE KEY-----", "私钥文件", "高"),
    (r'(?:password|passwd|pwd)\s*[=:]\s*\S+', "明文密码", "高"),
    (r'(?:api[_-]?key|apikey|secret[_-]?key)\s*[=:]\s*["\']?\w{8,}', "API 密钥", "高"),
    (r'(?:access[_-]?token|auth[_-]?token)\s*[=:]\s*["\']?\w{8,}', "访问令牌", "高"),
    (r'(?:jdbc|mysql|postgres|mongodb)://\S+:\S+@\S+', "数据库连接串", "高"),
    (r"AKIA[0-9A-Z]{16}", "AWS Access Key", "高"),
    (r"AIza[0-9A-Za-z\-_]{35}", "Google API Key", "中"),
    (r"ghp_[0-9a-zA-Z]{36}", "GitHub Token", "高"),
    (r"sk-[0-9a-zA-Z]{20,}", "OpenAI API Key", "高"),
    (r"eyJ[a-zA-Z0-9_-]*\.eyJ[a-zA-Z0-9_-]*\.[a-zA-Z0-9_-]*", "JWT Token", "中"),
]

SENSITIVE_FILENAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".npmrc", ".pypirc", ".netrc", "_netrc",
    "credentials.json", "service-account.json", "client_secret.json",
    ".htpasswd", "wp-config.php",
}

_SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv"}


def _is_within_real(root_real: str, path_real: str) -> bool:
    """比较 realpath 后 path 是否位于 root 内（不跟随 root 之外的文件符号链接）。"""
    try:
        common = os.path.normcase(os.path.commonpath([root_real, path_real]))
    except ValueError:  # 不同盘符
        return False
    return common == os.path.normcase(root_real)


def check_sensitive_files(root: str) -> list[dict]:
    """扫描目录中的敏感文件"""
    findings = []
    root_real = os.path.realpath(root)
    ext_skip = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
                ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".avi",
                ".zip", ".rar", ".7z", ".gz", ".exe", ".dll", ".so", ".dylib"}

    skip_dirs = {".git", "node_modules", "__pycache__", "venv", ".venv"}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for f in filenames:
            ext = os.path.splitext(f)[1].lower()
            if ext in ext_skip:
                continue
            full = os.path.join(dirpath, f)
            rel = os.path.relpath(full, root)

            if f in SENSITIVE_FILENAMES:
                findings.append({
                    "type": "敏感文件名", "file": rel,
                    "detail": f"发现敏感文件: {f}", "severity": "高"
                })
                continue

            try:
                # 只读取 realpath 仍位于 root 内的文件；指向外部的符号链接只按名称报告。
                if not _is_within_real(root_real, os.path.realpath(full)):
                    continue
                size = os.path.getsize(full)
                if size > 500_000 or size == 0:
                    continue
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()
                for pattern, desc, severity in SENSITIVE_PATTERNS:
                    matches = re.findall(pattern, content, re.IGNORECASE)
                    if matches:
                        findings.append({
                            "type": "敏感内容", "file": rel,
                            "detail": desc, "severity": severity,
                            "count": len(matches),
                        })
                        break
            except (PermissionError, OSError, ValueError):
                continue
    return findings


def summarize_sensitive_files(root: str) -> dict:
    """只读汇总敏感文件。不返回文件正文，也不改动目录。"""
    if not isinstance(root, str) or not root.strip() or "\x00" in root:
        raise ValueError("目录路径无效")
    abs_root = os.path.abspath(os.path.expanduser(root))
    if not os.path.isdir(abs_root):
        raise ValueError(f"目录不存在: {root}")
    files_scanned = 0
    for dirpath, dirnames, filenames in os.walk(abs_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        files_scanned += len(filenames)
    findings = check_sensitive_files(abs_root)
    by_severity = {"高": 0, "中": 0, "低": 0}
    for item in findings:
        severity = str(item.get("severity") or "低")
        by_severity[severity] = by_severity.get(severity, 0) + 1
    return {
        "root": abs_root,
        "files_scanned": files_scanned,
        "finding_count": len(findings),
        "by_severity": by_severity,
        "findings": findings,
        "preview": True,
        "deleted": False,
    }


_WILDCARD_ADDRESSES = {"", "0.0.0.0", "::", "[::]", "0:0:0:0:0:0:0:0", "*"}


def _assess_port_risk(port: int, address: str) -> dict:
    """评估端口风险"""
    high_risk = {22: "SSH", 23: "Telnet", 445: "SMB", 3389: "RDP",
                 5900: "VNC", 6379: "Redis", 27017: "MongoDB", 9200: "Elasticsearch"}
    med_risk = {80: "HTTP", 443: "HTTPS", 3000: "Dev Server", 8080: "HTTP Proxy",
                8443: "HTTPS Alt", 8888: "Jupyter", 5000: "Flask Dev"}
    if port in high_risk:
        return {"level": "高", "reason": f"{high_risk[port]} 服务暴露"}
    if port in med_risk:
        return {"level": "中", "reason": f"{med_risk[port]} 服务在 {port} 端口"}
    if address in _WILDCARD_ADDRESSES:
        return {"level": "中", "reason": "监听所有网络接口"}
    if address == "127.0.0.1":
        return {"level": "低", "reason": "仅本地访问"}
    return {"level": "低", "reason": "未知服务"}


PROC_NET_DIR = "/proc/net"
PROBE_UNAVAILABLE_MESSAGE = "当前平台没有可用的端口探测工具（lsof）"


def _probe_error(detail: str) -> str:
    """给探针失败加上统一前缀，工具层据此映射为 UNSUPPORTED_PLATFORM。"""
    return f"{PROBE_UNAVAILABLE_MESSAGE}: {detail}"


def _decode_proc_address(raw: str, *, ipv6: bool) -> tuple[str, int]:
    """把 ``/proc/net/tcp`` 的 ``HEXADDR:HEXPORT`` 解码为 (地址, 端口)。

    内核按 32 位小端字分组存储地址：IPv4 反转 4 个字节；IPv6 每 8 个十六进制字符
    为一组、组内反转后再拼接。
    """
    address_hex, port_hex = raw.split(":")
    port = int(port_hex, 16)
    address_bytes = bytes.fromhex(address_hex)
    if ipv6:
        if len(address_bytes) != 16:
            raise ValueError("invalid IPv6 address length")
        network_bytes = b"".join(address_bytes[i : i + 4][::-1] for i in range(0, 16, 4))
        return str(ipaddress.IPv6Address(network_bytes)), port
    if len(address_bytes) != 4:
        raise ValueError("invalid IPv4 address length")
    return str(ipaddress.IPv4Address(bytes(reversed(address_bytes)))), port


def _parse_proc_net(path: str, *, ipv6: bool) -> Optional[list[dict]]:
    """解析一个 ``/proc/net/tcp[6]`` 文件。

    文件不可读时返回 ``None``；文件为空或存在不可解析的非表头行时抛 ``ValueError``，
    避免把损坏的数据静默当成“没有监听端口”。
    """
    entries: list[dict] = []
    try:
        fh = open(path, "r", encoding="utf-8", errors="ignore")
    except OSError:
        return None
    with fh:
        header = next(fh, None)
        if header is None:
            raise ValueError("文件为空")
        for line_number, line in enumerate(fh, start=2):
            parts = line.split()
            if not parts:
                continue
            if len(parts) < 4:
                raise ValueError(f"第 {line_number} 行格式不可识别")
            if parts[3] != "0A":  # 0A = LISTEN
                continue
            try:
                address, port = _decode_proc_address(parts[1], ipv6=ipv6)
            except (ValueError, OSError) as exc:
                raise ValueError(f"第 {line_number} 行地址不可解析") from exc
            entries.append(
                {
                    "address": address,
                    "port": port,
                    "pid": 0,
                    "process": "",
                    "risk": _assess_port_risk(port, address),
                }
            )
    return entries


def _dedupe_ports(entries: list[dict]) -> list[dict]:
    """按 (address, port) 去重并按端口排序。"""
    seen: set[tuple[str, int]] = set()
    result: list[dict] = []
    for entry in sorted(entries, key=lambda item: (item["port"], item["address"])):
        key = (entry["address"], entry["port"])
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def _linux_open_ports(proc_dir: Optional[str] = None) -> list[dict]:
    """从 ``/proc/net/tcp[6]`` 读取监听端口；任何失败都返回错误字典，绝不返回 ``[]``。"""
    base = proc_dir if proc_dir is not None else PROC_NET_DIR
    entries: list[dict] = []
    found = False
    for name, ipv6 in (("tcp", False), ("tcp6", True)):
        path = os.path.join(base, name)
        try:
            parsed = _parse_proc_net(path, ipv6=ipv6)
        except ValueError as exc:
            return [{"error": _probe_error(f"无法解析 {path}: {exc}")}]
        except OSError as exc:
            return [{"error": _probe_error(f"读取 {path} 失败: {exc}")}]
        if parsed is None:
            continue
        found = True
        entries.extend(parsed)
    if not found:
        return [{"error": _probe_error(f"无法读取 {base}/tcp 或 tcp6")}]
    if not entries:
        return [{"error": _probe_error(f"未从 {base}/tcp[6] 解析到监听端口")}]
    return _dedupe_ports(entries)


def _parse_lsof_name(name: str, pid: int, process: str) -> Optional[dict]:
    host, separator, port_text = name.rpartition(":")
    if not separator:
        return None
    try:
        port = int(port_text)
    except ValueError:
        return None
    address = host.strip("[]") or "*"
    return {
        "address": address,
        "port": port,
        "pid": pid,
        "process": process,
        "risk": _assess_port_risk(port, address),
    }


def _parse_lsof_output(output: str) -> list[dict]:
    """解析 ``lsof -Fpcn`` 的字段记录。"""
    entries: list[dict] = []
    pid = 0
    process = ""
    for line in output.splitlines():
        if not line:
            continue
        tag, value = line[0], line[1:]
        if tag == "p":
            try:
                pid = int(value)
            except ValueError:
                pid = 0
        elif tag == "c":
            process = value
        elif tag == "n":
            entry = _parse_lsof_name(value, pid, process)
            if entry is not None:
                entries.append(entry)
    return _dedupe_ports(entries)


def _lsof_open_ports() -> list[dict]:
    """Darwin 等无 ``/proc`` 的平台使用 lsof；任何失败都返回错误字典，绝不返回 ``[]``。"""
    try:
        result = subprocess.run(
            ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpcn"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
    except FileNotFoundError:
        return [{"error": PROBE_UNAVAILABLE_MESSAGE}]
    except Exception as exc:
        return [{"error": _probe_error(f"lsof 执行失败: {exc}")}]
    if result.returncode != 0:
        detail = result.stderr.strip() or f"lsof 退出码 {result.returncode}"
        return [{"error": _probe_error(detail)}]
    entries = _parse_lsof_output(result.stdout)
    if not entries:
        return [{"error": _probe_error("lsof 未返回监听端口")}]
    return entries


def _windows_open_ports() -> list[dict]:
    """Windows 监听端口查询（原有 PowerShell 实现）。"""
    out, err, rc = _run_ps("Get-NetTCPConnection -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess | Sort-Object LocalPort | ConvertTo-Json")
    if rc != 0 or not out:
        detail = err.strip() or "监听端口查询失败"
        return [{"error": f"监听端口查询失败: {detail}"}]
    try:
        ports = json.loads(out)
        if isinstance(ports, dict):
            ports = [ports]
        result = []
        seen = set()
        for p in ports:
            key = (p.get("LocalAddress", ""), p.get("LocalPort", 0))
            if key in seen:
                continue
            seen.add(key)
            try:
                pid = int(p.get("OwningProcess", 0) or 0)
            except (TypeError, ValueError):
                pid = 0
            proc_name = ""
            if pid:
                try:
                    proc = subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).ProcessName"],
                        capture_output=True, text=True, encoding="utf-8", timeout=5)
                    proc_name = proc.stdout.strip()
                except Exception:
                    pass
            risk = _assess_port_risk(p.get("LocalPort", 0), p.get("LocalAddress", ""))
            result.append({"address": p.get("LocalAddress", ""), "port": p.get("LocalPort", 0),
                           "pid": pid, "process": proc_name, "risk": risk})
        return result
    except json.JSONDecodeError:
        return [{"error": "监听端口查询结果不可解析"}]


def check_open_ports() -> list[dict]:
    """检查本机监听端口。

    优先读取 ``/proc/net``（Linux 与测试可注入的目录），其次走 Windows PowerShell，
    最后尝试 Darwin 的 lsof。探针不可用时返回单元素错误字典，绝不把失败当成
    “没有监听端口”。
    """
    if os.path.isdir(PROC_NET_DIR):
        return _linux_open_ports()
    if sys.platform == "win32":
        return _windows_open_ports()
    return _lsof_open_ports()

def check_user_accounts() -> list[dict]:
    """检查本地用户账户"""
    out, _, _ = _run_ps("Get-LocalUser | Select-Object Name, Enabled, Description, PasswordRequired, LastLogon | ConvertTo-Json")
    if not out:
        return []
    try:
        users = json.loads(out)
        if isinstance(users, dict):
            users = [users]
        result = []
        for u in users:
            risks = []
            if u.get("Enabled") and not u.get("PasswordRequired"):
                risks.append("账户已启用但未要求密码")
            if u.get("Name", "").lower() in ("admin", "administrator", "root", "test", "guest"):
                if u.get("Enabled"):
                    risks.append(f"高危用户名 '{u['Name']}' 已启用")
            result.append({
                "name": u.get("Name", ""),
                "enabled": u.get("Enabled", False),
                "password_required": u.get("PasswordRequired", True),
                "last_logon": str(u.get("LastLogon", "")),
                "risks": risks,
            })
        return result
    except json.JSONDecodeError:
        return []


def check_firewall() -> dict:
    """检查防火墙状态"""
    ps = """
@{
    Domain = (Get-NetFirewallProfile -Profile Domain).Enabled
    Private = (Get-NetFirewallProfile -Profile Private).Enabled
    Public = (Get-NetFirewallProfile -Profile Public).Enabled
} | ConvertTo-Json
"""
    out, _, _ = _run_ps(ps)
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"error": "无法获取防火墙状态"}


def check_windows_update() -> str:
    """检查 Windows 更新状态"""
    ps = """
$sess = New-Object -ComObject Microsoft.Update.Session
$searcher = $sess.CreateUpdateSearcher()
$result = $searcher.Search("IsInstalled=0")
@{
    PendingUpdates = $result.Updates.Count
} | ConvertTo-Json
"""
    out, _, _ = _run_ps(ps)
    try:
        data = json.loads(out)
        return f"待更新: {data.get('PendingUpdates', '?')} 个"
    except Exception:
        return out or "无法获取更新状态"


def full_audit(root: Optional[str] = None) -> dict:
    """执行完整安全巡检"""
    if root is None:
        root = os.getcwd()
    return {
        "sensitive_files": check_sensitive_files(os.path.abspath(root)),
        "open_ports": check_open_ports(),
        "user_accounts": check_user_accounts(),
        "firewall": check_firewall(),
        "windows_update": check_windows_update(),
    }
