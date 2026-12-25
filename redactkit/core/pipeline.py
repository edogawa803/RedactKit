from __future__ import annotations

import csv
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .handlers import ALL_SUPPORTED_EXTS, process_file
from .replacer import RedactionContext
from .cancel import RedactCancelled
from .schemas import type_label


@dataclass
class FileTask:
    src: Path
    rel_dir: Path = Path()
    status: str = "待处理"
    hits: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    out_path: Path | None = None
    elapsed: float = 0.0
    error: str = ""
    seals: int = 0
    plan: dict | None = None

    def plan_ref(self):
        return self.plan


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
        "blackbox": "黑框覆盖", "smart": "标签编号", "mask": "部分掩码", "structured": "结构化标签", "custom": "自定义模板",
    }
    with open(report_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["序号", "原文件路径", "输出文件路径", "状态", "敏感命中总数", "印章/视觉遮盖区域数", "命中明细", "脱敏方式", "耗时(秒)", "备注"])
        for i, r in enumerate(results, 1):
            writer.writerow([
                i, str(r.src), str(r.out_path or ""), r.status, r.hits, r.seals,
                format_type_summary(r.by_type), mode_names.get(settings.get("replacement_mode"), settings.get("replacement_mode")),
                f"{r.elapsed:.2f}", r.error,
            ])
    return report_path


def _describe_active_engines(settings: dict) -> str:
    parts = []
    if settings.get("use_rules", True):
        parts.append("本地规则")
    if settings.get("ocr_enabled", True):
        parts.append("OCR v4")
    if settings.get("use_has"):
        parts.append("HaS")
    if settings.get("use_ai_text"):
        parts.append(f"AI文本({settings.get('ai_model')})")
    if settings.get("use_ai_vision"):
        parts.append(f"AI视觉({settings.get('ai_vision_model') or settings.get('ai_model')})")
    return " + ".join(parts) if parts else "自定义规则"


def _sleep_or_stop(seconds: float) -> None:
    time.sleep(seconds)


def scan_tasks(
    tasks: list[FileTask],
    settings: dict,
    progress_cb=None,
    task_updated_cb=None,
    log_cb=None,
    cancel_event=None,
    skip_completed_planned: bool = False,
) -> list[FileTask]:
    """并发识别阶段：支持随时取消且 0.2 秒内退出调度循环，不等待挂起的 HTTP 请求。"""
    import threading as _th
    from concurrent.futures import FIRST_COMPLETED, wait
    from .plan_engine import plan_stats, scan_file

    if cancel_event is None:
        cancel_event = _th.Event()
    total = len(tasks)
    if total == 0:
        return []

    concurrency = max(1, min(4, int(settings.get("scan_concurrency", 2) or 2)))
    settings_run = dict(settings)
    breaker: dict = {}
    settings_run["_ai_breaker_state"] = breaker
    settings_run["_cancel_event"] = cancel_event
    settings_run["_log_cb"] = log_cb

    pending = [
        t for t in tasks
        if not (skip_completed_planned and t.plan is not None and t.status in ("待复核", "已完成"))
    ]
    for t in tasks:
        if t not in pending and t.plan is not None:
            t.status = "待复核"

    if log_cb:
        log_cb(f"开始识别（并发 {concurrency}），引擎：{_describe_active_engines(settings)}", "INFO")

    pool = ThreadPoolExecutor(max_workers=concurrency)
    future_map = {}
    try:
        for t in pending:
            if cancel_event.is_set():
                t.status = "已取消"
                if task_updated_cb:
                    task_updated_cb(t)
                continue
            t.status = "识别中"
            t.error = ""
            t.elapsed = 0.0
            if task_updated_cb:
                task_updated_cb(t)
            fut = pool.submit(scan_file, t.src, dict(settings_run), None, cancel_event)
            future_map[fut] = (t, time.time())

        done_count = 0
        cancelled_notified = False
        remaining = set(future_map.keys())
        while remaining:
            if cancel_event.is_set():
                for f in remaining:
                    f.cancel()
                for f in list(remaining):
                    t, _ = future_map[f]
                    if t.status in ("识别中", "待处理"):
                        t.status = "已取消"
                        if task_updated_cb:
                            task_updated_cb(t)
                if log_cb and not cancelled_notified:
                    cancelled_notified = True
                    log_cb("收到停止请求：已立即取消后续排队识别任务，后台残留请求不再阻塞界面与退出。", "WARN")
                break
            done_futs, remaining = wait(remaining, timeout=0.2, return_when=FIRST_COMPLETED)
            for fut in done_futs:
                t, t0 = future_map[fut]
                try:
                    plan = fut.result()
                    t.plan = plan
                    st = plan_stats(plan, settings)
                    t.hits = st["hits"]
                    t.by_type = st["by_type"]
                    t.seals = st["seals"]
                    t.status = "待复核"
                    for err in plan.get("errors", [])[:4]:
                        if log_cb:
                            log_cb(f"{t.src.name}：{err}", "WARN")
                except RedactCancelled:
                    t.status = "已取消"
                except Exception as exc:
                    t.status = "失败"
                    t.error = str(exc)
                    if log_cb:
                        log_cb(f"识别失败：{t.src.name} -> {exc}", "ERROR")
                t.elapsed = time.time() - t0
                done_count += 1
                if log_cb and t.status == "待复核":
                    log_cb(f"识别完成 | {t.src.name} | 命中 {t.hits} 处 | {t.elapsed:.2f}s", "INFO")
                if log_cb and breaker.get("tripped") and not breaker.get("_notified"):
                    breaker["_notified"] = True
                    log_cb(f"AI 接口异常已自动熔断，后续使用本地离线规则完成（原因：{str(breaker.get('reason'))[:100]}）", "WARN")
                if task_updated_cb:
                    task_updated_cb(t)
                if progress_cb:
                    progress_cb(min(99.5, done_count / max(1, len(pending)) * 100), f"已识别 {done_count}/{len(pending)}")
    finally:
        # 关键：绝不 wait=True，否则取消时会卡在线程池退出上
        pool.shutdown(wait=False, cancel_futures=True)
    return tasks


