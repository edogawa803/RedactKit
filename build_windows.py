"""一键构建 Windows 绿色免安装包：
    python build_windows.py
输出：
    dist/RedactKit/                     PyInstaller 原始产物
    dist_portable/RedactKit/            绿色免安装目录（含使用说明、许可证）
    dist_portable/RedactKit_Portable_vX.Y.Z_win64.zip
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from redactkit import __version__  # noqa: E402

USAGE_TEXT = f"""RedactKit v{__version__} 绿色免安装版 · 使用说明
==============================================

一、快速开始
1. 将整个 RedactKit 文件夹解压到任意位置（桌面、D 盘、U 盘均可），无需安装、不写注册表。
2. 双击文件夹内的 RedactKit.exe 启动。
3. 在「批量脱敏」页拖拽文件或整个文件夹到虚线框中（也可点击“添加文件 / 添加文件夹”）。
4. 在底部选择【输出目录】与命名方式，点击【开始批量脱敏】。
5. 完成后自动输出脱敏文件与 CSV 脱敏报告，原始文件不会被修改。

二、支持的文件格式
- PDF：文本型 PDF 物理删除原文（非表面覆盖）并写入替换标签/黑条；扫描型 PDF 自动 OCR 识别后遮盖。
- Word：.docx（正文、跨格式分段文字、表格、页眉页脚；保留排版与公式/样式）。
- Excel：.xlsx（单元格文本与批注，公式保持不变）。
- 图片：.png / .jpg / .jpeg / .bmp / .webp / .tif（OCR 定位敏感文字 + 红色印章检测）。
- 纯文本：.txt / .md / .csv / .json / .xml / .html 等（UTF-8、GBK 编码自适应）。

三、脱敏方式与识别规则
- 智能编号：[姓名一]、[电话一]，同一实体在同一文件内替换一致。
- 部分掩码：如 张*、138****5678。
- 结构化标签：如 <姓名[001]>（对齐上游 RedactionEverything tag_template）。
- 自定义模板：如 【{{label}}】。
- 行业预设：通用 / 法律诉讼 / 金融财务 / 医疗健康，Schema 来自上游 RedactionEverything。
- 可添加「自定义敏感词库」（每行一个词）与「自定义正则」（支持捕获组，只脱敏括号内内容）。
- 红色印章检测：OpenCV 检测公章/骑缝章并遮盖，可在引擎页开关。

四、关于语义 NER（可选增强）
本软件默认使用离线本地规则引擎 + 内置 RapidOCR 模型，不联网也能用。
如需识别“诉讼请求、诊断、主诉”等纯语义标签或追求更高人名/机构召回，可在「引擎与模型」页开启
HaS Text 语义 NER，连接你已部署的 RedactionEverything HaS 服务（默认 http://127.0.0.1:8080/v1）。

五、配置与隐私
- 配置文件保存在本目录 config\\settings.json，随文件夹一起移动。
- 默认输出目录为本目录 output\\，也可在界面中改为任意指定文件夹。
- 全程本地运行（除非你主动开启并配置了内网 HaS 模型服务地址）。

第三方许可说明见同目录 THIRD_PARTY_NOTICES.txt 与 LICENSE。
"""


def build() -> Path:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "redactkit.spec")], cwd=ROOT, check=True)

    dist_src = ROOT / "dist" / "RedactKit"
    portable_root = ROOT / "dist_portable"
    dest_dir = portable_root / "RedactKit"
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    shutil.copytree(dist_src, dest_dir)

    (dest_dir / "使用说明.txt").write_text(USAGE_TEXT, encoding="utf-8-sig")
    for extra in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
        src = ROOT / extra
        if src.exists():
            shutil.copy2(src, dest_dir / extra)
    (dest_dir / "output").mkdir(exist_ok=True)
    (dest_dir / "config").mkdir(exist_ok=True)

    zip_path = portable_root / f"RedactKit_Portable_v{__version__}_win64.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(dest_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path("RedactKit") / p.relative_to(dest_dir)))
    print(f"\n绿色免安装目录：{dest_dir}")
    print(f"压缩包：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.1f} MB）")
    return zip_path


if __name__ == "__main__":
    build()
