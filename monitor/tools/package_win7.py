"""构建独立的 Win7 x86/x64 EXE 安装包并验收安装后的正常入口。"""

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


def prepare_runtime(stage, architecture):
    """准备完整 CPython，保留插件创建 venv 所需的标准库。"""
    python_arch, _ = ARCHITECTURES[architecture]
    runtime = stage / "python"
    python_installer = "python-{}{}.exe".format(PYTHON_VERSION, python_arch)
    url = "https://www.python.org/ftp/python/{}/{}".format(PYTHON_VERSION, python_installer)
    downloaded = stage.parent / python_installer
    with urllib.request.urlopen(url, timeout=60) as response, downloaded.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    subprocess.run([
        str(downloaded), "/quiet", "InstallAllUsers=0", "TargetDir=" + str(runtime),
        "Include_launcher=0", "Include_doc=0", "Include_test=0", "AssociateFiles=0",
        "Shortcuts=0", "PrependPath=0",
    ], check=True)
    python = runtime / "python.exe"
    subprocess.run([
        str(python), "-m", "pip", "install", "--upgrade", "pip==25.0.1", "setuptools==75.3.4", "wheel==0.45.1",
    ], check=True)
    subprocess.run([
        str(python), "-m", "pip", "install", "--no-compile", "--no-build-isolation",
        "--only-binary=psutil,pyyaml,pywin32,pillow,aiohttp,cryptography,cffi,bitarray",
        "-r", str(MONITOR / "requirements-win7.txt"),
    ], check=True)
    subprocess.run([str(python), "-m", "pip", "check"], check=True)
    for module in ("test_windows_power_resume.py", "test_windows_autostart.py", "test_win7_platform.py",
                   "test_windows_update.py", "test_sensor_host.py", "test_rtss.py", "test_windows_fps.py"):
        subprocess.run([str(python), "-B", "-m", "unittest", "discover", "-s", "tests", "-p", module, "-v"],
                       check=True, cwd=MONITOR, timeout=120)


def assemble_files(stage, version):
    """组装代码、Web 静态资源、固件工具及独立验收脚本。"""
    app = stage / "monitor"
    app.mkdir(parents=True, exist_ok=True)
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

    shutil.copy2(MONITOR / "tools" / "smoke_win7.py", stage / "tools")


def compile_installer(stage, architecture, version, output, compiler):
    """生成与架构匹配的 Inno Setup EXE 安装包。"""
    artifact = "OmniWatch-windows-win7-{}-setup-v{}.exe".format(architecture, version)
    output.mkdir(parents=True, exist_ok=True)
    package = output / artifact
    subprocess.run([
        str(compiler), "/DAppVersion=" + version, "/DArchitecture=" + architecture,
        "/DPayload=" + str(stage), "/O" + str(output),
        str(MONITOR / "pico_monitor_win7_setup.iss"),
    ], check=True)
    return package


def accept_installation(package, directory, bits, version):
    """在含空格路径安装、运行桌面入口，最后卸载并检查入口已删除。"""
    installed = directory / "installed smoke test"
    subprocess.run([
        str(package), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
        "/DIR=" + str(installed), "/LOG=" + str(directory / "setup.log"),
    ], check=True, timeout=120)
    smoke_env = dict(os.environ, PICO_MONITOR_DATA_ROOT=str(directory / "first run data"),
                     LOCALAPPDATA=str(directory / "user data"), PYTHONUTF8="1")
    try:
        subprocess.run([
            str(installed / "python" / "python.exe"), "-B", str(installed / "tools" / "smoke_win7.py"),
            "--bits", str(bits), "--version", version,
        ], check=True, cwd=installed, env=smoke_env, timeout=180)
    finally:
        subprocess.run([str(installed / "unins000.exe"), "/VERYSILENT", "/NORESTART"],
                       check=True, timeout=120)
    if (installed / "monitor" / "pico_monitor.py").exists():
        raise RuntimeError("卸载后仍残留应用入口")


def build(architecture, version, output, compiler):
    """编排构建步骤，仅对通过验收的安装包生成校验文件。"""
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        stage = directory / "payload"
        stage.mkdir()
        prepare_runtime(stage, architecture)
        assemble_files(stage, version)
        package = compile_installer(stage, architecture, version, output, compiler)
        accept_installation(package, directory, ARCHITECTURES[architecture][1], version)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        package.with_suffix(".exe.sha256").write_text(
            "{}  {}\n".format(digest, package.name), encoding="ascii"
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
