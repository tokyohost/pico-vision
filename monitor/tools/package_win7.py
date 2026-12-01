"""Build an architecture-specific Win7 portable ZIP on a Windows build host."""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path


MONITOR = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.8.10"
ARCHITECTURES = {"x86": ("win32", 32), "x64": ("amd64", 64)}
SOURCE_DIRECTORIES = ("collectTask", "custom_data", "desktop", "locales", "monitor_core", "net", "win")


def build(architecture, version, output):
    python_arch, bits = ARCHITECTURES[architecture]
    artifact = "pico-monitor-win7-{}-{}.zip".format(architecture, version)
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp) / "portable"
        runtime = stage / "python"
        app = stage / "monitor"
        runtime.mkdir(parents=True)
        app.mkdir()
        python_zip = "python-{}-embed-{}.zip".format(PYTHON_VERSION, python_arch)
        url = "https://www.python.org/ftp/python/{}/{}".format(PYTHON_VERSION, python_zip)
        downloaded = Path(temp) / python_zip
        with urllib.request.urlopen(url, timeout=60) as response, downloaded.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        with zipfile.ZipFile(downloaded) as archive:
            archive.extractall(runtime)

        site_packages = runtime / "Lib" / "site-packages"
        wheel_platform = "win32" if architecture == "x86" else "win_amd64"
        subprocess.run([
            sys.executable, "-m", "pip", "install", "--only-binary=:all:",
            "--platform", wheel_platform, "--python-version", "3.8",
            "--implementation", "cp", "--abi", "cp38", "--no-compile",
            "--target", str(site_packages), "-r", str(MONITOR / "requirements-win7.txt"),
        ], check=True)
        (runtime / "python38._pth").write_text(
            "python38.zip\n.\n..\\monitor\nLib\\site-packages\nimport site\n",
            encoding="ascii",
        )
        for source in MONITOR.glob("*.py"):
            shutil.copy2(source, app / source.name)
        for name in SOURCE_DIRECTORIES:
            for source in (MONITOR / name).rglob("*.py"):
                if "__pycache__" in source.parts:
                    continue
                target = app / source.relative_to(MONITOR)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        build_info = app / "build_info.py"
        build_info.write_text(
            re.sub(r"^MONITOR_VERSION\s*=.*$", "MONITOR_VERSION = {!r}".format(version),
                   build_info.read_text(encoding="utf-8"), flags=re.MULTILINE),
            encoding="utf-8",
        )
        (stage / "monitor.cmd").write_text(
            '@echo off\n"%~dp0python\\python.exe" -B "%~dp0monitor\\pico_monitor.py" --no-http %*\n',
            encoding="ascii",
        )
        shutil.copy2(MONITOR / "win" / "WIN7.md", stage / "README.md")
        for name in ("LICENSE", "LICENSE_ZH"):
            shutil.copy2(MONITOR.parent / name, stage / name)

        output.mkdir(parents=True, exist_ok=True)
        package = output / artifact
        with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(stage))

        extracted = Path(temp) / "smoke test"
        with zipfile.ZipFile(package) as archive:
            archive.extractall(extracted)
        python = extracted / "python" / "python.exe"
        subprocess.run([
            str(python), "-B", "-c",
            "import struct, psutil, serial, websocket, yaml, pythoncom; "
            "from win32com.client import Dispatch; "
            "assert struct.calcsize('P') * 8 == {}; "
            "assert psutil.virtual_memory().total > 0; "
            "service = Dispatch('WbemScripting.SWbemLocator').ConnectServer('.', r'root\\cimv2'); "
            "assert next(iter(service.ExecQuery('SELECT Version FROM Win32_OperatingSystem'))).Version".format(bits),
        ], check=True, cwd=extracted)
        launcher = ["cmd.exe", "/d", "/c", r".\monitor.cmd"]
        smoke_env = dict(os.environ, PICO_MONITOR_DATA_ROOT=str(Path(temp) / "first run data"))
        result = subprocess.run(launcher + ["--version"], cwd=extracted,
                                env=smoke_env, capture_output=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError("Portable launcher exited with {}:\n{}{}".format(
                result.returncode, result.stdout, result.stderr
            ))
        if result.stdout.strip() != "pico-monitor " + version:
            raise RuntimeError("Unexpected bundle version: " + result.stdout.strip())
        subprocess.run(launcher + ["--help"], check=True, cwd=extracted,
                       env=smoke_env, stdout=subprocess.DEVNULL)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        (output / (artifact + ".sha256")).write_text(
            "{}  {}\n".format(digest, artifact), encoding="ascii"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", required=True, choices=ARCHITECTURES)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]*", arguments.version):
        parser.error("invalid artifact version")
    build(arguments.architecture, arguments.version, arguments.output.resolve())
