# Agent Firewall — Cryptography utilities

from __future__ import annotations

import hashlib
import os
import secrets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .config import settings


def generate_sub_key() -> str:
    """Generate a new agent sub-key (what the agent uses to authenticate with us)."""
    return "af_" + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    """Hash an API key for storage and lookup. SHA-256 with salt."""
    salt = settings.master_key.encode()
    return hashlib.sha256(salt + key.encode()).hexdigest()


def encrypt(plaintext: str) -> bytes:
    """Encrypt a string with AES-256-GCM. Returns raw ciphertext bytes."""
    aesgcm = AESGCM(settings.master_key.encode()[:32].ljust(32, b"\x00"))
    nonce = os.urandom(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode(), None)
    return nonce + ciphertext  # nonce prepended to ciphertext


def decrypt(ciphertext: bytes) -> str:
    """Decrypt AES-256-GCM ciphertext. First 12 bytes are the nonce."""
    aesgcm = AESGCM(settings.master_key.encode()[:32].ljust(32, b"\x00"))
    nonce = ciphertext[:12]
    return aesgcm.decrypt(nonce, ciphertext[12:], None).decode()