def apply_tasks(
    tasks: list[FileTask],
    settings: dict,
    progress_cb=None,
    task_updated_cb=None,
    log_cb=None,
    cancel_event=None,
) -> list[FileTask]:
    """导出阶段：按复核确认后的计划写出文件，支持立即中止并清理半成品文件。"""
    from .plan_engine import apply_file_plan

    out_root = Path(settings["output_dir"]).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)

    ready = [t for t in tasks if t.plan is not None]
    skipped = [t for t in tasks if t.plan is None]
    for t in skipped:
        t.status = "失败"
        t.error = "尚无识别计划，请先执行“开始识别复核”"
        if task_updated_cb:
            task_updated_cb(t)

    total = len(ready)
    used_outputs: set[str] = set()
    for idx, t in enumerate(ready):
        if cancel_event is not None and cancel_event.is_set():
            t.status = "已取消"
            if task_updated_cb:
                task_updated_cb(t)
            continue
        t0 = time.time()
        t.status = "导出中"
        if task_updated_cb:
            task_updated_cb(t)
        try:
            cand = compute_output_path(t, settings)
            n = 2
            final_cand = cand
            while str(final_cand.resolve()).lower() in used_outputs:
                final_cand = cand.with_name(f"{cand.stem}_{n}{cand.suffix}")
                n += 1
            t.out_path = final_cand
            used_outputs.add(str(final_cand.resolve()).lower())

            def _page_cb(done, total_pages):
                if progress_cb:
                    overall = (idx + done / max(1, total_pages)) / max(1, total) * 100
                    progress_cb(overall, f"导出 {t.src.name}（{done}/{total_pages}）")

            st = apply_file_plan(t.src, t.out_path, t.plan, settings, cancel_event=cancel_event, page_cb=_page_cb)
            t.hits = st["hits"]
            t.by_type = st["by_type"]
            t.seals = st["seals"]
            t.elapsed = time.time() - t0
            t.status = "已取消" if st.get("cancelled") else "已完成"
        except RedactCancelled:
            t.elapsed = time.time() - t0
            t.status = "已取消"
        except Exception as exc:
            t.elapsed = time.time() - t0
            t.status = "失败"
            t.error = str(exc)
            if log_cb:
                log_cb(f"导出失败：{t.src.name} -> {exc}", "ERROR")

        if log_cb and t.status == "已完成":
            log_cb(f"已完成 | {t.src.name} | 脱敏 {t.hits} 处 | {t.elapsed:.2f}s -> {t.out_path}", "INFO")
        elif log_cb and t.status == "失败":
            log_cb(f"失败 | {t.src.name} | {t.error}", "ERROR")
        if task_updated_cb:
            task_updated_cb(t)
        if progress_cb:
            progress_cb((idx + 1) / max(1, total) * 100, f"已处理 {idx + 1}/{total}")

    if cancel_event is not None and cancel_event.is_set():
        for t in tasks:
            if t.status in ("待复核", "导出中", "待处理"):
                t.status = "已取消"
                if task_updated_cb:
                    task_updated_cb(t)
        if log_cb:
            log_cb("导出已中止（已取消剩余未完成文件，不生成脱敏报告）。", "WARN")
        return tasks

    results = [t for t in tasks if t.status in ("已完成", "失败", "已取消")]
    if settings.get("write_report", False) and any(t.status == "已完成" for t in results):
        try:
            report = write_report(out_root, results, settings)
            if log_cb:
                log_cb(f"脱敏报告已生成：{report}", "INFO")
        except Exception as exc:
            if log_cb:
                log_cb(f"生成报告失败：{exc}", "WARN")
    return tasks


