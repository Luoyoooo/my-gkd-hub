#!/usr/bin/env python3
"""
Fcitx5-Android Hotword Dictionary Auto-Monitor & Release Mirror
- Checks latest upstream releases of zhwiki, web-slang, and moegirl .dict packs
- Downloads changed .dict files into build_dicts/ for GitHub Release upload
- Updates dist/fcitx5_dicts_status.json (tiny metadata only; zero large binary bloat in git!)
- Sends WeChat ServerChan notification ONLY when upstream dicts update (or test_notify=true)
"""

import datetime
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build_dicts"
STATUS_FILE = DIST_DIR / "fcitx5_dicts_status.json"

REPO_OWNER_NAME = os.getenv("GITHUB_REPOSITORY", "Luoyoooo/my-gkd-hub")
RELEASE_TAG = "fcitx5-dicts-latest"
MIRROR_PREFIX = "https://xget.xi-xu.me/gh"

TARGETS = [
    {
        "id": "zhwiki",
        "label": "维基百科词库 (zhwiki)",
        "repo": "felixonmars/fcitx5-pinyin-zhwiki",
        "pattern": r"^zhwiki-.*\.dict$",
        "filename": "zhwiki.dict",
    },
    {
        "id": "web_slang",
        "label": "网络流行语 (web-slang)",
        "repo": "felixonmars/fcitx5-pinyin-zhwiki",
        "pattern": r"^web-slang-.*\.dict$",
        "filename": "web-slang.dict",
    },
    {
        "id": "moegirl",
        "label": "萌娘百科热梗 (moegirl)",
        "repo": "outloudvi/mw2fcitx",
        "pattern": r"^moegirl\.dict$",
        "filename": "moegirl.dict",
    },
]


def now_bj_str() -> str:
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S CST")


