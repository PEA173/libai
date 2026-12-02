"""
URL 安全验证器
防止 SSRF 攻击：拦截内网 IP、保留地址、非 HTTPS 请求。
"""
import ipaddress
import socket
import logging
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_PRIVATE_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]


def is_private_ip(hostname: str) -> bool:
    """检查主机名/IP 是否为内网或保留地址"""
    try:
        addr = ipaddress.ip_address(hostname)
        return any(addr in net for net in _PRIVATE_NETWORKS)
    except ValueError:
        try:
            resolved_ips = socket.getaddrinfo(hostname, None)
            for res in resolved_ips:
                ip_str = res[4][0]
                try:
                    ip = ipaddress.ip_address(ip_str)
                    if any(ip in net for net in _PRIVATE_NETWORKS):
                        return True
                except ValueError:
                    continue
        except socket.gaierror as exc:
            logger.debug("[url_validator] Suppressed: %s", exc)
    return False


def validate_url(url: str, allow_redirects: bool = False) -> str:
    """
    验证 URL 安全性：
    1. 只允许 https 协议
    2. 拦截内网/保留 IP 地址

    Raises:
        ValueError: URL 不安全
    """
    url = url.strip()
    if not url:
        raise ValueError("URL 不能为空")

    parsed = urlparse(url)
    if parsed.scheme not in ("https",):
        raise ValueError(f"不支持的协议: {parsed.scheme}，仅允许 https")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("无法解析 URL 主机名")

    if is_private_ip(hostname):
        raise ValueError(f"禁止访问内网地址: {hostname}")

    logger.info(f"[URL 验证] 通过: {url[:80]}...")
    return url