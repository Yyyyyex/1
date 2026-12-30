# -*- mode: python ; coding: utf-8 -*-
# 打包配置：build.ps1 用 `python -m PyInstaller --noconfirm --clean TransBubble.spec` 调用。
# 图标、datas、hidden-imports、windowed、onefile 都在这里，命令行不再重复写一遍。

a = Analysis(
    ['trans_bubble.py'],
    pathex=[],
    binaries=[],
    # 气泡图标：运行时用 resource_path("bubble.ico") 读取
    datas=[('bubble.ico', '.'), ('assets/dark.ico', 'assets'),
           ('assets/tray/*.ico', 'assets/tray')],
    # winsdk 的 WinRT 子模块是运行时按需 import 的，PyInstaller 静态分析看不到
    hiddenimports=['winsdk.windows.media.ocr', 'winsdk.windows.globalization',
                   'winsdk.windows.graphics.imaging', 'winsdk.windows.security.cryptography'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TransBubble',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # 装了 UPX 才会压缩；本机没有 UPX 时 PyInstaller 忽略这一项（单文件 EXE 约 31 MB）
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # windowed：不弹控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['bubble.ico'],
)
