"""一键发布便携版到 GitHub Releases（无需本机安装 git）。

用法：
    python tools/release_github.py v1.3.4

说明：
- 从 Windows 凭据管理器读取 `git:https://github.com` 的 Personal Access Token。
- 通过 Git Data API 增量推送源码到 main 分支（自动跳过未变化文件、删除本地已移除的跟踪文件）。
- 创建 Release 并上传 `dist_portable/XiaoHaiRedact_Portable_v{version}_win64.zip`，成功后删除旧 Release 和旧 tag。
"""
from __future__ import annotations

import base64
import hashlib
import sys
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    import win32cred
except ImportError:
    win32cred = None

ROOT = Path(__file__).resolve().parents[1]
OWNER_REPO = "edogawa803/RedactKit"
EXCLUDE_TOP_DIRS = {"build", "dist", "dist_portable", "config", "data", "output", "ui_preview", ".git", ".venv", "venv", ".pytest_cache"}
EXCLUDE_ANY_DIRS = {"__pycache__"}


def read_token() -> str:
    if win32cred is None:
        raise RuntimeError("缺少 pywin32，无法读取 Windows 凭据管理器中的 GitHub Token")
    blob = win32cred.CredRead("git:https://github.com", win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
    return blob.decode("utf-16-le") if isinstance(blob, bytes) else blob


def make_session(token: str) -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    retry = Retry(total=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=frozenset(["GET", "HEAD"]))
    s.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4))
    s.headers.update({"Authorization": f"token {token}", "Accept": "application/vnd.github+json", "User-Agent": "XiaoHai-Release"})
    return s


def collect_local_files() -> dict[str, Path]:
    local_files: dict[str, Path] = {}
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        parts = rel.split("/")
        if parts[0] in EXCLUDE_TOP_DIRS or any(part in EXCLUDE_ANY_DIRS for part in parts[:-1]):
            continue
        if p.suffix in (".pyc", ".log") or p.name == ".DS_Store":
            continue
        local_files[rel] = p
    return local_files


def rel_body_default(asset_name: str, tag: str) -> str:
    return (
        f"## 小海脱敏助手 {tag} 绿色免安装版\n\n"
        f"点击下方 **Assets** 中的 `{asset_name}`（不要点 Source code，源码包不含 exe）。\n"
        "解压后进入「小海脱敏助手」文件夹，双击 `小海脱敏助手.exe` 即可运行。\n\n"
        "代码遵循 MIT 许可并基于 DataInfra-RedactionEverything 二次开发；内置 PP-OCRv4 为 Apache-2.0，YuNet 为 MIT。\n"
    )


