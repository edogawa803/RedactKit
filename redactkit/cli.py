from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.pipeline import collect_files_from_paths, run_batch
from .core.schemas import load_presets
from .core.settings import SettingsStore, default_config


def _safe_print(msg: str) -> None:
    try:
        if sys.stdout is not None:
            print(msg, flush=True)
    except Exception:
        pass


def run_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="RedactKit 无头批处理模式")
    parser.add_argument("inputs", nargs="*", help="输入文件或文件夹")
    parser.add_argument("-o", "--output", help="输出目录")
    parser.add_argument("--preset", default=None, help="预设：general / legal / finance / medical")
    parser.add_argument("--mode", default=None, help="替换方式：smart / mask / structured / custom")
    parser.add_argument("--words", default=None, help="附加敏感词文件（每行一个）")
    parser.add_argument("--seals", action="store_true", help="开启印章检测")
    args = parser.parse_args(argv[2:] if len(argv) >= 2 and argv[1] == "--cli" else argv[1:])

    if not args.inputs:
        _safe_print("请提供输入文件或文件夹")
        return 2

    try:
        cfg = SettingsStore().dict
    except Exception:
        cfg = default_config()
    cfg = dict(cfg)
    cfg["keep_structure"] = False if len(args.inputs) == 1 and Path(args.inputs[0]).is_file() else cfg.get("keep_structure", True)
    if args.preset:
        for p in load_presets():
            if p["id"] == args.preset:
                cfg["preset_id"] = p["id"]
                cfg["entity_types"] = list(p["types"])
                cfg["redact_seals"] = bool(p.get("visual_seal"))
                break
    if args.mode:
        cfg["replacement_mode"] = args.mode
    if args.seals:
        cfg["redact_seals"] = True
    if args.output:
        cfg["output_dir"] = str(Path(args.output).resolve())
    else:
        cfg["output_dir"] = str(Path.cwd() / "redactkit_output")
    if args.words:
        cfg["custom_words"] += Path(args.words).read_text(encoding="utf-8").splitlines()

    tasks = collect_files_from_paths(args.inputs)
    _safe_print(f"[RedactKit CLI] 共发现 {len(tasks)} 个文件，输出到 {cfg['output_dir']}")
    if not tasks:
        return 1

    results = run_batch(
        tasks, cfg,
        log_cb=lambda msg, lvl: _safe_print(f"[{lvl}] {msg}"),
    )
    ok = sum(1 for t in results if t.status == "已完成")
    _safe_print(f"完成：{ok}/{len(results)} 成功，累计脱敏 {sum(t.hits for t in results)} 处")
    return 0 if ok == len(results) else 1
