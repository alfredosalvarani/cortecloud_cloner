"""Armazenamento seguro de credenciais na pasta do usuário atual.

- No Windows: usa criptografia nativa DPAPI (CryptProtectData / CryptUnprotectData),
  vinculada à conta do usuário logado no Windows (zero dependências extras).
- Em Linux/macOS: usa cryptography.fernet (quando instalado) ou chave simétrica
  exclusiva do usuário com permissão 0600 em ~/.cortecloud_cloner/.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import platform
import secrets
from pathlib import Path
from typing import Optional, Tuple

CRED_DIR = Path.home() / ".cortecloud_cloner"
CRED_FILE = CRED_DIR / "credentials.json"
KEY_FILE = CRED_DIR / ".key"


def _proteger_dpapi(dados: bytes) -> bytes:
    """Criptografa bytes usando Windows DPAPI."""
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    blob_in = DATA_BLOB(len(dados), ctypes.create_string_buffer(dados, len(dados)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), "CorteCloudCloner", None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("Falha ao criptografar com Windows DPAPI.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _desproteger_dpapi(dados_enc: bytes) -> bytes:
    """Descriptografa bytes usando Windows DPAPI."""
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    blob_in = DATA_BLOB(len(dados_enc), ctypes.create_string_buffer(dados_enc, len(dados_enc)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("Falha ao descriptografar com Windows DPAPI.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _obter_ou_criar_chave_local(key_path: Path) -> bytes:
    if key_path.exists():
        return key_path.read_bytes()
    chave = secrets.token_bytes(32)
    key_path.write_bytes(chave)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return chave


def _xor_stream(dados: bytes, chave: bytes) -> bytes:
    fluxo = bytearray()
    contador = 0
    while len(fluxo) < len(dados):
        bloco = hashlib.sha256(chave + contador.to_bytes(4, "big")).digest()
        fluxo.extend(bloco)
        contador += 1
    return bytes(a ^ b for a, b in zip(dados, fluxo))


def salvar_credenciais(email: str, senha: str, cred_file: Optional[Path] = None) -> Path:
    """Salva e-mail e senha criptografados na pasta do usuário atual."""
    destino = cred_file or CRED_FILE
    destino.parent.mkdir(parents=True, exist_ok=True)
    key_path = destino.parent / ".key"

    payload_bytes = json.dumps({"email": email, "senha": senha}, ensure_ascii=False).encode("utf-8")

    if platform.system() == "Windows":
        metodo = "dpapi"
        enc = _proteger_dpapi(payload_bytes)
    else:
        try:
            from cryptography.fernet import Fernet  # type: ignore

            if key_path.exists():
                fkey = key_path.read_bytes()
            else:
                fkey = Fernet.generate_key()
                key_path.write_bytes(fkey)
                os.chmod(key_path, 0o600)
            metodo = "fernet"
            enc = Fernet(fkey).encrypt(payload_bytes)
        except ImportError:
            chave = _obter_ou_criar_chave_local(key_path)
            metodo = "sha256_stream"
            enc = _xor_stream(payload_bytes, chave)

    envelope = {
        "metodo": metodo,
        "dados": base64.b64encode(enc).decode("ascii"),
    }
    destino.write_text(json.dumps(envelope, indent=2), encoding="utf-8")
    try:
        os.chmod(destino, 0o600)
    except OSError:
        pass
    return destino


def carregar_credenciais(cred_file: Optional[Path] = None) -> Optional[Tuple[str, str]]:
    """Carrega e descriptografa (email, senha) salvos, ou retorna None."""
    origem = cred_file or CRED_FILE
    if not origem.exists():
        return None
    key_path = origem.parent / ".key"
    try:
        envelope = json.loads(origem.read_text(encoding="utf-8"))
        metodo = envelope.get("metodo", "")
        enc = base64.b64decode(envelope["dados"])

        if metodo == "dpapi":
            raw = _desproteger_dpapi(enc)
        elif metodo == "fernet":
            from cryptography.fernet import Fernet  # type: ignore

            raw = Fernet(key_path.read_bytes()).decrypt(enc)
        elif metodo == "sha256_stream":
            raw = _xor_stream(enc, key_path.read_bytes())
        else:
            return None

        dados = json.loads(raw.decode("utf-8"))
        email = str(dados.get("email", ""))
        senha = str(dados.get("senha", ""))
        if email or senha:
            return email, senha
        return None
    except Exception:
        return None


def remover_credenciais(cred_file: Optional[Path] = None) -> None:
    """Remove o arquivo de credenciais salvo."""
    alvo = cred_file or CRED_FILE
    if alvo.exists():
        alvo.unlink(missing_ok=True)
