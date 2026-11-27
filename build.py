# -*- coding: utf-8 -*-
"""打包脚本：Python build.py"""
import os
import shutil
import sys

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from version_info import write_version_file  # noqa: E402

APP_NAME = "图片转文字"
ICON = os.path.join(HERE, "app", "assets", "app.ico")
ENTRY = os.path.join(HERE, "app", "main.py")
VERSION_FILE = os.path.join(HERE, "build", "version_info.txt")

os.makedirs(os.path.join(HERE, "build"), exist_ok=True)
write_version_file(VERSION_FILE)

opts = [
    ENTRY,
    f"--name={APP_NAME}",
    f"--icon={ICON}",
    "--windowed",
    "--noconfirm",
    "--clean",
    "--noupx",
    f"--version-file={VERSION_FILE}",
    "--add-data=app/assets;assets",
    "--collect-data=rapidocr_onnxruntime",
    "--collect-submodules=rapidocr_onnxruntime",
    "--collect-binaries=onnxruntime",
    "--collect-all=tkinterdnd2",
    "--hidden-import=PIL._tkinter_finder",
    "--hidden-import=onnxruntime.capi._pybind_state",
    # 精简体积
    "--exclude-module=matplotlib",
    "--exclude-module=scipy",
    "--exclude-module=pandas",
    "--exclude-module=IPython",
    "--exclude-module=pytest",
    "--exclude-module=setuptools",
    "--exclude-module=lib2to3",
    "--exclude-module=test",
    "--log-level=WARN",
]

if __name__ == "__main__":
    # 随包携带 VC++ 运行库，避免目标机未装 VC redist 时 onnxruntime 加载失败
    sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    for dll in ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        src = os.path.join(sysdir, dll)
        if os.path.exists(src):
            opts.append(f"--add-binary={src}{os.pathsep}.")
        else:
            print("skip missing dll:", dll)

    PyInstaller.__main__.run(opts)

    dist = os.path.join(HERE, "dist", APP_NAME)
    readme_src = os.path.join(HERE, "使用说明.txt")
    if os.path.exists(readme_src):
        shutil.copy2(readme_src, os.path.join(dist, "使用说明.txt"))

    # 打包便携 zip
    archive = os.path.join(HERE, "dist", f"{APP_NAME}_离线版_Win10")
    if os.path.exists(archive + ".zip"):
        os.remove(archive + ".zip")
    shutil.make_archive(archive, "zip", os.path.join(HERE, "dist"), APP_NAME)
    size = os.path.getsize(archive + ".zip") / 1024 / 1024
    print(f"\n完成：dist/{APP_NAME}/{APP_NAME}.exe")
    print(f"便携包：dist/{APP_NAME}_离线版_Win10.zip  ({size:.1f} MB)")
