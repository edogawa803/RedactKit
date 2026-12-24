# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

block_cipher = None

datas = [
    ('redactkit/data', 'redactkit/data'),
    ('assets', 'assets'),
    ('licenses', 'licenses'),
    ('LICENSE', '.'),
    ('THIRD_PARTY_NOTICES.txt', '.'),
]
binaries = []
hiddenimports = [
    'rapidocr_onnxruntime',
    'onnxruntime',
    'cv2',
    'fitz',
    'docx',
    'openpyxl',
    'PIL',
]

for pkg in ('rapidocr_onnxruntime', 'onnxruntime'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    if pkg == 'onnxruntime':
        h = [m for m in h if not (m.startswith('onnxruntime.tools') or m.startswith('onnxruntime.quantization'))]
        d = [(src, dst) for (src, dst) in d if 'onnxruntime' not in src or ('datasets' not in src and 'tools' not in src)]
    hiddenimports += h

excludes = [
    'torch', 'matplotlib', 'scipy', 'pandas', 'tensorflow', 'paddle', 'paddleocr',
    'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
    'PySide6.QtWebChannel', 'PySide6.QtWebView',
    'PySide6.QtQuick3D', 'PySide6.Qt3DCore', 'PySide6.Qt3DRender',
    'PySide6.Qt3DInput', 'PySide6.Qt3DLogic', 'PySide6.Qt3DAnimation', 'PySide6.Qt3DExtras',
    'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtCharts',
    'PySide6.QtDataVisualization', 'PySide6.QtQml', 'PySide6.QtQuick',
    'PySide6.QtBluetooth', 'PySide6.QtNfc', 'PySide6.QtPositioning',
    'PySide6.QtSensors', 'PySide6.QtSerialPort', 'PySide6.QtTest',
]

a = Analysis(
    ['run_dev.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='小海脱敏助手',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
    version='version_info.txt',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='小海脱敏助手',
)
