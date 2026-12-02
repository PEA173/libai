"""
API Key 加密与掩码工具
使用 Fernet 对称加密（基于 SECRET_KEY 派生），
掩码格式：保留前 4 位和后 4 位，中间用 **** 替代。
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app.core.pipeline_config import settings

logger = logging.getLogger(__name__)

# Fernet token 的前缀特征（用于区分"是否本模块产出的密文格式"）
_FERNET_PREFIX = "gAAAAA"
# SECRET_KEY 建议最小长度（强度提醒）
_MIN_SECRET_KEY_LENGTH = 32


def _get_fernet() -> Fernet:
    """从 SECRET_KEY 派生 Fernet 密钥；未配置环境变量时在 CONFIG_DIR/.secret_key 持久化固定密钥，防止重启后已保存的 API Key 解密失败。"""
    key = settings.SECRET_KEY
    if not key:
        from app.core.paths import CONFIG_DIR
        key_file = CONFIG_DIR / ".secret_key"
        try:
            if key_file.is_file():
                saved = key_file.read_text(encoding="utf-8").strip()
                if len(saved) >= 16:
                    key = saved
        except Exception as exc:
            logger.debug("[安全] 读取持久化 .secret_key 失败: %s", exc)
        if not key:
            import secrets
            key = secrets.token_urlsafe(32)
            try:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                key_file.write_text(key, encoding="utf-8")
            except Exception as exc:
                logger.warning("[安全] 持久化 .secret_key 失败，退回会话临时密钥: %s", exc)
        settings.SECRET_KEY = key
    derived = hashlib.sha256(key.encode()).digest()
    fernet_key = base64.urlsafe_b64encode(derived)
    return Fernet(fernet_key)


# P0-B-1：SECRET_KEY 完整性检查（只告警，不修复、不旋转、不改 .env）
_fernet_health_checked = False


def check_fernet_health() -> None:
    """启动/导入时检查 Fernet 加密能力（幂等，只告警）。

    覆盖：SECRET_KEY 缺失、长度不足、加密能力不可用。
    不做任何修复（禁止自动生成替换密钥、禁止旋转、禁止改 .env）。
    """
    global _fernet_health_checked
    if _fernet_health_checked:
        return
    _fernet_health_checked = True

    key = settings.SECRET_KEY
    if not key:
        logger.warning(
            "[安全] SECRET_KEY 未设置：Fernet 加密能力不可用，"
            "若此时加密落盘密钥，重启后（会话级临时密钥变化）将无法解密。"
            "请在 .env 配置固定的 SECRET_KEY。"
        )
        return
    if len(key) < _MIN_SECRET_KEY_LENGTH:
        logger.warning(
            f"[安全] SECRET_KEY 长度不足（{len(key)} 字符 < {_MIN_SECRET_KEY_LENGTH}），"
            "强度偏低，建议使用随机生成的 32+ 字符密钥。"
        )
    try:
        _get_fernet()
    except Exception as e:
        # 只告警异常类型，不泄露密钥本身
        logger.error("[安全] Fernet 加密能力不可用：初始化失败（%s）", type(e).__name__)
        return
    logger.info("[安全] Fernet 加密能力正常（基于 SECRET_KEY）。")


def _decrypt_failure_reason(ciphertext: str, exc: Exception) -> str:
    """分类解密失败原因（供日志诊断，不泄露明文/密钥本身）。

    说明：Fernet 以 HMAC-SHA256 保护 token，密钥不匹配与数据被篡改都会抛
    InvalidToken，密码学上无法进一步区分，这里如实标注为"损坏或密钥不匹配"。
    """
    if not isinstance(exc, InvalidToken):
        return f"非预期解密异常（{type(exc).__name__}）"
    return "密文验证失败（数据损坏 或 SECRET_KEY 不匹配，Fernet 无法再细分）"


def encrypt_api_key(plaintext: str) -> str:
    """加密 API Key"""
    if not plaintext:
        return ""
    f = _get_fernet()
    return f.encrypt(plaintext.encode()).decode()


def decrypt_api_key(ciphertext: str) -> str:
    """解密 API Key

    接口保持不变：失败返回 ""（兼容既有调用方）。
    但增强为可诊断、可告警、不泄露明文：
    - 空值输入：静默返回 ""
    - 密文格式错误（非 Fernet token）：告警并返回 ""
    - 数据损坏 / SECRET_KEY 不匹配：告警并返回 ""
    """
    if not ciphertext:
        return ""
    if not ciphertext.startswith(_FERNET_PREFIX):
        logger.warning("[安全] 解密失败：密文格式错误（非 Fernet token 前缀）")
        return ""
    f = _get_fernet()
    try:
        return f.decrypt(ciphertext.encode()).decode()
    except Exception as e:
        logger.warning("[安全] 解密失败：%s", _decrypt_failure_reason(ciphertext, e))
        return ""


def mask_api_key(key: str) -> str:
    """掩码 API Key：保留前 4 位和后 4 位"""
    if not key or len(key) <= 8:
        return "****"
    return key[:4] + "****" + key[-4:]


def has_api_key(key: str) -> bool:
    """判断是否有有效的 API Key"""
    return bool(key and key.strip())


# 模块导入即执行一次健康检查（幂等）
check_fernet_health()