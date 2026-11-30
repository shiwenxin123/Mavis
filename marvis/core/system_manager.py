"""
Marvis 系统管理 — 跨平台系统信息、进程、服务、磁盘、网络、清理、修复。

Windows: 使用 PowerShell 查询系统信息。
Linux/macOS: 使用原生命令查询。
可导入使用：
    from marvis.core.system_manager import sys_info, net_info, disk_usage, system_clean
"""

import json
import re
import subprocess
from typing import Optional

from marvis.utils.shell import run_powershell_env, IS_WINDOWS, run

_SECRET_ASSIGN = re.compile(
    r"(?i)([A-Za-z0-9_.-]*(?:token|password|passwd|secret|api[_-]?key)[A-Za-z0-9_.-]*)"
    r"(=|\s+)(\S+)"
)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")


def _redact(text: str) -> str:
    """进程命令行等文本默认打码，避免把 token 打到终端。"""
    text = _JWT_RE.sub("[redacted]", text)
    return _SECRET_ASSIGN.sub(lambda match: match.group(1) + match.group(2) + "[redacted]", text)


def _ps(
    script: str,
    timeout: int = 30,
    env_params: Optional[dict[str, str]] = None,
    *,
    empty_as_list: bool = False,
) -> dict:
    """运行 PowerShell 脚本并返回解析后的 JSON；用户值只通过环境变量传入。

    ``empty_as_list`` 供列表类动作使用：PowerShell 对空集合执行 ``ConvertTo-Json``
    会输出空字符串，此时应表示「没有条目」而不是错误。
    """
    if not IS_WINDOWS:
        return {"error": "此功能仅支持 Windows"}
    stdout, stderr, rc = run_powershell_env(script, env_params or {}, timeout)
    if rc != 0 and not stdout:
        return {"error": stderr or "PowerShell 执行失败"}
    if not stdout.strip():
        return [] if empty_as_list else {"error": stderr or "无输出"}
    try:
        return json.loads(stdout)

    except json.JSONDecodeError:
        return {"raw": stdout, "error": stderr}


def sys_info() -> dict:
    """获取系统基本信息：OS/CPU/RAM/GPU/磁盘"""
    if not IS_WINDOWS:
        return _linux_sys_info()
    return _ps(r"""
$os = Get-CimInstance Win32_OperatingSystem
$cpu = Get-CimInstance Win32_Processor
$ram = Get-CimInstance Win32_PhysicalMemory | Measure-Object Capacity -Sum
$gpu = Get-CimInstance Win32_VideoController
$disk = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3'
@{
    OS         = $os.Caption + ' ' + $os.Version
    Arch       = $os.OSArchitecture
    CPU        = $cpu.Name
    CPUCores   = $cpu.NumberOfCores
    CPULogical = $cpu.NumberOfLogicalProcessors
    RAM_GB     = [math]::Round($ram.Sum / 1GB, 1)
    GPU        = ($gpu | ForEach-Object { $_.Name }) -join ', '
    Disks      = ($disk | ForEach-Object { "$($_.DeviceID) $([math]::Round($_.Size/1GB,0))GB (free: $([math]::Round($_.FreeSpace/1GB,0))GB)" }) -join '; '
    Hostname   = $env:COMPUTERNAME
} | ConvertTo-Json
""")


def _linux_sys_info() -> dict:
    """Linux/macOS 系统信息"""
    import platform
    info = {"OS": f"{platform.system()} {platform.release()}", "Arch": platform.machine(),
            "Hostname": platform.node()}
    try:
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.lower().startswith("model name"):
                        info["CPU"] = line.split(":", 1)[1].strip()
                        break
        except (OSError, IndexError):
            pass

        stdout, _, _ = run(["nproc"], shell=False)
        if stdout:
            try:
                info["CPUCores"] = int(stdout.strip())
            except ValueError:
                pass

        stdout, _, _ = run(["free", "-h"], shell=False)
        for line in stdout.splitlines():
            parts = line.split()
            if len(parts) > 1 and parts[0].lower().rstrip(":") == "mem":
                info["RAM"] = parts[1]
                break

        stdout, _, _ = run(["df", "-h", "/"], shell=False)
        lines = [line for line in stdout.splitlines() if line.strip()]
        if len(lines) >= 2:
            parts = lines[-1].split()
            if len(parts) >= 4:
                info["Disk_Root"] = f"{parts[1]} total, {parts[3]} free"
    except Exception:
        pass
    return info


