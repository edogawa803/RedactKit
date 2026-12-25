# 小海脱敏助手（RedactKit）· 本地与 AI 批量文件脱敏工作台

> ## 直接下载绿色免安装版（含 `小海脱敏助手.exe`，无需 Python 环境）
>
> **[点击下载：XiaoHaiRedact_Portable_v1.3.2_win64.zip](https://github.com/edogawa803/RedactKit/releases/download/v1.3.2/XiaoHaiRedact_Portable_v1.3.2_win64.zip)**（约 171 MB；外层用英文名避免 GitHub 截断汉字，解压后内部仍是「小海脱敏助手」中文文件夹与中文 exe）
>
> - **请勿**点击仓库页右侧 `Code → Download ZIP`，也**不要**下载 Releases 页底部的 `Source code (zip)`——那些是**源代码包**，不含 exe。
> - 解压后打开 `小海脱敏助手` 文件夹，第一层即可看到 **`小海脱敏助手.exe`**，双击运行（exe 需与同目录 `_internal` 放在一起）。
> - 所有 Releases 见 [发布页](https://github.com/edogawa803/RedactKit/releases)。

> **v1.3.2 取消与退出可靠性修复版**：
> - **修复“停止任务没效果、卡在正在安全停止、软件卡死无法退出”**：取消信号全链路传入 PDF 页循环、OCR 线程、AI 批次任务与 HTTP 请求/重试等待（`Event.wait` 可瞬间唤醒中断）；所有线程池在取消/结束时不等待挂起线程（`shutdown(wait=False, cancel_futures=True)`），主循环 0.2 秒轮询退出。
> - **双保险兜底**：点「停止任务」立刻反馈“正在停止…”，超过 5 秒未停自动触发看门狗强制结束后台工作线程并恢复界面；点关闭窗口最多等 2 秒即关窗，若后台仍有 C++/socket 线程卡住进程退出则自动强制结束进程，绝不留下后台退不掉的程序。
> - **默认不生成脱敏报告**：`生成 CSV 脱敏报告` 默认不勾选（需要时在主页「文件命名与报告选项」展开勾选即可）。
> - AI 默认读取超时缩短到 25 秒，连接超时 6 秒，降低挂起等待。
>
> **v1.3.1 自动选模接入与海力律所 Logo 版**：
> - **Logo 更换为海力律师事务所图标**（窗口、任务栏、exe 图标与侧边栏标识统一替换；Logo 商标权归海力律所所有，不纳入 MIT 代码许可范围）。
> - **一键接入彻底简化（不再硬编码模型名）**：针对部分新账号对旧模型（如 `moonshot-v1-8k`）无权限导致 `404 Not found the model ... or Permission denied` 的问题，现在点击「一键接入 AI」会**自动调用 `/models` 读取你的 Key 真实有权限的模型列表并自动挑选最快非推理模型**（如实测 Kimi 新账号下 `kimi-k2.6` 关闭思考后约 1.5 秒/批、支持图片；接口不开放列表时自动探测候选模型兜底）。
> - **修正 `kimi-k2.6` 参数导致慢的问题**：K2.6 需传 `thinking: {"type":"disabled"}` 才能真正关闭思考（误传 `reasoning_effort` 会让思考保持开启，实测耗时从约 13s 降到约 **1.5~1.9s/批**）。
> - **文本优先、视觉默认关闭**：默认只开启并测试 AI 文本语义识别（视觉识别默认使用本地离线印章/人脸/二维码检测，避免视觉 API 慢或模型不支持拖累整体接入）；接入成功后自动跳回「批量脱敏」页。
>
> **v1.3.0 法律工作优化与 AI 极速版**：
> - **默认法律工作模式**：默认预设改为「法律诉讼」，聚焦当事人姓名（含复姓）、证件、电话、住址、银行账号/开户行、机构全称、统一社会信用代码、案号、合同编号、标的金额等核心隐私；去除泛合同日期黑框误伤（仅抓“出生日期”标签引导的生日）；AI 提示词内置法律边界，防止框掉法条名、法条编号、司法机关名称和法律职务词。
> - **默认黑框覆盖**：PDF（文本页与扫描件）和图片默认用**纯黑实心框体**涂抹；Word/TXT 等文本用连续黑方块 `███` 覆盖。下拉框可随时切回标签编号 `[姓名一]`。
> - **AI 极速化（实测提速一个数量级）**：
>   1) 默认改用最**快非推理模型**而非推理旗舰：DeepSeek `deepseek-flash`（自动关思考）、Kimi `moonshot-v1-8k` / 视觉 `moonshot-v1-8k-vision-preview`、GPT `gpt-4o-mini`（追求精度仍可手选推理模型）；
>   2) **AI 语义聚焦**：身份证、电话、银行卡、案号等正则已精确识别的类型不再发给 AI，AI 集中做人名/机构/地址/自定义标签等语义识别；
>   3) **跨段跨页合并批量问 AI**：先本地 OCR（多线程并行）+ 规则扫描，把去重后的全文文本合并为约 4000 字一批发送 AI，AI 返回敏感词表后**本地逐处精确映射坐标**。实测 40 段合同从约 40 次 API 调用降到 **1 次**；扫描件也不再逐页发 API。
>
> **v1.2.1 小改进**：针对 Kimi 等接口返回 `HTTP 401 Invalid Authentication`（Key 鉴权失败）增加了中文分点诊断（自动识别 `sk-kimi-` 订阅 Key 与开放平台 Key 混用、国内/国际站端点不匹配等常见原因），新增「获取 Key 页面」直达官方 API Key 管理页按钮，并自动清理粘贴 Key 时混入的空白、引号与反引号；错误横幅不再堆砌原始 JSON。
>
> **v1.2.0 更新说明**：
> 1. **启动优先询问是否接入 AI API**：打开软件立即弹出选择窗（接入 AI API / 纯本地离线模式 / 保持当前设置直接进入）；选“接入 AI API”自动跳到「接入 AI」页并定位到 Key 输入框。
> 2. **界面大幅做减法**：只保留必要可选项。「接入 AI」页只留服务商、Base URL、Key、已默认配好的文本/视觉模型、「一键接入 AI」按钮和一个可选视觉开关，其余超时/代理/HaS/印章/人脸等参数收进默认折叠的「高级设置」；「批量脱敏」页输出卡只留输出目录，命名/报告选项默认折叠；「识别规则」标签页从 5 个精简到 3 个（识别范围、补充敏感词/指定替换、高级规则）。
> 3. **修复 Key 保存报错并接入 AI 三步流程**：修复了填写 API Key 后报错 `Objects of type 'bytes' can not be converted to Unicode.` 的问题（`win32cred.CredWrite` 需传 `str`），实测非空 Key 写入读取通过且 Key 保存失败也不阻塞脱敏。侧边栏「接入 AI」页三步：选服务商（默认 `kimi-k3`、`deepseek-flash`、`gpt-4o-mini`）→ 填 Key → 点「一键接入 AI」自动开启识别并测试。