def main(tag: str, zip_name: str | None = None, title: str | None = None, body: str | None = None) -> None:
    version = tag.lstrip("v")
    zip_path = ROOT / "dist_portable" / (zip_name or f"XiaoHaiRedact_Portable_v{version}_win64.zip")
    if not zip_path.exists():
        raise SystemExit(f"找不到便携压缩包：{zip_path}，请先运行 python build_windows.py")
    asset_name = zip_path.name

    token = read_token()
    s = make_session(token)
    api = "https://api.github.com"

    def req(method: str, url: str, **kw):
        kw.setdefault("timeout", 60)
        for attempt in range(1, 6):
            try:
                r = s.request(method, url, **kw)
                if r.status_code >= 500 and attempt < 5:
                    time.sleep(2 * attempt)
                    continue
                if r.status_code >= 400:
                    raise RuntimeError(f"{method} {url} -> {r.status_code}: {r.text[:500]}")
                return r.json() if r.content else {}
            except (requests.ConnectionError, requests.Timeout) as e:
                if attempt == 5:
                    raise
                print(f"[retry {attempt}] {method} {url}: {str(e)[:120]}", flush=True)
                time.sleep(3 * attempt)

    ref = req("GET", f"{api}/repos/{OWNER_REPO}/git/ref/heads/main")
    head_sha = ref["object"]["sha"]
    head_commit = req("GET", f"{api}/repos/{OWNER_REPO}/git/commits/{head_sha}")
    base_tree_sha = head_commit["tree"]["sha"]
    remote_tree = req("GET", f"{api}/repos/{OWNER_REPO}/git/trees/{base_tree_sha}?recursive=1")
    remote_map = {t["path"]: t["sha"] for t in remote_tree.get("tree", []) if t.get("type") == "blob"}

    local_files = collect_local_files()
    print(f"local files: {len(local_files)}, remote blobs: {len(remote_map)}", flush=True)

    entries = []
    changed = 0
    for rel, p in sorted(local_files.items()):
        data = p.read_bytes()
        blob_sha = hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()
        if remote_map.get(rel) == blob_sha:
            continue
        b64 = base64.b64encode(data).decode("ascii")
        r = req("POST", f"{api}/repos/{OWNER_REPO}/git/blobs", json={"content": b64, "encoding": "base64"})
        entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": r["sha"]})
        changed += 1
        print(f"  updated blob: {rel} ({len(data)} bytes)", flush=True)

    deleted = [rp for rp in remote_map if rp not in local_files]
    for rp in deleted:
        entries.append({"path": rp, "mode": "100644", "type": "blob", "sha": None})
        print(f"  delete from tree: {rp}", flush=True)

    if entries:
        new_tree = req("POST", f"{api}/repos/{OWNER_REPO}/git/trees", json={"base_tree": base_tree_sha, "tree": entries})
        commit = req("POST", f"{api}/repos/{OWNER_REPO}/git/commits", json={
            "message": f"{tag}: release source update",
            "tree": new_tree["sha"],
            "parents": [head_sha],
        })
        req("PATCH", f"{api}/repos/{OWNER_REPO}/git/refs/heads/main", json={"sha": commit["sha"], "force": False})
        print(f"Pushed main commit: {commit['sha']} (changed={changed}, deleted={len(deleted)})", flush=True)

    rel_resp = s.get(f"{api}/repos/{OWNER_REPO}/releases/tags/{tag}", timeout=30)
    if rel_resp.status_code == 200:
        rel = rel_resp.json()
        for a in rel.get("assets", []):
            req("DELETE", f"{api}/repos/{OWNER_REPO}/releases/assets/{a['id']}")
    else:
        rel = req("POST", f"{api}/repos/{OWNER_REPO}/releases", json={
            "tag_name": tag,
            "target_commitish": "main",
            "name": title or f"小海脱敏助手 {tag}",
            "body": body or rel_body_default(asset_name, tag),
            "draft": False,
            "prerelease": False,
        })
    print("Release id:", rel["id"], flush=True)

    upload_base = rel["upload_url"].split("{")[0]
    for attempt in range(1, 6):
        try:
            assets_now = req("GET", f"{api}/repos/{OWNER_REPO}/releases/{rel['id']}").get("assets", [])
            for a in assets_now:
                if a["name"] == asset_name and a.get("state") != "uploaded":
                    req("DELETE", f"{api}/repos/{OWNER_REPO}/releases/assets/{a['id']}")
                    time.sleep(2)
            up_s = requests.Session()
            up_s.trust_env = False
            t0 = time.time()
            with open(zip_path, "rb") as f:
                r = up_s.post(
                    upload_base,
                    params={"name": asset_name},
                    data=f,
                    headers={
                        "Authorization": f"token {token}",
                        "Accept": "application/vnd.github+json",
                        "Content-Type": "application/zip",
                        "Content-Length": str(zip_path.stat().st_size),
                        "Connection": "close",
                        "User-Agent": "XiaoHai-Release",
                    },
                    timeout=(30, 900),
                )
            print(f"Upload attempt {attempt} status={r.status_code} elapsed={time.time() - t0:.1f}s", flush=True)
            if r.status_code in (200, 201):
                aj = r.json()
                if aj.get("state") == "uploaded" and aj.get("size") == zip_path.stat().st_size:
                    print("ASSET UPLOADED OK:", aj.get("browser_download_url"), flush=True)
                    break
            else:
                print(r.text[:300], flush=True)
        except Exception as e:
            print(f"Upload attempt {attempt} exception: {str(e)[:200]}", flush=True)
        time.sleep(8)
    else:
        raise SystemExit("Asset upload failed after 5 attempts")

    for old in req("GET", f"{api}/repos/{OWNER_REPO}/releases?per_page=100"):
        if old["tag_name"] != tag:
            req("DELETE", f"{api}/repos/{OWNER_REPO}/releases/{old['id']}")
            tr = s.delete(f"{api}/repos/{OWNER_REPO}/git/refs/tags/{old['tag_name']}", timeout=30)
            print(f"Deleted old release/tag: {old['tag_name']} (tag http {tr.status_code})", flush=True)

    final_rels = req("GET", f"{api}/repos/{OWNER_REPO}/releases")
    print("FINAL RELEASES:", [(r["tag_name"], [(a["name"], a["size"], a["state"]) for a in r["assets"]]) for r in final_rels], flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="发布便携版到 GitHub Releases")
    parser.add_argument("tag", help="版本标签，如 v1.3.5")
    parser.add_argument("--name", default=None, help="Release 标题")
    parser.add_argument("--body-file", default=None, help="Release 说明文本文件路径（UTF-8）")
    args = parser.parse_args()
    rel_body = Path(args.body_file).read_text(encoding="utf-8") if args.body_file else None
    main(args.tag, title=args.name, body=rel_body)