def gh_api_json(path: str) -> dict:
    url = f"https://api.github.com/{path.lstrip('/')}"
    headers = {
        "User-Agent": "S24-Fcitx5-Dict-Hub/1.0",
        "Accept": "application/vnd.github+json",
    }
    tok = os.getenv("GITHUB_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url: str, dst: pathlib.Path, expected_size: int) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "S24-Fcitx5-Dict-Hub/1.0"})
    h = hashlib.sha256()
    got = 0
    with urllib.request.urlopen(req, timeout=120) as resp, dst.open("wb") as f:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
    if expected_size > 0 and got != expected_size:
        raise RuntimeError(f"Size mismatch for {dst.name}: got {got}, expected {expected_size}")
    return h.hexdigest()


def notify_wechat(title: str, content: str) -> None:
    sent = []
    sc_key = os.getenv("SERVERCHAN_SENDKEY", "").strip()
    if sc_key:
        try:
            m3 = re.match(r"^sctp(\d+)t", sc_key)
            if m3:
                url = f"https://{m3.group(1)}.push.ft07.com/send/{sc_key}.send"
                label = "Server酱³"
            else:
                url = f"https://sctapi.ftqq.com/{sc_key}.send"
                label = "Server酱Turbo(微信)"
            data = urllib.parse.urlencode({"title": title, "desp": content}).encode("utf-8")
            req = urllib.request.Request(url, data=data)
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read().decode("utf-8", errors="ignore")[:200]
                print(f"[NOTIFY] {label} HTTP={r.status} resp={body}")
                if r.status == 200:
                    sent.append(label)
        except Exception as e:
            print(f"[WARN] ServerChan notify failed: {e}")

    pp_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    if pp_token:
        try:
            payload = json.dumps(
                {"token": pp_token, "title": title, "content": content.replace("\n", "<br>")}
            ).encode("utf-8")
            req = urllib.request.Request(
                "https://www.pushplus.plus/send",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status == 200:
                    sent.append("PushPlus")
        except Exception as e:
            print(f"[WARN] PushPlus notify failed: {e}")

    if sent:
        print(f"[NOTIFY] Sent via: {', '.join(sent)}")
    else:
        print("[NOTIFY] No notification channel succeeded or configured.")


def set_gh_output(key: str, val: str) -> None:
    out_file = os.getenv("GITHUB_OUTPUT", "").strip()
    if out_file:
        with open(out_file, "a", encoding="utf-8") as f:
            f.write(f"{key}={val}\n")


def load_prev() -> dict:
    if STATUS_FILE.exists():
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def main() -> None:
    prev = load_prev()
    prev_items = prev.get("dicts", {})
    force_upload = os.getenv("FORCE_UPLOAD", "false").lower() == "true"
    test_notify = os.getenv("TEST_NOTIFY", "false").lower() == "true"

    release_cache = {}
    new_items = {}
    updated_ids = []

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    for t in TARGETS:
        repo = t["repo"]
        if repo not in release_cache:
            release_cache[repo] = gh_api_json(f"repos/{repo}/releases/latest")
        rel = release_cache[repo]
        tag = rel.get("tag_name", "")
        asset = None
        for a in rel.get("assets", []):
            if re.match(t["pattern"], a.get("name", "")):
                asset = a
                break
        if not asset:
            raise RuntimeError(f"Asset matching {t['pattern']} not found in {repo} ({tag})")

        size_bytes = int(asset.get("size", 0))
        asset_name = asset["name"]
        dl_url = asset["browser_download_url"]
        old = prev_items.get(t["id"], {})

        is_changed = (
            force_upload
            or old.get("tag") != tag
            or old.get("asset_name") != asset_name
            or int(old.get("size_bytes", -1)) != size_bytes
        )

        mirror_url = f"{MIRROR_PREFIX}/{REPO_OWNER_NAME}/releases/download/{RELEASE_TAG}/{t['filename']}"
        gh_url = f"https://github.com/{REPO_OWNER_NAME}/releases/download/{RELEASE_TAG}/{t['filename']}"

        sha256 = old.get("sha256", "")
        if is_changed:
            dst = BUILD_DIR / t["filename"]
            print(f"[DL] {t['id']} ({tag} / {asset_name}, {round(size_bytes / 1048576, 2)} MB)...")
            sha256 = download_file(dl_url, dst, size_bytes)
            print(f"[OK] {t['filename']} sha256={sha256[:12]}...")
            updated_ids.append(t["id"])
        else:
            print(f"[SKIP] {t['id']} unchanged ({tag} / {asset_name})")

        new_items[t["id"]] = {
            "label": t["label"],
            "repo": repo,
            "tag": tag,
            "asset_name": asset_name,
            "filename": t["filename"],
            "size_bytes": size_bytes,
            "size_mb": round(size_bytes / 1048576, 2),
            "sha256": sha256,
            "mirror_url": mirror_url,
            "github_url": gh_url,
        }

    any_changed = len(updated_ids) > 0
    status_obj = {
        "updated_at": now_bj_str(),
        "release_tag": RELEASE_TAG,
        "dicts": new_items,
    }
    STATUS_FILE.write_text(json.dumps(status_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    set_gh_output("changed", "true" if any_changed else "false")
    set_gh_output("updated_ids", ",".join(updated_ids))

    # Build clean WeChat Markdown message (note: workflow sends notify AFTER release upload!)
    if any_changed or test_notify:
        lines = [
            f"检测时间：{now_bj_str()}",
            f"本次更新：{', '.join(updated_ids) if updated_ids else '无新版本（手动测试推送）'}",
            "",
            "### 📥 手机免梯子直链（点击即下）",
        ]
        for tid, info in new_items.items():
            mark = "🆕 " if tid in updated_ids else "✅ "
            lines.append(
                f"- {mark}**{info['label']}** `{info['tag']}` ({info['size_mb']} MB)\n"
                f"  - 国内直链：{info['mirror_url']}\n"
                f"  - 官方备用：{info['github_url']}"
            )
        lines.extend(
            [
                "",
                "### 📱 手机 10 秒生效步骤",
                "1. 点击上方国内直链下载更新的 `.dict` 文件；",
                "2. 打开 **小企鹅输入法 → 拼音 → 词典 → 点 `+` 导入**（或用 MT 管理器拷入 `Android/data/org.fcitx.fcitx5.android/files/data/pinyin/dictionaries/`）。",
            ]
        )
        msg_path = BUILD_DIR / "notify_payload.json"
        title = (
            f"🐧 小企鹅热词库有更新 ({', '.join(updated_ids)})"
            if any_changed
            else "✅ 小企鹅热词库云端巡检测试成功"
        )
        msg_path.write_text(
            json.dumps({"title": title, "content": "\n".join(lines)}, ensure_ascii=False),
            encoding="utf-8",
        )
        set_gh_output("should_notify", "true")
    else:
        set_gh_output("should_notify", "false")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--send-notify":
        p = BUILD_DIR / "notify_payload.json"
        if p.exists():
            obj = json.loads(p.read_text(encoding="utf-8"))
            notify_wechat(obj["title"], obj["content"])
    else:
        main()