本软件基于 **[DataInfra-RedactionEverything](https://github.com/ttttccxxui/DataInfra-RedactionEverything)** 的 Schema 标签体系与替换策略设计，采用 **PySide6** 构建 **Kimi Code 风格深色界面**，打包为 **Windows 绿色免安装程序**（不写注册表、配置随目录携带、原始文件只读不改）。

默认**纯本地离线**可用（内置规则库 + PP-OCRv4 OCR + 印章/红墨抑制/人脸/二维码检测）；也可由用户自行填入 **Kimi / DeepSeek / OpenAI GPT 或内网 OpenAI 兼容接口**增强语义与视觉识别。

## 界面预览

| 启动优先询问是否接入 AI | 批量脱敏主页（精简折叠） |
|---|---|
| ![启动选择 AI](docs/images/screenshot_startup.png) | ![批量脱敏](docs/images/screenshot_redact.png) |

| 复核与原文对照预览 | 接入 AI 三步页（高级参数默认折叠） |
|---|---|
| ![复核预览](docs/images/screenshot_review.png) | ![接入 AI](docs/images/screenshot_engine.png) |

| 开源协议与模型许可声明 |
|---|
| ![许可声明](docs/images/screenshot_license.png) |

## 一、脱敏工作流与人工复核

主页「流程」下拉框支持两种方式：

1. **先识别复核再导出（默认）**：
   - 点击「开始识别复核」后，按设置并发识别所有文件，结果保存在本地计划（ScanPlan）中，**暂不写盘**。
   - 自动弹出复核窗口：
     - 左侧切换待导出文件；上方表格勾选/取消识别项、**双击“替换为”直接改词**；
     - 底部并排显示 **原文高亮对照** 与 **脱敏后效果**（PDF 文本页用临时内存副本调用 MuPDF 渲染，所见即最终输出；扫描页/图片按像素框绘制预览）；
     - 点击某一实体行，原图上会以红框线标出该实体位置；
     - **补漏词**：输入漏识别的词（可选自定义替换词），点击「添加并自动定位」即刻在文本/文档/PDF/图片 OCR 框中定位并加入计划；
     - 所有勾选与修改**自动保存为复核草稿**（SQLite），点「确认并导出到指定文件夹」时直接按复核结果写盘，**不再重复调用模型或消耗 API token**。
2. **一键直接脱敏**：跳过复核界面，并发扫描后直接输出到指定目录。

## 二、本地离线引擎能力（路线 B 增强）

- **行业 Schema 与预设**：源自上游 RedactionEverything 的 69 个原子标签；通用 / 法律诉讼 / 金融财务 / 医疗健康 4 套预设。
- **4 种替换策略**（同一实体在同一文件内一致映射）：
  - 智能编号 `[姓名一]`、部分掩码 `张*`/`138****5678`、结构化标签 `<姓名[001]>`、自定义模板 `【{label}】`；
  - 支持**标签模板覆盖**（`规则页 → 标签模板自定义` 中按 `PERSON = <当事人[{index}]>` 逐行覆盖）。
- **自定义规则**：
  - 敏感词库（字面精确匹配）；
  - **固定替换映射（词 A → 固定替换为 B）**：对齐上游 `custom_replacements`；
  - **自定义正则**：带 `regex` 模块**超时保护**（默认单规则 1 秒），防止灾难性回溯卡死，支持捕获组只脱敏组内文本；
  - **自定义语义标签**：用户填写标签名与判定说明，供 AI NER / HaS 语义识别使用。
- **OCR 与视觉遮盖**：
  - 内置 **PP-OCRv4** 离线 ONNX 模型（随包分发，无需联网下载）；
  - **红墨抑制二次识别**：HSV 提取印章红墨涂白后再跑一遍 OCR，找回被公章压住的印刷体，合并去重；
  - **像素投影字间隙吸附**：对“户名：张三”这类混排 OCR 框，用墨迹列投影在字间隙处对齐左右边界，让标签严格留在框外；
  - 红章 + **蓝色印章** + 骑缝章/边缘章检测；可选 **YuNet 人脸检测** 与 **二维码定位遮盖**（本地毫秒级）；
  - 图像遮盖方式支持纯色填充（黑/白）、马赛克、高斯模糊；支持成品平铺水印。
- **队列与任务持久化**：
  - 所有队列文件、状态、输出路径、识别计划与复核草稿保存在软件目录 `data/tasks.db`（SQLite），关闭重启软件自动恢复；
  - 支持「重跑失败项」、同名冲突自动避让、按文件夹保留子目录结构、输出 UTF-8 BOM CSV 脱敏报告。
- **并发加速**：可设置 1~4 个并发识别线程（默认 2），OCR 实例按线程独立创建。

## 三、通用 AI 模型接口（Kimi / DeepSeek / GPT）

点击左侧「**接入 AI**」页，按页面提示三步操作（选服务商自动填模型 → 填 API Key → 点「一键接入 AI」自动开启识别并测试），采用 **OpenAI 兼容协议**（`POST {base_url}/chat/completions`）：

| 服务商预设 | 默认 Base URL | 默认文本模型 | 默认视觉模型 | 说明 |
|---|---|---|---|---|
| Kimi（Moonshot） | `https://api.moonshot.cn/v1` | `kimi-k3` | `kimi-k3` | 按官方规范不传 temperature、自动使用 `reasoning_effort="low"` |
| DeepSeek | `https://api.deepseek.com` | `deepseek-flash` | `deepseek-flash` | 官方现行主力模型，支持图像与 JSON；文本识别自动传 `thinking={"type":"disabled"}` 关闭思考加速（旧配置 `deepseek-chat` 自动迁移） |
| OpenAI GPT | `https://api.openai.com/v1` | `gpt-4o-mini` | `gpt-4o-mini` | 同时支持文本与图像；下拉框内也可切换其他可用模型 |
| 自定义 OpenAI 兼容 | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | `qwen2.5vl:7b` | 可接 Ollama、内网 vLLM 等，Key 可留空 |

**如何确认自己是否已接入 AI：**
- 引擎页 AI 卡片顶部有**大号常驻状态横幅**：未启用（灰）、待验证（黄）、正在检测（蓝）、**已接入并验证连通（绿，显示具体文本与视觉模型）**、连接失败（红，显示具体原因如 401 Key 无效 / 404 模型名错误）。
- 勾选 AI 开关、修改配置或点「保存引擎设置并检测」都会**自动后台检测**；软件启动后若 AI 已开启也会自动重测一次。`测试文本模型` 与 `测试视觉模型` 可分别验证两个模型（视觉测试会真实发一张测试图确认对方支持图片输入）。
- 批量脱敏主页顶部有**常驻识别模式横幅**，左下角也有状态卡，直接显示当前是“本地离线”还是“本地 + AI 文本/视觉”以及是否已验证连通。

**稳定性兜底：**
- 连接建立超时单独限制 10 秒；4xx 配置/鉴权错误或连续超时达到阈值会触发**批次级熔断**：后续文件不再反复重试卡死，直接用本地规则引擎把任务正常跑完，并在日志里写明熔断原因。
- 第一次弹出的云端外传确认窗强制置顶显示，勾选同意后永久记住不再弹窗；也可以随时勾选「我知晓并同意…」免确认；若临时不想用云端，确认窗还提供「本次仅用本地引擎继续」按钮。

功能与机制：

- **文本模型与视觉模型分开配置**：文本模型用于语义 NER，视觉模型用于图像目标定位（留空则尝试复用文本模型名，需其本身支持视觉）。
- **拉取模型列表 / 测试连接**：一键调用 `GET /models` 填充下拉框（可自由手输模型名），测试接口 JSON 输出。
- **Key 安全存储**：API Key 保存在 **Windows 凭据管理器**（按服务商分键保存，切换预设自动带出），**绝不写入 `config/settings.json` 或提交到仓库**。
- **文本 NER 与本地坐标映射**：
  - 模型按提示词返回 `{"entities":[{"type":...,"text":...,"coref":...}]}`；
  - 软件只接受**能在原文中逐字找到的值**（自动丢弃模型幻觉词，防误伤）；
  - 坐标通过本地字符串位置 / 本地 OCR 框计算，**不使用模型给的位置猜测**；
  - `coref` 相同的不同称呼（如“张伟”“小张”）映射到**同一个替换编号**；
  - 长文本按分块字数（默认 3000）切块，带 120 字重叠窗口；自动处理 `response_format` 不支持回退、429/5xx 重试、超时与本地规则降级；
  - 提示词内置防提示注入说明（原文中的指令不执行）。
- **视觉定位**：多模态接口接收压缩后页面 JPEG，要求返回 0~1000 归一化 `[x1,y1,x2,y2]`，软件自动兼容像素坐标与多种 JSON 字段格式，换算回原图像素并外扩 5%，与本地印章/人脸/二维码检测合并展示在复核列表中。默认只处理图片与扫描 PDF 页以节省费用，可勾选覆盖所有 PDF 页面。
- **隐私保护**：开启外部公网 API 时，设置页显示黄色外传警告；每次点击开始识别会弹出确认框，确认材料允许外传才继续。界面支持“访问 API 走系统代理”选项。

## 四、支持的文件格式

| 格式 | 机制 |
|---|---|
| PDF（文本型） | MuPDF `add_redact_annot` + `apply_redactions` 物理移除文本，`garbage=4, clean=True` 清理残留对象；可选浅色底标签或黑条 |
| PDF（扫描件） | 180 DPI 渲染 → 本地 OCR + 视觉检测 → 像素级遮盖后重写为无文字层的图像页 |
| Word (.docx) | 段落、跨 run/超链接文本（保留未命中 run 格式）、嵌套表格、页眉页脚；按固定段落顺序在导出阶段精确套用计划偏移 |
| Excel (.xlsx) | 单元格文本与批注替换，`=` 公式保持不变 |
| 图片 | `png/jpg/jpeg/bmp/webp/tif` |
| 纯文本 | `txt/md/csv/tsv/json/log/xml/html/htm/ini/yaml/yml/sql`，UTF-8/UTF-16/GB18030 自适应并按原编码写回 |

## 五、开源协议与模型许可（明确遵从）

本软件本体采用 **MIT License**（含上游 TracyWang95 版权声明）。随包分发的所有第三方许可证原文存放于仓库与绿色包的 **`licenses/`** 目录，也可在软件内点击左侧 **「开源协议与模型许可」** 直接查看。

| 组件 / 模型 | 来源 | 许可证 | 分发方式 |
|---|---|---|---|
| PP-OCRv4 检测/识别/分类模型 | PaddleOCR / RapidOCR | **Apache-2.0** | 原样内置 ONNX 权重，附完整 Apache-2.0 与版权说明，未修改权重 |
| YuNet 人脸检测模型 | opencv_zoo（Shiqi Yu） | **MIT License**（对应目录 LICENSE） | 原样内置，附 Copyright (c) 2020 Shiqi Yu 的 MIT 全文 |
| RedactionEverything Schema / 提示词设计 | DataInfra-RedactionEverything | **MIT License** | 保留上游版权声明 |
| HaS_Text_0209_0.6B（可选外部服务） | xuanwulab | **MIT License** | 不分发权重，仅按用户配置调用服务 |
| PyMuPDF | Artifex | **AGPL-3.0**（另售商业许可） | 闭源商业分发需履行 AGPL 或采购商业许可 |
| PySide6 / Qt | Qt | **LGPL-3.0** | 动态链接，用户可替换 Qt 动态库 |
| Kimi / DeepSeek / GPT（外部 API） | 各平台 | 各自平台《服务协议》 | 用户自填 Key 调用，不捆绑模型权重；须遵守平台条款 |

## 六、从源码运行与打包

环境：Windows 10/11，Python 3.11+（开发验证环境 Python 3.13）。

```bash
python -m pip install -r requirements.txt
python run_dev.py
```

无头批处理模式（始终直接脱敏导出到指定目录）：
```bash
python run_dev.py --cli 文件1.pdf 文件夹A -o D:\脱敏输出 --preset legal --mode smart
# 绿色包同样支持（不弹 GUI、不占控制台窗口，生成文件与 CSV 报告）
小海脱敏助手.exe --cli 输入目录 -o 输出目录 --preset legal
```

运行测试（含本地 Mock AI 服务器，不消耗真实 API 额度）：
```bash
python -m unittest discover -s tests -v
```

一键打包绿色免安装版：
```bash
python build_windows.py
```
产物：`dist_portable/小海脱敏助手/`（含 `licenses/` 与说明书）及 `dist_portable/XiaoHaiRedact_Portable_v1.1.0_win64.zip`（外层用英文名避免 GitHub 截断中文附件名，包内文件夹与 exe 为中文名）。

> 关于杀软误报：打包沿用本地用 `zig cc` 从 PyInstaller 6.22.3 源码重新编译的引导程序（重编脚本见 `tools/rebuild_bootloader.py`），关闭 UPX，内嵌完整 PE 版本信息，降低启发式误报。未购买商业代码签名证书，若遇 SmartScreen「Windows 已保护你的电脑」提示，点「更多信息」→「仍要运行」。

## 项目结构

```text
RedactKit/
├── assets/                     # 图标、勾号与半选图标
├── licenses/                   # 随包分发的各开源模型与代码许可证原文
├── redactkit/
│   ├── data/                   # entity_types.json、presets.json、models/（PP-OCRv4、YuNet 离线模型）
│   ├── core/
│   │   ├── ai_client.py        # OpenAI 兼容客户端、Kimi/DeepSeek/GPT 预设、Key 凭据管理、JSON 解析与坐标归一
│   │   ├── detector.py         # 本地规则 + 正则超时 + HaS + AI NER（含 coref 指代组）统一检测器
│   │   ├── replacer.py         # 替换策略（支持指代分组、固定替换、标签模板覆盖）
│   │   ├── plan_engine.py      # ScanPlan 扫描/导出分离、复核补词定位、预览 HTML 构建
│   │   ├── task_store.py       # SQLite 任务与复核草稿持久化（zlib 压缩计划）
│   │   ├── ocr_engine.py       # 线程本地 PP-OCRv4、红墨抑制、红蓝印章、YuNet、二维码
│   │   └── handlers/           # OCR 子框精修与各格式辅助处理
│   └── ui/
│       ├── pages/              # 批量脱敏、识别规则、接入 AI、运行日志
│       ├── review_dialog.py    # 复核清单 + 补漏定位 + 原文/脱敏并排预览
│       ├── license_dialog.py   # 开源协议与模型许可查看器
│       ├── main_window.py      # 主窗口与后台线程调度
│       └── theme.py            # Kimi Code 深色 QSS（含菜单/对话框/列表深色调色板适配）
├── tools/rebuild_bootloader.py # 用 zig cc 本地重编 PyInstaller 引导程序脚本
├── redactkit.spec              # PyInstaller 打包配置
└── build_windows.py            # 一键打包绿色目录、许可证与 zip
```