def run_batch(
    tasks: list[FileTask],
    settings: dict,
    progress_cb=None,
    file_done_cb=None,
    log_cb=None,
    cancel_event=None,
) -> list[FileTask]:
    """直接脱敏模式：支持随时取消并在 0.2 秒内返回，绝不被后台慢 HTTP 请求卡住。"""
    import threading as _th
    from concurrent.futures import FIRST_COMPLETED, wait
    from .plan_engine import apply_file_plan, scan_file

    total = len(tasks)
    if total == 0:
        return tasks
    if cancel_event is None:
        cancel_event = _th.Event()
    concurrency = max(1, min(4, int(settings.get("scan_concurrency", 2) or 2)))
    out_root = Path(settings["output_dir"]).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)

    settings_run = dict(settings)
    breaker: dict = {}
    settings_run["_ai_breaker_state"] = breaker
    settings_run["_cancel_event"] = cancel_event
    settings_run["_log_cb"] = log_cb

    lock = _th.Lock()
    prog = [0.0] * total
    used_outputs: set[str] = set()

    def _update_prog_direct(i: int, fval: float, lbl: str):
        with lock:
            prog[i] = max(prog[i], min(1.0, fval))
            pct = (sum(prog) / total) * 100.0
        if progress_cb:
            progress_cb(min(99.0, pct), lbl)

    def work(idx: int, task: FileTask):
        if cancel_event.is_set():
            task.status = "已取消"
            return idx, task
        t0 = time.time()
        task.status = "处理中"
        task.error = ""
        if file_done_cb:
            file_done_cb(idx, task)
        if log_cb:
            log_cb(f"[{idx + 1}/{total}] 开始处理：{task.src.name}（引擎：{_describe_active_engines(settings)}）", "INFO")

        def _scan_pp(done, tot, lbl):
            if cancel_event.is_set():
                raise RedactCancelled("用户取消")
            if progress_cb:
                frac = 0.0
                with lock:
                    # 该文件识别阶段占整体 0~85%，写出阶段占 85~100%
                    ratio = max(0.0, min(1.0, float(done) / max(1e-6, float(tot))))
                    frac = 0.85 * ratio
                    prog[idx] = max(prog[idx], frac)
                    overall_pct = (sum(prog) / total) * 100.0
                progress_cb(min(99.0, overall_pct), lbl)

        try:
            plan = scan_file(task.src, dict(settings_run), page_progress_cb=_scan_pp, cancel_event=cancel_event)
            if cancel_event.is_set():
                raise RedactCancelled("用户取消")
            task.plan = plan
            _update_prog_direct(idx, 0.85, f"{task.src.name} 识别完成，正在写出…")
            with lock:
                cand = compute_output_path(task, settings)
                n = 2
                while str(cand.resolve()).lower() in used_outputs:
                    cand = cand.with_name(f"{cand.stem}_{n}{cand.suffix}")
                    n += 1
                used_outputs.add(str(cand.resolve()).lower())

            def _apply_pp(dn, tot_p):
                _update_prog_direct(idx, 0.85 + 0.15 * (dn / max(1, tot_p)), f"{task.src.name} 写出脱敏文件 {dn}/{tot_p} 页")
            st = apply_file_plan(task.src, cand, plan, settings, cancel_event=cancel_event, page_cb=_apply_pp)
            task.hits = st["hits"]
            task.by_type = st["by_type"]
            task.seals = st["seals"]
            task.out_path = cand
            task.elapsed = time.time() - t0
            task.status = "已取消" if st.get("cancelled") else "已完成"
            for err in plan.get("errors", [])[:3]:
                if log_cb:
                    log_cb(f"{task.src.name} 提示：{err}", "WARN")
        except RedactCancelled:
            task.elapsed = time.time() - t0
            task.status = "已取消"
        except Exception as exc:
            task.elapsed = time.time() - t0
            task.status = "失败"
            task.error = str(exc)
        if task.out_path and task.status == "已取消" and Path(task.out_path).exists():
            try:
                Path(task.out_path).unlink()
            except OSError:
                pass
        return idx, task

    if log_cb:
        log_cb(f"一键脱敏启动：共 {total} 个文件，并发 {concurrency} 线程（默认不生成 CSV 报告，可在高级选项开启）", "INFO")

    pool = ThreadPoolExecutor(max_workers=concurrency)
    future_map = {}
    done_set: set[int] = set()
    cancelled_notified = False
    try:
        for i, t in enumerate(tasks):
            fut = pool.submit(work, i, t)
            future_map[fut] = (i, t)
        remaining = set(future_map.keys())
        while remaining:
            if cancel_event.is_set():
                for f in remaining:
                    f.cancel()
                for f in list(remaining):
                    i, t = future_map[f]
                    if t.status not in ("已完成", "失败", "已取消"):
                        t.status = "已取消"
                        if file_done_cb:
                            file_done_cb(i, t)
                if log_cb and not cancelled_notified:
                    cancelled_notified = True
                    log_cb("已立即停止任务：取消后续排队文件，后台残余连接超时将自动结束，界面与退出不再被阻塞。", "WARN")
                break
            done_futs, remaining = wait(remaining, timeout=0.2, return_when=FIRST_COMPLETED)
            for fut in done_futs:
                idx, t = future_map[fut]
                try:
                    fut.result()
                except RedactCancelled:
                    t.status = "已取消"
                except Exception as exc:
                    t.status = "失败"
                    t.error = str(exc)
                done_set.add(idx)
                if log_cb:
                    lvl = "INFO" if t.status == "已完成" else ("WARN" if t.status == "已取消" else "ERROR")
                    if t.status != "已取消" or not cancelled_notified:
                        log_cb(f"{t.status} | {t.src.name} | 脱敏 {t.hits} 处 | {t.elapsed:.2f}s", lvl)
                if log_cb and breaker.get("tripped") and not breaker.get("_notified"):
                    breaker["_notified"] = True
                    log_cb(f"AI 接口异常已自动熔断，剩余文件使用本地规则继续完成（{str(breaker.get('reason'))[:100]}）", "WARN")
                if file_done_cb:
                    file_done_cb(idx, t)
                if progress_cb:
                    with lock:
                        ov = max((sum(prog) / total) * 100, (len(done_set) / max(1, total)) * 100)
                    progress_cb(min(100.0, ov), f"已完成 {len(done_set)}/{total} 个文件")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if cancel_event.is_set():
        for t in tasks:
            if t.status in ("待处理", "处理中"):
                t.status = "已取消"
        return tasks

    if settings.get("write_report", False) and tasks:
        try:
            report = write_report(out_root, tasks, settings)
            if log_cb:
                log_cb(f"脱敏报告已生成：{report}", "INFO")
        except Exception as exc:
            if log_cb:
                log_cb(f"生成报告失败：{exc}", "WARN")
    return tasks
