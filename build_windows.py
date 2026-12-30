"""一键构建 Windows 绿色免安装包（小海脱敏助手）：
    python build_windows.py
输出：
    dist/小海脱敏助手/                  PyInstaller 原始产物
    dist_portable/小海脱敏助手/         绿色免安装目录（含使用说明与全部许可证文件）
    dist_portable/小海脱敏助手_Portable_vX.Y.Z_win64.zip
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

USAGE_TEXT = f"""小海脱敏助手 v{__version__} 绿色免安装版 · 使用说明
==============================================

一、快速开始
1. 将整个「小海脱敏助手」文件夹解压到任意位置（桌面、D 盘、U 盘均可），无需安装、不写注册表。
2. 双击文件夹内的「小海脱敏助手.exe」启动（exe 需与同目录 _internal 放在一起）。
   打开软件后会优先弹出「是否接入 AI API」选择窗：
   - 点「立即接入 AI API」-> 自动进入「接入 AI」页并定位 Key 框，粘贴 Key 后点「一键接入 AI」即可；
   - 点「先使用纯本地离线模式」-> 直接使用内置规则 + OCR + 印章脱敏，不联网。
3. 默认面向法律工作：预设为「法律诉讼」，脱敏方式默认「黑框覆盖」（PDF/图片纯黑框，文本 ███ 黑块）。
   主体名称/姓名保留（自然人和法人均保留）：委托人、受托人、当事人（含原告、被告、申请人、
   被申请人、第三人、甲方/乙方等）与代理律师的姓名（自然人）或机构名称（法人，含银行简称）一律保留
   不脱敏，后文重复提及与落款重复姓名同样保留。
   仍正常脱敏：身份证号、出生日期、电话、住址、银行账号、统一社会信用代码、案号、合同编号、
   标的金额、印章，以及法定代表人、证人、监护人等未列入保留范围的人员姓名。
   默认流程为「一键直接脱敏」（也可下拉切换为「先识别复核再导出」）：
   - 把文件或整个文件夹拖入虚线框（也可点“添加文件 / 添加文件夹”）；
   - 确认底部【输出目录】，点右下角【开始批量脱敏】即可一次性完成识别与黑框覆盖导出；
   - 纯扫描图片型 PDF 会自动强制开启本地 OCR（不受高级设置里 OCR 开关影响），绝不 0 命中原样复制；
   - 默认不生成 CSV 报告（如需可在“文件命名与报告选项”展开勾选），不生成多余水印。
   如需人工复核误伤/漏框，可把右上角“流程”切换为「先识别复核再导出」，识别完成后点【复核与导出】。

二、支持的文件格式
- PDF：文本型 PDF 物理移除原文字（MuPDF redaction）并写标签/黑条；扫描型 PDF 自动 OCR 像素级遮盖。
- Word：.docx（正文、跨格式分段、表格、页眉页脚，保留排版）。
- Excel：.xlsx（单元格文本与批注，公式保持不变）。
- 图片：.png / .jpg / .jpeg / .bmp / .webp / .tif。
- 纯文本：.txt / .md / .csv / .json / .xml / .html 等（UTF-8、GBK 编码自适应）。

三、内置离线识别能力（默认无需联网）
- 本地规则库（证件/电话/银行卡/统一社会信用代码/案号/金额/人名与指代/机构/地址）+ 4 套行业预设。
- PP-OCRv4 离线文字识别（Apache-2.0）。
- 红章/蓝章/骑缝章检测 + 红墨抑制补检（找回被公章压住的印刷体）。
- 可选本地 YuNet 人脸检测（MIT 许可）与二维码定位遮盖（均离线）。
- 自定义规则：敏感词库、固定替换映射（词 A → 指定替换 B）、带超时保护的自定义正则、自定义语义标签、标签模板覆盖。
- 队列与复核草稿自动保存到软件目录 data/tasks.db，重启软件不丢失；支持一键“重跑失败项”。

四、AI 模型 API（支持 Kimi / DeepSeek / GPT / 内网兼容接口）
启动时弹窗点「立即接入 AI API」或随时点左侧「接入 AI」页。为保持简洁，复杂参数默认收纳在「高级设置与本地识别参数」折叠面板中（已配好推荐值，一般不用展开），按三步操作：
第 1 步：选择服务商预设（DeepSeek / Kimi / GPT）。
   点「一键接入 AI」时会自动调用 /models 拉取你的 Key 真实可用模型并挑选最快非推理模型
   （例如部分 Kimi 新账号只有 kimi-k2.6 / kimi-k3 系列而无 moonshot-v1，会自动选 kimi-k2.6 并关闭思考）。
   也可点「拉取模型列表」手动选择；默认只开启 AI 文本识别（视觉识别用本地印章/人脸检测更快更省）。
   速度优化：AI 只集中做人名/机构等语义识别（证件电话由本地正则高速处理），并将全文跨段跨页合并成少数几个批次问 AI，避免逐段逐页网络请求。
第 2 步：填入平台 API Key（自动保存在 Windows 凭据管理器，不写明文配置文件）。可点“测试文本模型”“测试视觉模型”或拉取模型列表。
第 3 步：点「一键接入 AI」大按钮 —— 自动保存 Key、开启 AI 文本识别（保留本地规则兜底）、记住授权并立即测试连接；也可勾选视觉定位开关。横幅变绿表示“已接入并验证连通”，变红会显示具体失败原因。
4. 批量脱敏主页顶部横幅与左下角状态卡也会实时显示当前识别模式（本地 / 本地+AI 及是否已验证）。
5. 若 AI 接口填错或网络不通，软件会自动熔断剩余 AI 请求并改用本地离线引擎把文件正常跑完，日志中记录原因，不会让任务卡死。
6. 云端隐私授权只需首次确认一次（也可在设置页直接勾选同意框），之后点“开始”不再反复弹窗。涉密卷宗请用纯本地离线模式或内网服务。

五、开源协议与模型许可
本软件明确遵从所有第三方开源代码与模型许可证。软件目录 LICENSE、THIRD_PARTY_NOTICES.txt 与 licenses/ 文件夹
内附全部许可证原文；软件内也可点击左侧「开源协议与模型许可」直接查看。内置 PP-OCRv4（Apache-2.0）与 YuNet（MIT）。

完整配置与日志：
- 配置文件：config\\settings.json（不含 API Key）
- 任务库：data\\tasks.db
- 默认输出目录：output\\（可在界面改为任意文件夹）
"""


def build() -> Path:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "redactkit.spec")], cwd=ROOT, check=True)

    dist_src = ROOT / "dist" / "小海脱敏助手"
    portable_root = ROOT / "dist_portable"
    dest_dir = portable_root / "小海脱敏助手"
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    shutil.copytree(dist_src, dest_dir)

    (dest_dir / "使用说明.txt").write_text(USAGE_TEXT, encoding="utf-8-sig")
    for extra in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
        src = ROOT / extra
        if src.exists():
            shutil.copy2(src, dest_dir / extra)
    if (ROOT / "licenses").exists():
        shutil.copytree(ROOT / "licenses", dest_dir / "licenses", dirs_exist_ok=True)
    (dest_dir / "output").mkdir(exist_ok=True)
    (dest_dir / "config").mkdir(exist_ok=True)

    zip_path = portable_root / f"XiaoHaiRedact_Portable_v{__version__}_win64.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(dest_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path("小海脱敏助手") / p.relative_to(dest_dir)))
    print(f"\n绿色免安装目录：{dest_dir}")
    print(f"压缩包：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.1f} MB）")
    return zip_path


if __name__ == "__main__":
    build()
