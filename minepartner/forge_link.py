"""Mutually authenticated Forge transport for a local AstrBot or a paired PC."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import json
import os
import secrets
import ssl
import tempfile
from pathlib import Path

from .settings import Refused, Settings

PROTOCOL = "minepartner/1"


def issue(cfg: Settings) -> tuple[dict, dict]:
    """Only the one-time server download contains the server's private key."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives import serialization as enc
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import pkcs12
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as exc:
        raise Refused("请为 AstrBot 安装 cryptography 后再配对。") from exc

    sni = secrets.token_hex(16) + ".minepartner.invalid"
    now = dt.datetime.now(dt.UTC)

    def certificate(server: bool):
        key = ec.generate_private_key(ec.SECP256R1())
        role = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, sni if server else "MinePartner")])
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=1095))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, None, None), True)
            .add_extension(x509.ExtendedKeyUsage([role]), False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False)
        )
        if server:
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(sni)]), False)
        return key, builder.sign(key, hashes.SHA256())

    sk, server = certificate(True)
    ck, controller = certificate(False)
    password = secrets.token_urlsafe(32)
    identity = pkcs12.serialize_key_and_certificates(
        b"server", sk, server, None, enc.BestAvailableEncryption(password.encode("ascii"))
    )
    profile = {"host": cfg.host.lower(), "port": cfg.port, "username": cfg.username}
    server_file = {
        **profile,
        "gameLink": {
            "name": sni,
            "password": password,
            "identity": base64.b64encode(identity).decode("ascii"),
            "pc": base64.b64encode(controller.public_bytes(enc.Encoding.DER)).decode("ascii"),
        },
    }
    client_file = {
        **profile,
        "mode": "minepartner-forge-1",
        "name": sni,
        "server": server.public_bytes(enc.Encoding.PEM).decode("ascii"),
        "cert": controller.public_bytes(enc.Encoding.PEM).decode("ascii"),
        "key": ck.private_bytes(enc.Encoding.PEM, enc.PrivateFormat.PKCS8, enc.NoEncryption()).decode(
            "ascii"
        ),
        "token": secrets.token_urlsafe(32),
    }
    return server_file, client_file


def save(file: Path, client: dict) -> None:
    """Replace atomically with an owner-only file. No key in settings, logs or diagnostics."""
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(json.dumps(client), encoding="utf-8")
        os.replace(tmp, file)
    finally:
        tmp.unlink(missing_ok=True)


def load(file: Path, cfg: Settings) -> dict:
    if not file.exists() or file.stat().st_size >= 16384:
        return {}
    try:
        data = json.loads(file.read_text("utf-8"))
        if (
            isinstance(data, dict)
            and data.get("mode") == "minepartner-forge-1"
            and data.get("username") == cfg.username
            and data.get("host") == cfg.host.lower()
            and data.get("port") == cfg.port
            and all(
                isinstance(data.get(k), str) and data[k] for k in ("token", "name", "server", "key", "cert")
            )
        ):
            return data
    except (ValueError, OSError, RecursionError):
        pass
    return {}


def context(home: Path, pair: dict) -> ssl.SSLContext:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.set_alpn_protocols([PROTOCOL])
    # Use only this world's leaf certificate. No public trust store, no unverified fallback.
    tls.load_verify_locations(cadata=pair["server"])
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        pem = Path(tmp) / "identity.pem"
        with pem.open("x", encoding="ascii") as f:
            f.write(pair["cert"] + pair["key"])
        tls.load_cert_chain(pem)
    return tls


class ForgeStream:
    """Newline-framed equivalent of Engine's websocket, with an independent lifetime per connection."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer

    @classmethod
    async def open(cls, home: Path, cfg: Settings, pair: dict) -> ForgeStream:
        if not pair:
            raise Refused("请先在服务器设置生成 Forge 配对文件。")
        try:
            tls = await asyncio.to_thread(context, home, pair)
            async with asyncio.timeout(12):
                reader, writer = await asyncio.open_connection(
                    cfg.host, cfg.port, ssl=tls, server_hostname=pair["name"], limit=65536
                )
            peer = writer.get_extra_info("ssl_object")
            if (
                peer is None
                or peer.selected_alpn_protocol() != PROTOCOL
                or peer.getpeercert(True) != ssl.PEM_cert_to_DER_cert(pair["server"])
            ):
                writer.close()
                raise Refused("游戏服证书不匹配，请核对本服的配对文件。")
            return cls(reader, writer)
        except ssl.SSLCertVerificationError as exc:
            raise Refused("游戏服证书无效、已过期或与配对文件不符。") from exc
        except (OSError, TimeoutError, KeyError) as exc:
            raise Refused("未连通 Forge 伙伴，请核对游戏端口、证书和模组状态。") from exc

    async def send_str(self, data: str) -> None:
        line = data.encode()
        if len(line) >= 65536 or b"\n" in line or self.writer.is_closing():
            raise ConnectionError("invalid or closed stream")
        async with asyncio.timeout(8):
            self.writer.write(line + b"\n")
            await self.writer.drain()

    async def receive_json(self) -> dict:
        async with asyncio.timeout(35):
            data = await self.reader.readline()
        if not data.endswith(b"\n") or len(data) > 65536:
            raise ConnectionError("missing frame")
        msg = json.loads(data.decode("utf-8"))
        if not isinstance(msg, dict):
            raise ValueError("invalid frame")
        return msg

    async def close(self, **_kwargs) -> None:
        self.writer.close()
        with contextlib.suppress(OSError, TimeoutError, RuntimeError):
            async with asyncio.timeout(1):
                await self.writer.wait_closed()
