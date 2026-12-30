"""Build a release from an explicit list of files, without reading runtime data."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "astrbot_plugin_minepartner"
VERSION = json.loads((ROOT / "engine/package.json").read_text("utf-8"))["version"]
SPIGOT_HASH = "a6e6a32e882ec3861be5ef307c5289e3926c0a25489d66da880e98a83e139592"
ENGINE = """package.json package-lock.json blueprints.js blueprints.json combat.js controller.js
    delivery.js doors.js equipment.js exploration.js index.js java-only.js navigation.js perception.js products.js provision.js safety.js senses.js skills.js terrain.js workshop.js""".split()
CONNECTOR = "connector.example.json connector.js pair.js start-connector.cmd start-connector.sh".split()
PLUGIN = """__init__.py main.py metadata.yaml requirements.txt _conf_schema.json logo.png
    README.md LICENSE CHANGELOG.md assets/scout-classic.png
    .astrbot-plugin/i18n/zh-CN.json .astrbot-plugin/i18n/en-US.json
    minepartner/__init__.py minepartner/brain.py minepartner/companion.py minepartner/dashboard.py minepartner/engine.py
    minepartner/diagnostics.py minepartner/intent.py minepartner/native.py minepartner/rooms.py minepartner/service.py minepartner/settings.py
    minepartner/goals.py minepartner/history.py minepartner/usage.py minepartner/visitors.py minepartner/worldtree.py
    pages/station/index.html pages/station/style.css pages/station/app.js pages/station/report.js pages/station/goals.js pages/station/history.js pages/station/icon.png
    pages/station/scout.png pages/station/valley.png
    docs/deployment.md docs/commands.md docs/architecture.md docs/connector.md""".split()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entries(files: dict[str, Path]) -> dict[str, bytes]:
    data = {}
    for name, source in files.items():
        if not source.is_file() or source.is_symlink() or not source.resolve().is_relative_to(ROOT):
            raise ValueError(f"unexpected input {source}")
        if name.endswith(".png"):
            data[name] = source.read_bytes()
            continue
        text = source.read_text("utf-8")
        if re.search(
            r"abk_[\w-]{18,}|gh[pousr]_[\w-]{20,}|github_pat_[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY|[A-Z]:[\\/](?:Users|CodexData|repo)[\\/]",
            text,
            re.I,
        ):
            raise ValueError(f"private data detected in {name}")
        if name.endswith(".cmd"):
            text = text.replace("\n", "\r\n")
        data[name] = text.encode()
    return data


def archive(out: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, content in sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            z.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(out) as z:
        if z.testzip() or set(z.namelist()) != set(members):
            raise ValueError(f"archive validation failed: {out}")
    return out


def paper(out: Path, api: Path) -> Path:
    if digest(api) != SPIGOT_HASH:
        raise ValueError("Spigot API hash mismatch. See docs/architecture.md for the pinned build.")
    base = ROOT / "bridge/src/main"
    cls = "org/minepartner/bridge/MinePartnerBridge"
    with tempfile.TemporaryDirectory() as target:
        subprocess.run(
            [
                "javac",
                "--release",
                "17",
                "-proc:none",
                "-encoding",
                "UTF-8",
                "-cp",
                str(api),
                "-d",
                target,
                str(base / f"java/{cls}.java"),
            ],
            check=True,
        )
        bytecode = (Path(target) / (cls + ".class")).read_bytes()
    if int.from_bytes(bytecode[6:8], "big") != 61:
        raise ValueError("expected Java 17 class file")
    return archive(
        out,
        {
            "META-INF/MANIFEST.MF": b"Manifest-Version: 1.0\r\n\r\n",
            "LICENSE": (ROOT / "LICENSE").read_text("utf-8").encode(),
            "plugin.yml": (base / "resources/plugin.yml").read_text("utf-8").encode(),
            "config.yml": (base / "resources/config.yml").read_text("utf-8").encode(),
            cls + ".class": bytecode,
        },
    )


def fabric(out: Path) -> Path:
    jar = ROOT / f"fabric/build/libs/MinePartner-Fabric-{VERSION}.jar"
    with zipfile.ZipFile(jar) as z:
        meta = json.loads(z.read("fabric.mod.json"))
        if z.testzip() or meta["version"] != VERSION or meta["depends"]["minecraft"] != "1.21.1":
            raise ValueError("unexpected Fabric metadata")
        if z.read("LICENSE").decode().splitlines() != (ROOT / "LICENSE").read_text("utf-8").splitlines():
            raise ValueError("Fabric license differs. Rebuild the Fabric target.")
        for name in z.namelist():
            if name.endswith("/") or name in {"META-INF/MANIFEST.MF", "LICENSE", "fabric.mod.json"}:
                continue
            if not re.fullmatch(r"org/minepartner/fabric/MinePartnerFabric[\w$]*\.class", name):
                raise ValueError(f"unexpected Fabric entry {name}")
            if int.from_bytes(z.read(name)[6:8], "big") != 65:
                raise ValueError("expected Java 21 class file")
        if b"net/minecraft/class_" not in z.read("org/minepartner/fabric/MinePartnerFabric.class"):
            raise ValueError("expected production mappings")
    return shutil.copyfile(jar, out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--spigot-api", type=Path, help="include both compiled bridges in this release")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    meta = (ROOT / "metadata.yaml").read_text("utf-8").splitlines()
    if f"version: v{VERSION}" not in meta or f"name: {NAME}" not in meta:
        raise ValueError("metadata version mismatch")
    if json.loads((ROOT / "engine/package-lock.json").read_text("utf-8"))["version"] != VERSION:
        raise ValueError("lock version mismatch")
    if (
        f"version: {VERSION}"
        not in (ROOT / "bridge/src/main/resources/plugin.yml").read_text("utf-8").splitlines()
    ):
        raise ValueError("bridge version mismatch")
    connector = {name: ROOT / "engine" / name for name in ENGINE + CONNECTOR}
    connector.update({"README.md": ROOT / "docs/connector.md", "LICENSE": ROOT / "LICENSE"})
    plugin = {name: ROOT / name for name in PLUGIN}
    plugin.update({"engine/" + name: ROOT / "engine" / name for name in ENGINE})
    prefix = "MinePartner-Connector"
    archives = [
        archive(out / f"{NAME}-v{VERSION}.zip", entries({NAME + "/" + k: v for k, v in plugin.items()})),
        archive(
            out / f"{prefix}-v{VERSION}.zip", entries({prefix + "/" + k: v for k, v in connector.items()})
        ),
        shutil.copyfile(ROOT / "assets/scout-classic.png", out / "MinePartner-Scout-Classic.png"),
    ]
    if args.spigot_api:
        archives += [
            paper(out / f"MinePartner-Paper-v{VERSION}.jar", args.spigot_api.resolve()),
            fabric(out / f"MinePartner-Fabric-1.21.1-v{VERSION}.jar"),
        ]
    lines = [digest(path) + "  " + path.name for path in archives]
    (out / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
