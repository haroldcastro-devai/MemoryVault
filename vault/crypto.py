"""Cifrado del archivo vault: Scrypt + AES-256-GCM sobre la imagen SQLite."""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"MVLT1\0"
SALT_LEN = 16
NONCE_LEN = 12
KEY_LEN = 32
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1


class VaultCryptoError(Exception):
    pass


@dataclass
class DerivedKey:
    salt: bytes
    key: bytes


def derive_key(password: str, salt: bytes | None = None) -> DerivedKey:
    if not password:
        raise VaultCryptoError("La contraseña no puede estar vacía.")
    if salt is None:
        salt = os.urandom(SALT_LEN)
    if len(salt) != SALT_LEN:
        raise VaultCryptoError("Salt inválido.")
    kdf = Scrypt(salt=salt, length=KEY_LEN, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    key = kdf.derive(password.encode("utf-8"))
    return DerivedKey(salt=salt, key=key)


def encrypt_blob(plaintext: bytes, key: bytes, salt: bytes) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, MAGIC)
    return MAGIC + salt + nonce + ct


def decrypt_blob(blob: bytes, password: str) -> tuple[bytes, DerivedKey]:
    if not blob.startswith(MAGIC):
        raise VaultCryptoError("El archivo no es un vault MemoryVault.")
    offset = len(MAGIC)
    salt = blob[offset : offset + SALT_LEN]
    offset += SALT_LEN
    nonce = blob[offset : offset + NONCE_LEN]
    offset += NONCE_LEN
    ct = blob[offset:]
    derived = derive_key(password, salt)
    try:
        plaintext = AESGCM(derived.key).decrypt(nonce, ct, MAGIC)
    except InvalidTag as exc:
        raise VaultCryptoError("Contraseña incorrecta o archivo dañado.") from exc
    return plaintext, derived
