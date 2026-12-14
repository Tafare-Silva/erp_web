"""
Utilitários de segurança para proteção de credenciais fiscais (ex: senha do certificado A1).
Usa Fernet (AES-128-CBC + HMAC-SHA256) com chave derivada de FISCAL_ENCRYPTION_KEY ou SECRET_KEY.
Compatível retroativamente com senhas armazenadas em texto plano (prefixo 'enc::').
"""

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

ENC_PREFIX = 'enc::'


def _get_fernet() -> Fernet:
    raw_key = os.environ.get('FISCAL_ENCRYPTION_KEY') or getattr(settings, 'SECRET_KEY', 'fallback-key')
    digest = hashlib.sha256(raw_key.encode('utf-8')).digest()
    fernet_key = base64.urlsafe_b64encode(digest)
    return Fernet(fernet_key)


def criptografar_segredo(valor: str) -> str:
    if not valor:
        return ''
    if valor.startswith(ENC_PREFIX):
        return valor
    token = _get_fernet().encrypt(valor.encode('utf-8')).decode('ascii')
    return f'{ENC_PREFIX}{token}'


def descriptografar_segredo(valor: str) -> str:
    if not valor:
        return ''
    if not valor.startswith(ENC_PREFIX):
        return valor
    token = valor[len(ENC_PREFIX):].encode('ascii')
    try:
        return _get_fernet().decrypt(token).decode('utf-8')
    except InvalidToken as exc:
        raise ValueError('Não foi possível descriptografar a senha do certificado digital.') from exc