def net_info() -> dict:
    """获取网络接口信息"""
    if not IS_WINDOWS:
        return _linux_net_info()
    return _ps(r"""
$adapters = Get-NetIPConfiguration | Where-Object { $_.IPv4Address }
$results = @()
foreach ($a in $adapters) {
    $results += @{
        Interface = $a.InterfaceAlias
        IP        = $a.IPv4Address.IPAddress
        Gateway   = if ($a.IPv4DefaultGateway) { $a.IPv4DefaultGateway.NextHop } else { 'N/A' }
        DNS       = ($a.DNSServer | ForEach-Object { $_.ServerAddresses }) -join ', '
    }
}
$results | ConvertTo-Json
""", empty_as_list=True)


def _linux_net_info() -> list:
    stdout, _, _ = run(["ip", "-4", "addr", "show"], shell=False)
    results = []
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "inet":
            results.append({"interface": parts[-1], "ip": parts[1]})
    return results


_PROCESS_SORT_SCRIPTS = {
    "cpu": r"""
Get-Process | Sort-Object -Property CPU -Descending | Select-Object -First {limit} |
    ForEach-Object {{
        @{{ Name=$_.Name; PID=$_.Id; CPU=[math]::Round($_.CPU,1); Memory_MB=[math]::Round($_.WorkingSet64/1MB,1) }}
    }} | ConvertTo-Json
""",
    "memory": r"""
Get-Process | Sort-Object -Property WorkingSet64 -Descending | Select-Object -First {limit} |
    ForEach-Object {{
        @{{ Name=$_.Name; PID=$_.Id; CPU=[math]::Round($_.CPU,1); Memory_MB=[math]::Round($_.WorkingSet64/1MB,1) }}
    }} | ConvertTo-Json
""",
    "name": r"""
Get-Process | Sort-Object -Property Name | Select-Object -First {limit} |
    ForEach-Object {{
        @{{ Name=$_.Name; PID=$_.Id; CPU=[math]::Round($_.CPU,1); Memory_MB=[math]::Round($_.WorkingSet64/1MB,1) }}
    }} | ConvertTo-Json
""",
}

_POSIX_PROCESS_SORT_KEYS = {"cpu": "-pcpu", "memory": "-pmem", "name": "comm"}


def process_list(sort_by: str = "cpu", limit: int = 20) -> list:
    """获取进程列表；``sort_by`` 只接受白名单值并映射到固定脚本。

    多取一行（``limit + 1``），让调用方能够判断结果是否被截断。
    """
    if sort_by not in _PROCESS_SORT_SCRIPTS:
        sort_by = "cpu"
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, 1000))
    requested = limit + 1

    if not IS_WINDOWS:
        return _posix_processes(sort_by, limit)
    return _ps(_PROCESS_SORT_SCRIPTS[sort_by].format(limit=requested), empty_as_list=True)


