"""在 Windows 上本地重新编译 PyInstaller 引导程序（降低杀软启发式误报）。

原理：杀软常把官方预编译的 PyInstaller bootloader 当作已知特征库匹配对象。
使用本机编译器（此处为 PyPI 官方 ziglang 自带的 clang/zig cc，无需安装 Visual Studio）
从当前 PyInstaller 版本的对应源码包重新编译 runw.exe / run.exe 并替换到本地环境。

用法：
    pip install pyinstaller ziglang requests
    python tools/rebuild_bootloader.py

如需恢复官方预编译引导程序：删除替换时生成的 *.official.bak 或将备份改名还原即可（脚本保留 .bak）。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
import requests
import PyInstaller


def download_sdist(version: str) -> Path:
    url = None
    html = requests.get(f"https://pypi.org/simple/pyinstaller/{version}/", timeout=20).text
    # 若 pypi.org simple HTML 不可达则走 json API
    m = re.findall(r'href="([^"]+\.tar\.gz[^"]*)"', html)
    if m:
        from html import unescape
        from urllib.parse import urljoin
        url = urljoin(f"https://pypi.org/simple/pyinstaller/{version}/", unescape(m[0]).split("#")[0])
    if not url:
        meta = requests.get(f"https://pypi.org/pypi/pyinstaller/{version}/json", timeout=20).json()
        for u in meta["urls"]:
            if u["filename"].endswith(".tar.gz"):
                url = u["url"]
                break
    if not url:
        raise RuntimeError(f"找不到 pyinstaller=={version} 的源码包地址")
    tmp = Path(tempfile.mkdtemp(prefix="pyi_boot_src_"))
    tgz = tmp / f"pyinstaller-{version}.tar.gz"
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    tgz.write_bytes(r.content)
    with tarfile.open(tgz) as tf:
        tf.extractall(tmp)
    bdir = tmp / f"pyinstaller-{version}" / "bootloader"
    if not bdir.is_dir():
        raise RuntimeError("解压后未找到 bootloader 目录")
    return bdir


def build_one(bdir: Path, name: str, extra_cflags: list[str], subsystem: str) -> Path:
    src_dir = bdir / "src"
    zlib_dir = bdir / "zlib"
    sources = [str(p) for p in sorted(src_dir.glob("*.c"))] + [str(p) for p in sorted(zlib_dir.glob("*.c"))]
    flags = [
        "-target", "x86_64-windows-gnu", "-O2", "-mms-bitfields", "-municode",
        f"-I{src_dir}", f"-I{zlib_dir}",
        "-DWIN32", "-DHAVE_WCSDUP", "-D_CRT_NONSTDC_NO_WARNINGS", "-D_CRT_SECURE_NO_WARNINGS",
        "-DNDEBUG", "-static",
    ]
    libs = ["-luser32", "-lcomctl32", "-lkernel32", "-ladvapi32", "-lgdi32", "-lole32", "-lshlwapi"]
    out = bdir.parent.parent / f"out_{name}"
    cmd = [
        sys.executable, "-m", "ziglang", "cc", *flags, *extra_cflags, *sources,
        *libs, "-Xlinker", f"/subsystem:{subsystem}", "-s", "-o", str(out),
    ]
    subprocess.run(cmd, cwd=str(bdir), check=True, timeout=300)
    return out


def main() -> None:
    version = PyInstaller.__version__
    print(f"当前 PyInstaller 版本：{version}")
    bdir = download_sdist(version)
    built_w = build_one(bdir, "runw.exe", ["-DWINDOWED"], "windows")
    built_c = build_one(bdir, "run.exe", [], "console")

    pkg_dir = Path(PyInstaller.__file__).resolve().parent / "bootloader" / "Windows-64bit-intel"
    for built, name in ((built_w, "runw.exe"), (built_c, "run.exe")):
        dst = pkg_dir / name
        bak = pkg_dir / (name + ".official.bak")
        if not bak.exists():
            shutil.copy2(dst, bak)
        shutil.copy2(built, dst)
        print(f"已替换 {dst}（原文件备份为 {bak.name}）")


if __name__ == "__main__":
    main()
