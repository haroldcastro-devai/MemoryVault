import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vault.crypto import (  # noqa: E402
    KEY_LEN,
    MAGIC,
    NONCE_LEN,
    SALT_LEN,
    VaultCryptoError,
    decrypt_blob,
    derive_key,
    encrypt_blob,
)


class CryptoTests(unittest.TestCase):
    def test_derive_key_is_deterministic_per_salt(self) -> None:
        salt = b"\x01" * SALT_LEN
        a = derive_key("clave-maestra", salt)
        b = derive_key("clave-maestra", salt)
        self.assertEqual(a.key, b.key)
        self.assertEqual(a.salt, salt)
        self.assertEqual(len(a.key), KEY_LEN)

        other_salt = derive_key("clave-maestra", b"\x02" * SALT_LEN)
        self.assertNotEqual(a.key, other_salt.key)

        other_password = derive_key("otra-clave", salt)
        self.assertNotEqual(a.key, other_password.key)

    def test_derive_key_validation(self) -> None:
        with self.assertRaises(VaultCryptoError):
            derive_key("", b"\x00" * SALT_LEN)
        with self.assertRaises(VaultCryptoError):
            derive_key("clave", b"corto")

    def test_encrypt_decrypt_roundtrip(self) -> None:
        derived = derive_key("clave-segura-123")
        plaintext = b"contenido del vault cifrado " * 80
        blob = encrypt_blob(plaintext, derived.key, derived.salt)

        self.assertTrue(blob.startswith(MAGIC))
        self.assertEqual(len(blob), len(MAGIC) + SALT_LEN + NONCE_LEN + len(plaintext) + 16)

        recovered, derived_again = decrypt_blob(blob, "clave-segura-123")
        self.assertEqual(recovered, plaintext)
        self.assertEqual(derived_again.key, derived.key)
        self.assertEqual(derived_again.salt, derived.salt)

        # El mismo texto cifrado dos veces usa nonces distintos.
        self.assertNotEqual(encrypt_blob(plaintext, derived.key, derived.salt), blob)

    def test_wrong_password_and_tampering(self) -> None:
        derived = derive_key("clave-segura-123")
        blob = encrypt_blob(b"datos privados", derived.key, derived.salt)

        with self.assertRaises(VaultCryptoError):
            decrypt_blob(blob, "otra-clave")

        tampered = bytearray(blob)
        tampered[-1] ^= 0x01
        with self.assertRaises(VaultCryptoError):
            decrypt_blob(bytes(tampered), "clave-segura-123")

        bad_header = bytearray(blob)
        bad_header[0] = ord("X")
        with self.assertRaises(VaultCryptoError):
            decrypt_blob(bytes(bad_header), "clave-segura-123")


if __name__ == "__main__":
    unittest.main()
