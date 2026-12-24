from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .detector import Detector
from .handlers import ALL_SUPPORTED_EXTS, process_file
from .replacer import RedactionContext
from .schemas import type_label


@dataclass
class FileTask:
    src: Path
    rel_dir: Path = Path()  # 相对输出目录的子路径（保留文件夹结构）
    status: str = "待处理"
    hits: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    out_path: Path | None = None
    elapsed: float = 0.0
    error: str = ""
    seals: int = 0


def collect_files_from_paths(paths: list[str], keep_structure: bool = True) -> list[FileTask]:
    tasks: list[FileTask] = []
    seen: set[Path] = set()
    for p_str in paths:
        p = Path(p_str)
        if not p.exists():
            continue
        if p.is_file():
            if p.suffix.lower() in ALL_SUPPORTED_EXTS and p.resolve() not in seen:
                seen.add(p.resolve())
                tasks.append(FileTask(src=p.resolve()))
        elif p.is_dir():
            base = p.resolve()
            for child in sorted(base.rglob("*")):
                if child.is_file() and child.suffix.lower() in ALL_SUPPORTED_EXTS and child.resolve() not in seen:
                    seen.add(child.resolve())
                    rel_dir = Path(base.name) / child.resolve().parent.relative_to(base) if keep_structure else Path()
                    tasks.append(FileTask(src=child.resolve(), rel_dir=rel_dir))
    return tasks


def compute_output_path(task: FileTask, settings: dict) -> Path:
    out_root = Path(settings["output_dir"]).expanduser()
    out_dir = out_root / (task.rel_dir if settings.get("keep_structure", True) else Path())
    suffix = settings.get("suffix_text", "_脱敏") if settings.get("naming_mode", "suffix") == "suffix" else ""
    candidate = out_dir / f"{task.src.stem}{suffix}{task.src.suffix.lower()}"
    # 若未改后缀且输出目录与源目录相同会覆盖原文件，强制加 _脱敏 保护原件
    try:
        if candidate.resolve() == task.src.resolve():
            candidate = out_dir / f"{task.src.stem}_脱敏{task.src.suffix.lower()}"
    except OSError:
        pass
    return candidate


def format_type_summary(by_type: dict[str, int]) -> str:
    parts = []
    for k, v in sorted(by_type.items(), key=lambda kv: -kv[1]):
        parts.append(f"{type_label(k)}×{v}")
    return "、".join(parts)


def write_report(out_dir: Path, results: list[FileTask], settings: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = out_dir / f"脱敏报告_{stamp}.csv"
    mode_names = {
        "smart": "智能编号", "mask": "部分掩码", "structured": "结构化标签", "custom": "自定义模板",
    }
    with open(report_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["序号", "原文件路径", "输出文件路径", "状态", "敏感命中总数", "印章遮盖区域数", "命中明细", "脱敏方式", "耗时(秒)", "备注"])
        for i, r in enumerate(results, 1):
            writer.writerow([
                i, str(r.src), str(r.out_path or ""), r.status, r.hits, r.seals,
                format_type_summary(r.by_type), mode_names.get(settings.get("replacement_mode"), settings.get("replacement_mode")),
                f"{r.elapsed:.2f}", r.error,
            ])
    return report_path


def run_batch(
    tasks: list[FileTask],
    settings: dict,
    progress_cb=None,
    file_done_cb=None,
    log_cb=None,
    cancel_event=None,
) -> list[FileTask]:
    import threading

    detector = Detector(settings)
    if settings.get("use_has"):
        ok, msg = detector.has_client.health()
        if log_cb:
            log_cb(f"HaS NER 服务检测：{msg}", "INFO" if ok else "WARN")

    results: list[FileTask] = []
    total = len(tasks)
    out_root = Path(settings["output_dir"]).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)

    used_outputs: set[str] = set()
    for idx, task in enumerate(tasks):
        if cancel_event is not None and cancel_event.is_set():
            task.status = "已取消"
            results.append(task)
            continue
        task.status = "处理中"
        if file_done_cb:
            file_done_cb(idx, task)
        t0 = time.time()
        try:
            task.out_path = compute_output_path(task, settings)
            cand = task.out_path
            n = 2
            while str(cand.resolve()).lower() in used_outputs:
                cand = task.out_path.with_name(f"{task.out_path.stem}_{n}{task.out_path.suffix}")
                n += 1
            task.out_path = cand
            used_outputs.add(str(cand.resolve()).lower())
            ctx = RedactionContext(mode=settings.get("replacement_mode", "smart"), custom_template=settings.get("custom_template", "【{label}】"))

            def _page_cb(done, total_pages):
                if progress_cb:
                    overall = (idx + done / max(1, total_pages)) / max(1, total) * 100
                    progress_cb(overall, f"{task.src.name}（第 {done}/{total_pages} 页）")

            info = process_file(task.src, task.out_path, detector, settings, ctx, cancel_event, page_cb=_page_cb)
            task.hits = int(info.get("hits", 0))
            task.by_type = info.get("by_type", {})
            task.seals = int(info.get("seals", 0))
            task.elapsed = time.time() - t0
            if info.get("cancelled"):
                task.status = "已取消"
                try:
                    if task.out_path and task.out_path.exists():
                        task.out_path.unlink()
                except OSError:
                    pass
            else:
                task.status = "已完成"
        except Exception as exc:
            task.elapsed = time.time() - t0
            task.status = "失败"
            task.error = str(exc)
            if log_cb:
                log_cb(f"处理失败：{task.src.name} -> {exc}", "ERROR")

        if log_cb:
            log_cb(f"{task.status} | {task.src.name} | 命中 {task.hits} 处{f'，印章 {task.seals} 处' if task.seals else ''} | {task.elapsed:.2f}s -> {task.out_path or task.error}", "INFO" if task.status != "失败" else "ERROR")
        results.append(task)
        if file_done_cb:
            file_done_cb(idx, task)
        if progress_cb:
            progress_cb((idx + 1) / max(1, total) * 100, f"已完成 {idx + 1}/{total}")

    if settings.get("write_report", True) and results:
        try:
            report = write_report(out_root, results, settings)
            if log_cb:
                log_cb(f"脱敏报告已生成：{report}", "INFO")
        except Exception as exc:
            if log_cb:
                log_cb(f"生成报告失败：{exc}", "WARN")
    return results
