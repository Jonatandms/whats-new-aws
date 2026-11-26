"""Hashing de entradas de feed y generación de ids cortos para callback_data."""
import hashlib


def entry_hash(guid_or_link: str) -> str:
    """Hash sha256 hex completo (64 chars) usado como SK en DynamoDB."""
    return hashlib.sha256(guid_or_link.strip().encode("utf-8")).hexdigest()


def short_id(guid_or_link: str, length: int = 10) -> str:
    """Id corto (hex) derivado del mismo hash, para caber en callback_data
    de Telegram (límite de 64 bytes). 10 hex chars = 40 bits, suficiente
    para evitar colisiones dentro del puñado de items de un digest diario."""
    return entry_hash(guid_or_link)[:length]
