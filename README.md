# RedactKit · 本地批量文件脱敏工作台（绿色免安装版）

基于 **[DataInfra-RedactionEverything](https://github.com/ttttccxxui/DataInfra-RedactionEverything)** 的 Schema 标签体系与替换策略设计的 Windows 桌面批量脱敏工具。采用 **PySide6** 构建 **Kimi Code 风格深色 UI**，打包为**免安装绿色软件**：解压即用、不写注册表、配置随文件夹携带、原始文件只读不改。

> ## 直接下载绿色免安装版（含 `RedactKit.exe`，无需编译）
>
> **下载地址：[RedactKit_Portable_v1.0.1_win64.zip（点击直接下载，155 MB）](https://github.com/edogawa803/RedactKit/releases/download/v1.0.1/RedactKit_Portable_v1.0.1_win64.zip)**
>
> - **请勿**点击页面右侧绿色按钮 **`Code → Download ZIP`**，也**请勿**在 Releases 页底部下载 **`Source code (zip)`**——那些是**源代码包**，只有 `.py` 文件、**不含 exe**。
> - 正确文件下载后解压，打开里面的 `RedactKit` 文件夹，第一层就能看到 **`RedactKit.exe`**，双击即可运行。
> - 更多版本见 [Releases 发布页](https://github.com/edogawa803/RedactKit/releases)。

> 上游 RedactionEverything 完整方案需要 WSL + NVIDIA 16GB 显存 + vLLM / PaddleOCR / LocateAnything-3B 多模型栈。
> RedactKit 的目标是让普通 Windows 办公电脑**开箱即用完成批量文件脱敏**：
> - **默认离线开箱即用**：内置高精度中文规则库 + 内置 RapidOCR（ONNX）模型 + OpenCV 红章检测，无 GPU 也能跑。
> - **可选增强语义识别**：支持直接对接 RedactionEverything 已部署的 **HaS Text** vLLM 服务（OpenAI 兼容接口，默认 `http://127.0.0.1:8080/v1`），提示词模板与上游完全一致。

## 界面预览

| 批量脱敏主页 | 识别规则与 Schema |
|---|---|
| ![批量脱敏](docs/images/screenshot_redact.png) | ![识别规则](docs/images/screenshot_rules.png) |

## 核心特性

- **真正的批量与文件夹输入**：支持拖拽文件/文件夹、递归扫描子目录、保留子目录结构输出、批量同名冲突自动避让。
- **指定输出目录**：结果统一输出到用户指定文件夹（默认软件目录下 `output/`），绝不覆盖原始文件；自动生成 UTF-8 BOM 编码的 CSV 脱敏统计报告。
- **与上游对齐的行业预设**：内置 Schema 共 69 个原子化标签，预设含 **通用（默认）/ 法律诉讼 / 金融财务 / 医疗健康**。
- **4 种文本替换策略**（同一实体在同一文件内映射一致，对应上游 `RedactionContext`）：
  - `smart` 智能编号：`[姓名一]`、`[电话二]`（中文序号一~十，之后阿拉伯数字）
  - `mask` 部分掩码：`张*`、`138****5678`、`110101********1234`、银行卡保留后 4 位
  - `structured` 结构化标签：`<姓名[001]>`（读取上游 `tag_template`）
  - `custom` 自定义模板：如 `【{label}】`，支持 `{label}` 与 `{index}` 变量
- **图像级脱敏选项**：纯色填充（黑/白）、马赛克、高斯模糊（对应上游 `image_redaction_method`）；支持成品平铺半透明水印（对应上游 `watermark_text`）。

## 支持的文件格式

| 格式 | 脱敏机制 | 输出与原件保护 |
|---|---|---|
| **PDF**（文本型） | 基于文本行/span 字重宽度映射精确矩形 + 跨行全文 `search_for` 补召回；调用 MuPDF `add_redact_annot` + `apply_redactions` **物理移除原文字符**，最后 `garbage=4, clean=True` 清理残留对象 | 可切换“浅色底+标签文字”或纯黑遮挡条 |
| **PDF**（扫描件） | 文字层极少（<15 字符）自动判定为扫描页，180 DPI 渲染 → RapidOCR 识别 → 加权子框精确定位 → 像素级覆盖后重写为图像页 | 输出 PDF 无原始文字层残留 |
| **DOCX** | 段落、跨 run / 超链接内文本（保留未命中 run 格式）、嵌套表格、页眉页脚（含首页/奇偶页） | 排版与样式保留 |
| **XLSX** | 遍历所有工作表单元格文本与批注替换 | 以 `=` 开头的公式保持不动 |
| **图片** | `png/jpg/jpeg/bmp/webp/tif`：RapidOCR 行内跨框拼接识别 + 红色印章轮廓检测 | 按所选纯色/马赛克/模糊覆盖 |
| **纯文本** | `txt/md/csv/tsv/json/log/xml/html/htm/ini/yaml/yml/sql` | 自动识别 UTF-8（含 BOM）、UTF-16、GB18030 编码并按原编码写回 |

## 识别引擎说明

1. **本地规则引擎（默认开启，零网络依赖）**
   - 高精度正则：身份证（18 位含校验位段）、手机号/座机、邮箱、统一社会信用代码、银行卡（自动排除与身份证重叠区间）、护照、金额、日期时间、IP、URL、车牌、VIN、案号（`（2025）京01民初123号`）。
   - 中文姓名：400+ 姓氏库 + 角色标签上下文（原告/被告/法定代表人/联系人/患者等）+ 称谓后缀（先生/女士）+ 短名单单元格启发 + **人名全文指代传播**（上下文确认的人名在全文其他位置一并脱敏）。
   - 机构与地址：公司/银行网点/法院/律所/医院/学校等机构后缀正则（剥离“原告：”等前缀标签）、省市区街道门牌链正则。
   - 标签外置原则：`密码：xxx`、`银行卡号：xxx`、`病历号：xxx` 等上下文规则**只脱敏值本身**，标签保留在框外。
2. **自定义规则**
   - **自定义敏感词库**：每行一个词，字面精确匹配，最高优先级；支持从 `.txt` 批量导入/导出。
   - **自定义正则**：支持启用开关、自定义标签、捕获组（有第 1 捕获组时仅脱敏组内文本），内置正则测试面板。
3. **HaS Text 语义 NER（可选）**
   - 在「引擎与模型」页开启并填入服务地址（默认 `http://127.0.0.1:8080/v1`）。
   - 提示词模板完全复用上游 `backend/app/services/has_client.py` 的模板：
     ```text
     Recognize the following entity types in the text.
     Specified types:["PERSON","ID_CARD",...]
     Type guidance:[...]
     Return strict JSON only. ...
     <text>待识别文本</text>
     ```
   - 自动分批（每批最多 24 个类型）与长文本切块（默认 2200 字符，优先在换行/句号处切分），对返回结果做严格 JSON 解析与截断修复。
   - 适合开启 Schema 中的软语义标签，如 `诉讼请求`、`诊断`、`主诉`、`健康信息` 等。
4. **红色印章视觉检测**
   - OpenCV HSV 双红色区间掩膜 + 椭圆形态学闭运算连接破碎章环 + 轮廓面积/长宽比/边缘贴合度筛选（覆盖公章、椭圆章、骑缝章与边缘半章），与上游“本地 OpenCV 印章补全”思路一致。

## 绿色版使用方法（普通用户）

1. 前往本仓库 **Releases** 下载最新版 `RedactKit_Portable_vX.Y.Z_win64.zip`。
2. 解压整个 `RedactKit` 文件夹到任意位置（桌面、D 盘或 U 盘均可）。
3. 双击 `RedactKit.exe` 运行（Windows 10 / 11 64 位）。
4. 拖入文件 → 选择输出目录 → 点击「开始批量脱敏」。

### 关于杀毒软件误报 / SmartScreen 提示（v1.0.1 起已专项优化）

PyInstaller 打包的 Windows 程序因共用官方预编译引导程序特征，在部分杀毒软件（尤其是启发式引擎如 360 QVM、部分云查杀）中容易触发误报。`v1.0.1` 做了以下处理：

- **引导程序本地重编**：使用 `zig cc` 从 PyInstaller 6.22.3 源码重新编译 `runw.exe`（重编脚本见 `tools/rebuild_bootloader.py`），消除预编译引导程序的已知文件特征。
- **关闭 UPX、使用 onedir 目录模式**：压缩壳是杀软最常见的启发式触发因素之一，本项目始终关闭 UPX。
- **补齐完整 PE 版本信息**：内嵌 `CompanyName`、`FileDescription`、`FileVersion` 等资源信息。
- **清理启发式敏感代码**：移除窗口程序附加控制台句柄（`AttachConsole`/`CONOUT$`）及命令行拉起 `explorer` 的写法。
- 已在发布前用 Windows Defender 官方扫描器（`MpCmdRun.exe`）对整包进行扫描，结果为 `found no threats`。

若你的电脑弹出 SmartScreen 蓝色提示「Windows 已保护你的电脑」（这是因为未购买商业代码签名证书，属于未知发布者提示而非病毒告警），点击 **「更多信息」→「仍要运行」** 即可。若个别杀软仍误报，可在杀软隔离区恢复并添加信任，或在 GitHub Issues 反馈具体杀软名称与报毒名称以便继续针对性处理。

绿色包目录结构：
```text
RedactKit/
├── RedactKit.exe            # 双击启动（同目录内置全部依赖与 OCR 模型）
├── _internal/               # Python/Qt/ONNX/PyMuPDF 运行时与模型资源
├── config/settings.json     # 运行后自动生成，随文件夹携带
├── output/                  # 默认输出目录（可在界面改任意位置）
├── 使用说明.txt
├── LICENSE
└── THIRD_PARTY_NOTICES.txt
```

## 从源码运行与开发

环境要求：Windows 10/11，Python 3.11+（开发验证环境为 Python 3.13）。

```bash
python -m pip install -r requirements.txt
python run_dev.py
```

命令行无头批处理（可用于脚本集成或自动化验证）：
```bash
# 源码模式
python run_dev.py --cli 文件1.pdf 文件夹A -o D:\脱敏输出 --preset legal --mode smart

# 打包后的绿色 exe 同样支持 --cli（不占用控制台窗口，完成后在输出目录生成 CSV 报告）
RedactKit.exe --cli 输入目录 -o 输出目录 --preset legal
```
可选参数：`--preset {general,legal,finance,medical}`、`--mode {smart,mask,structured,custom}`、`--words 敏感词.txt`、`--seals`。

运行测试：
```bash
python -m unittest discover -s tests -v
```

## 一键打包绿色免安装版

```bash
python build_windows.py
# 或直接双击 build_windows.bat
```
产物位置：
- 绿色目录：`dist_portable/RedactKit/`
- 发布压缩包：`dist_portable/RedactKit_Portable_vX.Y.Z_win64.zip`

## 项目结构

```text
RedactKit/
├── assets/                     # 应用图标、复选框勾号图标
├── redactkit/
│   ├── data/                   # entity_types.json（69 个 Schema）、presets.json（4 套预设）
│   ├── core/
│   │   ├── schemas.py          # Schema / 预设 / 标签模板加载
│   │   ├── patterns.py         # 本地规则库（证件/电话/机构/姓名/地址/上下文取值）
│   │   ├── detector.py         # 统一检测器：敏感词 + 自定义正则 + 规则 + HaS NER + 指代补全 + 去重
│   │   ├── has_client.py       # HaS Text OpenAI 兼容客户端（上游 prompt 模板）
│   │   ├── replacer.py         # RedactionContext（4 种模式，同实体一致映射）
│   │   ├── ocr_engine.py       # RapidOCR 懒加载 + OpenCV 红章检测 + 区域遮盖
│   │   ├── pipeline.py         # 批量执行器、路径规划、CSV 报告
│   │   ├── settings.py         # 绿色便携配置读写
│   │   └── handlers/           # txt / docx / xlsx / pdf / image 各格式处理器
│   ├── ui/
│   │   ├── theme.py            # Kimi Code 风格深色 QSS（#0B0D12 背景 + #4D6BFE 主色）
│   │   ├── widgets.py          # 统计卡片等组件
│   │   ├── main_window.py      # 侧边栏 + 页面栈 + QThread 批处理线程
│   │   └── pages/              # redact / rules / engine / logs 四个页面
│   ├── app.py                  # QApplication 入口与 --cli 分发
│   └── cli.py                  # 无头批处理入口
├── tests/test_core.py          # 规则、替换策略、7 类文件端到端测试
├── redactkit.spec              # PyInstaller 打包配置（裁剪 WebEngine 等无关 Qt 模块）
├── build_windows.py            # 构建绿色目录并压缩 zip
└── requirements.txt
```

## 许可证与授权注意事项

- 本项目代码采用 **MIT License**（保留上游 `Copyright (c) 2026 TracyWang95` 版权声明）。上游 Schema 与提示词自 2026-12-20 起亦为 MIT（详见上游 README 说明）。
- **第三方组件许可**（商业闭源分发前请阅读 `THIRD_PARTY_NOTICES.txt`）：
  - **PyMuPDF 为 AGPL-3.0**（Artifex 另售商业许可）：闭源商业分发需履行 AGPL 或采购商业许可。
  - 上游 GPU 方案中的 **LocateAnything-3B 权重为 NVIDIA 非商用许可**，本软件默认离线模式不包含、不调用该权重；若自行扩展视觉定位模型请自行核对其许可。
  - RapidOCR / PaddleOCR / OpenCV / ONNX Runtime / python-docx / openpyxl 均为宽松开源许可（Apache-2.0 或 MIT）。
