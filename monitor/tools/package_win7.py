"""Build and smoke-test an architecture-specific Win7 installer on Windows."""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path


MONITOR = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.8.10"
ARCHITECTURES = {"x86": ("", 32), "x64": ("-amd64", 64)}
SOURCE_DIRECTORIES = ("collectTask", "custom_data", "desktop", "locales", "monitor_core", "net", "win")


def build(architecture, version, output, compiler):
    python_arch, bits = ARCHITECTURES[architecture]
    artifact = "OmniWatch-windows-win7-{}-setup-v{}.exe".format(architecture, version)
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp) / "payload"
        runtime = stage / "python"
        app = stage / "monitor"
        app.mkdir(parents=True)
        python_installer = "python-{}{}.exe".format(PYTHON_VERSION, python_arch)
        url = "https://www.python.org/ftp/python/{}/{}".format(PYTHON_VERSION, python_installer)
        downloaded = Path(temp) / python_installer
        with urllib.request.urlopen(url, timeout=60) as response, downloaded.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        subprocess.run([
            str(downloaded), "/quiet", "InstallAllUsers=0", "TargetDir=" + str(runtime),
            "Include_launcher=0", "Include_doc=0", "Include_test=0", "AssociateFiles=0",
            "Shortcuts=0", "PrependPath=0",
        ], check=True)
        python = runtime / "python.exe"
        subprocess.run([
            str(python), "-m", "pip", "install", "--upgrade", "pip==25.0.1",
        ], check=True)
        subprocess.run([
            str(python), "-m", "pip", "install", "--no-compile",
            "--only-binary=psutil,pyyaml,pywin32,pillow,aiohttp,cryptography,cffi",
            "-r", str(MONITOR / "requirements-win7.txt"),
        ], check=True)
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
        (app / "win7-installation").touch()
        for directory in ("icon", "assert", "win/ui-web/dist"):
            shutil.copytree(MONITOR / directory, app / directory, dirs_exist_ok=True)
        (stage / "tools").mkdir()
        shutil.copy2(MONITOR.parent / "tools" / "mpremote_stream_copy.py", stage / "tools")
        shutil.copy2(MONITOR / "win" / "WIN7.md", stage / "README.md")
        for name in ("LICENSE", "LICENSE_ZH"):
            shutil.copy2(MONITOR.parent / name, stage / name)

        output.mkdir(parents=True, exist_ok=True)
        package = output / artifact
        subprocess.run([
            str(compiler), "/DAppVersion=" + version, "/DArchitecture=" + architecture,
            "/DPayload=" + str(stage), "/O" + str(output),
            str(MONITOR / "pico_monitor_win7_setup.iss"),
        ], check=True)
        extracted = Path(temp) / "installed smoke test"
        subprocess.run([
            str(package), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/DIR=" + str(extracted), "/LOG=" + str(Path(temp) / "setup.log"),
        ], check=True)
        python = extracted / "python" / "python.exe"
        subprocess.run([
            str(python), "-B", "-c",
            "import struct, psutil, serial, websocket, yaml, pythoncom, aiohttp, PIL, tkinter, mpremote, esptool; "
            "from win32com.client import Dispatch; "
            "assert struct.calcsize('P') * 8 == {}; "
            "assert psutil.virtual_memory().total > 0; "
            "service = Dispatch('WbemScripting.SWbemLocator').ConnectServer('.', r'root\\cimv2'); "
            "assert next(iter(service.ExecQuery('SELECT Version FROM Win32_OperatingSystem'))).Version".format(bits),
        ], check=True, cwd=extracted)
        launcher = [str(python), "-B", str(extracted / "monitor" / "pico_monitor.py")]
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
        subprocess.run(launcher + ["--sdk-flasher", "--help"], check=True, cwd=extracted,
                       env=smoke_env, stdout=subprocess.DEVNULL)
        subprocess.run(launcher + ["--mpremote-cli", "--help"], check=True, cwd=extracted,
                       env=smoke_env, stdout=subprocess.DEVNULL)
        subprocess.run([
            str(python), "-B", "-c",
            "import sys, urllib.request; sys.path.insert(0, 'monitor'); "
            "from desktop.win.tray import WindowsTrayApplication; "
            "app = WindowsTrayApplication.__new__(WindowsTrayApplication); "
            "app._prepare_win7_control_center(); server = app._win7_control_center; "
            "assert urllib.request.urlopen('http://127.0.0.1:{}/'.format(server.port), timeout=10).status == 200; "
            "server.stop()",
        ], check=True, cwd=extracted, env=smoke_env)
        subprocess.run([str(extracted / "unins000.exe"), "/VERYSILENT", "/NORESTART"], check=True)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        (output / (artifact + ".sha256")).write_text(
            "{}  {}\n".format(digest, artifact), encoding="ascii"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", required=True, choices=ARCHITECTURES)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--compiler", required=True, type=Path)
    arguments = parser.parse_args()
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._-]*", arguments.version):
        parser.error("invalid artifact version")
    build(arguments.architecture, arguments.version, arguments.output.resolve(), arguments.compiler.resolve())