def _posix_processes(sort_by: str, limit: int) -> list:
    """POSIX 进程列表：只取 ``comm``（程序名，不含参数）并打码，避免泄露令牌。"""
    import platform

    sort_key = _POSIX_PROCESS_SORT_KEYS[sort_by]
    if platform.system() == "Darwin":
        cmd = ["ps", "-axo", "user,pid,pcpu,pmem,comm"]
    else:
        cmd = ["ps", "-eo", "user,pid,pcpu,pmem,comm", f"--sort={sort_key}"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [{"error": str(exc)}]
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        return [{"error": _redact((proc.stderr or "无法获取进程").strip())[:200]}]
    return [{"raw": _redact(line)} for line in lines[: limit + 1]]


_SERVICE_SCRIPT = r"""
$items = Get-Service
$filter = $env:MARVIS_SERVICE_FILTER
if ($filter) {
    $items = $items | Where-Object { $_.Name -like "*$filter*" -or $_.DisplayName -like "*$filter*" }
}
$status = $env:MARVIS_SERVICE_STATUS
if ($status) {
    $items = $items | Where-Object { $_.Status -eq $status }
}
$items | Select-Object Name, DisplayName, Status | ConvertTo-Json
"""


def service_list(filter_name: Optional[str] = None, status: Optional[str] = None) -> list:
    """获取服务列表；过滤值通过环境变量传入固定脚本，不做字符串拼接。"""
    if not IS_WINDOWS:
        command = ["systemctl", "list-units", "--type=service", "--no-pager"]
        if status:
            command.append(f"--state={status.lower()}")
        stdout, _, _ = run(command, shell=False)
        return [{"raw": line} for line in stdout.splitlines() if line.strip()]

    env_params: dict[str, str] = {}
    if filter_name:
        env_params["MARVIS_SERVICE_FILTER"] = str(filter_name)
    if status:
        env_params["MARVIS_SERVICE_STATUS"] = str(status)
    return _ps(_SERVICE_SCRIPT, env_params=env_params, empty_as_list=True)


def disk_usage() -> list:
    """获取磁盘使用情况"""
    if not IS_WINDOWS:
        stdout, _, _ = run(["df", "-h"], shell=False)
        return [{"raw": line} for line in stdout.splitlines() if line.startswith("/dev/")]

    return _ps(r"""
Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
    $total = [math]::Round($_.Size/1GB, 1)
    $free  = [math]::Round($_.FreeSpace/1GB, 1)
    $used  = $total - $free
    @{
        Drive     = $_.DeviceID
        Label     = $_.VolumeName
        Total_GB  = $total
        Used_GB   = [math]::Round($used, 1)
        Free_GB   = $free
        Usage_Pct = if ($total -gt 0) { [math]::Round($used/$total*100, 1) } else { 0 }
    }
} | ConvertTo-Json
""", empty_as_list=True)


_PORT_SCRIPT = r"""
$tcp = Test-NetConnection -ComputerName $env:MARVIS_HOST -Port ([int]$env:MARVIS_PORT) -WarningAction SilentlyContinue
@{ Host=$env:MARVIS_HOST; Port=[int]$env:MARVIS_PORT; IsOpen=$tcp.TcpTestSucceeded } | ConvertTo-Json
"""


def port_check(port: int, host: str = "127.0.0.1") -> dict:
    """检查端口是否开放；端口校验范围，host 通过环境变量传入。"""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return {"error": f"端口必须是 1..65535 的整数: {port!r}"}
    if not isinstance(host, str) or not host.strip() or len(host) > 255 or "\x00" in host:
        return {"error": "host 必须是非空且不超过 255 个字符的字符串"}
    if IS_WINDOWS:
        return _ps(
            _PORT_SCRIPT,
            env_params={"MARVIS_HOST": host, "MARVIS_PORT": str(port)},
        )
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect((host, port))
        return {"Host": host, "Port": port, "IsOpen": True}
    except Exception:
        return {"Host": host, "Port": port, "IsOpen": False}
    finally:
        s.close()


_FIREWALL_QUERY = "Get-NetFirewallRule | Where-Object { $_.Enabled -eq 'True' }"
_FIREWALL_DIRECTIONS = {"inbound": "Inbound", "outbound": "Outbound"}


def firewall_rules(direction: Optional[str] = None) -> list:
    """获取防火墙规则；``direction`` 只接受 inbound/outbound，映射到固定脚本。"""
    if not IS_WINDOWS:
        return [{"error": "防火墙查询仅支持 Windows"}]
    if direction is None:
        script = _FIREWALL_QUERY
    else:
        normalized = str(direction).lower()
        if normalized not in _FIREWALL_DIRECTIONS:
            return [{"error": f"不支持的 direction: {direction!r}"}]
        script = (
            f"{_FIREWALL_QUERY} | Where-Object "
            f"{{ $_.Direction -eq '{_FIREWALL_DIRECTIONS[normalized]}' }}"
        )
    script += " | Select-Object DisplayName, Direction, Action, Profile | ConvertTo-Json"
    return _ps(script, empty_as_list=True)


def system_clean() -> list:
    """扫描可清理的系统临时文件"""
    if not IS_WINDOWS:
        stdout, _, _ = run("du -sh /tmp /var/tmp ~/.cache 2>/dev/null")
        return [{"raw": stdout}] if stdout else [{"message": "Linux 清理扫描"}]

    return _ps(r"""
$results = @()
$tempPaths = @($env:TEMP, "$env:LOCALAPPDATA\Temp", "C:\Windows\Temp")
foreach ($p in $tempPaths) {
    if (Test-Path $p) {
        $files = Get-ChildItem $p -Recurse -ErrorAction SilentlyContinue | Where-Object { -not $_.PSIsContainer }
        $size = ($files | Measure-Object Length -Sum).Sum
        $results += @{Category="临时文件"; Path=$p; FileCount=$files.Count; Size_MB=[math]::Round($size/1MB,1)}
    }
}
$thumbPath = "$env:LOCALAPPDATA\Microsoft\Windows\Explorer"
if (Test-Path $thumbPath) {
    $thumbs = Get-ChildItem $thumbPath -Filter "thumbcache_*" -ErrorAction SilentlyContinue
    $size = ($thumbs | Measure-Object Length -Sum).Sum
    $results += @{Category="缩略图缓存"; Path=$thumbPath; FileCount=$thumbs.Count; Size_MB=[math]::Round($size/1MB,1)}
}
$wuPath = "C:\Windows\SoftwareDistribution\Download"
if (Test-Path $wuPath) {
    $files = Get-ChildItem $wuPath -Recurse -ErrorAction SilentlyContinue | Where-Object { -not $_.PSIsContainer }
    $size = ($files | Measure-Object Length -Sum).Sum
    $results += @{Category="Windows更新缓存"; Path=$wuPath; FileCount=$files.Count; Size_MB=[math]::Round($size/1MB,1)}
}
$results | ConvertTo-Json
""", empty_as_list=True)


_NET_REPAIR_STEPS = [
    {"step": "刷新DNS缓存", "command": ["ipconfig", "/flushdns"]},
    {"step": "释放IP地址", "command": ["ipconfig", "/release"]},
    {"step": "重新获取IP", "command": ["ipconfig", "/renew"]},
    {"step": "重置Winsock", "command": ["netsh", "winsock", "reset"]},
    {"step": "重置IP配置", "command": ["netsh", "int", "ip", "reset"]},
    {"step": "重新注册DNS", "command": ["ipconfig", "/registerdns"]},
]


def net_repair_plan() -> list[dict]:
    """返回网络修复的固定步骤；预览与执行共用同一份列表。"""
    return [
        {"step": item["step"], "command": list(item["command"])}
        for item in _NET_REPAIR_STEPS
    ]


def net_repair(execute: bool = True) -> list:
    """网络修复：刷新 DNS / 释放并重新获取 IP / 重置 Winsock 与 IP / 注册 DNS。

    ``execute=False`` 只返回固定步骤预览，绝不执行命令；工具层只有在通过
    ``MARVIS_ALLOW_EXEC`` 门控和一次性确认令牌后才会以默认值调用（执行）。
    """
    if not IS_WINDOWS:
        return [{
            "step": "网络修复",
            "status": "skipped",
            "note": "非 Windows 不自动改网络。请手动检查 NetworkManager 或 systemd-resolved。",
        }]

    if not execute:
        return [
            {
                "step": item["step"],
                "command": item["command"],
                "status": "preview",
                "note": "未执行。确认后使用 marvis system repair --execute",
            }
            for item in net_repair_plan()
        ]

    steps = []
    for item in net_repair_plan():
        stdout, stderr, rc = run(item["command"], shell=False, timeout=30)
        steps.append({"step": item["step"], "success": rc == 0, "output": stdout or stderr})
    return steps


def env_vars(scope: str = "user") -> dict:
    """获取环境变量"""
    import os
    if scope == "system":
        return dict(os.environ)
    return {k: v for k, v in os.environ.items() if not k.startswith("_")}


def startup_list() -> list:
    """获取开机启动项"""
    if not IS_WINDOWS:
        stdout, _, _ = run("systemctl list-unit-files --type=service --state=enabled --no-pager")
        return [{"raw": l} for l in stdout.split("\n") if l.strip()]
    return _ps("Get-CimInstance Win32_StartupCommand | Select-Object Name, Command, Location | ConvertTo-Json", empty_as_list=True)


def power_plan() -> dict:
    """获取电源计划"""
    if not IS_WINDOWS:
        return {"message": "电源计划查询仅支持 Windows"}
    stdout, _, _ = run("powercfg /getactivescheme", timeout=10)
    return {"active_scheme": stdout}
