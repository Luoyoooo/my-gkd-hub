#!/usr/bin/env python3
"""
GKD Subscription Auto-Failover & Mobile Alert Hub (Zero External Dependencies)
- Tries upstream GKD subscriptions strictly in priority order (sources.json).
- Validates HTTP 200, minimum payload size, and valid GKD json5 structure.
- Rewrites ONLY the top-level header (before categories/globalGroups/apps) to:
    * lock `id` to a fixed personal ID (prevents GKD rejecting cross-source failover)
    * keep `version` strictly monotonically increasing (prevents GKD ignoring lower upstream version)
    * update `name` to show which upstream source & version is currently active
    * point `checkUpdateUrl` to `./gkd.version.json5` and generate matching version file
- Sends mobile push notifications (Telegram / WeChat PushPlus / ServerChan / Custom Webhook):
    * On failover (primary failed -> switched to backup)
    * On total failure (ALL sources failed -> exits 1 so GitHub Actions also emails alert)
"""

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "sources.json"
DIST_DIR = ROOT / "dist"
OUT_JSON5 = DIST_DIR / "gkd.json5"
OUT_VERSION = DIST_DIR / "gkd.version.json5"
OUT_STATUS = DIST_DIR / "status.json"

BJ_TZ = timezone(timedelta(hours=8))


def now_bj_str() -> str:
    return datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S CST")


def fetch_url(url: str, timeout: int = 25) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; GKD-Auto-Hub/1.0)",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return resp.read()


def split_header_and_body(text: str):
    """Find the boundary right before the first large array (`categories:`, `globalGroups:`, or `apps:`)."""
    m = re.search(r"(categories|globalGroups|apps)\s*:\s*\[", text[:4096])
    if not m:
        return None, None
    return text[: m.start()], text[m.start() :]


def validate_and_parse(raw_bytes: bytes, min_size: int):
    if len(raw_bytes) < min_size:
        raise ValueError(f"Payload too small ({len(raw_bytes)} bytes < {min_size})")
    text = raw_bytes.decode("utf-8")
    header, body = split_header_and_body(text)
    if header is None:
        raise ValueError("Missing GKD header boundary (categories/globalGroups/apps)")

    id_match = re.search(r"\bid\s*:\s*(-?\d+)", header)
    ver_match = re.search(r"\bversion\s*:\s*(\d+)", header)
    if not id_match or not ver_match:
        raise ValueError("Missing id or version in GKD header")

    return {
        "header": header,
        "body": body,
        "upstream_id": int(id_match.group(1)),
        "upstream_version": int(ver_match.group(1)),
        "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "size_kb": round(len(raw_bytes) / 1024, 1),
    }


def rewrite_header(header: str, fixed_id: int, display_name: str, new_version: int) -> str:
    safe_name = display_name.replace("'", "")
    h = re.sub(r"\bid\s*:\s*-?\d+", f"id:{fixed_id}", header, count=1)
    h = re.sub(r"\bversion\s*:\s*\d+", f"version:{new_version}", h, count=1)

    if re.search(r"\bname\s*:\s*(?:'[^']*'|\"[^\"]*\")", h):
        h = re.sub(
            r"\bname\s*:\s*(?:'[^']*'|\"[^\"]*\")",
            f"name:'{safe_name}'",
            h,
            count=1,
        )
    else:
        h = re.sub(r"(id\s*:\s*-?\d+\s*,)", rf"\1name:'{safe_name}',", h, count=1)

    if re.search(r"\bcheckUpdateUrl\s*:\s*(?:'[^']*'|\"[^\"]*\")", h):
        h = re.sub(
            r"\bcheckUpdateUrl\s*:\s*(?:'[^']*'|\"[^\"]*\")",
            "checkUpdateUrl:'./gkd.version.json5'",
            h,
            count=1,
        )
    else:
        h = re.sub(
            r"(version\s*:\s*\d+\s*,)",
            r"\1checkUpdateUrl:'./gkd.version.json5',",
            h,
            count=1,
        )
    return h


def load_prev_status() -> dict:
    if OUT_STATUS.exists():
        try:
            return json.loads(OUT_STATUS.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def notify_mobile(title: str, content: str):
    """Send push notification to any configured channel via GitHub Secrets."""
    sent = []

    # 1. Telegram Bot
    tg_token = os.getenv("TG_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TG_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            payload = json.dumps({"chat_id": tg_chat, "text": f"{title}\n\n{content}"}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status == 200:
                    sent.append("Telegram")
        except Exception as e:
            print(f"[WARN] Telegram notify failed: {e}")

    # 2. WeChat PushPlus (https://www.pushplus.plus)
    pp_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    if pp_token:
        try:
            url = "https://www.pushplus.plus/send"
            payload = json.dumps({"token": pp_token, "title": title, "content": content.replace("\n", "<br>")}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status == 200:
                    sent.append("PushPlus(微信)")
        except Exception as e:
            print(f"[WARN] PushPlus notify failed: {e}")

    # 3. WeChat ServerChan Turbo (SCT...) & ServerChan 3 (sctp{uid}t...)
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

    # 4. Generic Webhook (e.g. Bark / ntfy / Feishu / DingTalk custom URL)
    webhook = os.getenv("WEBHOOK_URL", "").strip()
    if webhook:
        try:
            payload = json.dumps({"title": title, "content": content, "text": f"{title}\n{content}"}).encode("utf-8")
            req = urllib.request.Request(webhook, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                if 200 <= r.status < 300:
                    sent.append("Webhook")
        except Exception as e:
            print(f"[WARN] Webhook notify failed: {e}")

    if sent:
        print(f"[NOTIFY] Sent alert via: {', '.join(sent)}")
    else:
        print("[NOTIFY] No push secret configured (GitHub Actions email will still alert on failure).")


def main():
    cfg = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    fixed_id = int(cfg.get("fixed_id", 667001))
    name_prefix = cfg.get("name_prefix", "S24自动聚合GKD")
    min_size = int(cfg.get("min_size_bytes", 50000))
    sources = cfg.get("sources", [])

    prev = load_prev_status()
    prev_version = int(prev.get("published_version", 999))
    prev_hash = prev.get("body_sha256", "")
    prev_source_id = prev.get("active_source_id", "")

    winner = None
    failures = []

    for idx, src in enumerate(sources):
        src_id = src["id"]
        label = src["label"]
        for url in src["urls"]:
            try:
                print(f"[TRY] ({idx + 1}/{len(sources)}) {label}: {url}")
                raw = fetch_url(url)
                parsed = validate_and_parse(raw, min_size)
                winner = {
                    "index": idx,
                    "source_id": src_id,
                    "label": label,
                    "url": url,
                    **parsed,
                }
                print(
                    f"[OK]  {label} v{parsed['upstream_version']} ({parsed['size_kb']} KB)"
                )
                break
            except Exception as e:
                err_msg = f"{label} ({url}) -> {e}"
                print(f"[FAIL] {err_msg}")
                failures.append(err_msg)
        if winner:
            break

    if not winner:
        fail_summary = "\n".join(f"- {x}" for x in failures)
        alert_body = (
            f"检测时间：{now_bj_str()}\n"
            f"全部 {len(sources)} 个 GKD 订阅上游均已失效！\n\n"
            f"失败明细：\n{fail_summary}\n\n"
            f"请前往社区收录列表寻找新订阅源并更新 sources.json：\n"
            f"https://github.com/Adpro-Team/GKD_THS_List"
        )
        print("[ERROR] ALL GKD SOURCES FAILED!")
        notify_mobile("⚠️ GKD 全部订阅源已失效，请寻找新源", alert_body)
        sys.exit(1)

    # Determine monotonic version: only increment if rules body or active source actually changed
    changed = (winner["sha256"] != prev_hash) or (winner["source_id"] != prev_source_id) or (not OUT_JSON5.exists())
    new_version = (prev_version + 1) if changed else prev_version

    display_name = f"{name_prefix} [{winner['label']} v{winner['upstream_version']}]"
    new_header = rewrite_header(winner["header"], fixed_id, display_name, new_version)
    final_json5 = new_header + winner["body"]
    version_json5 = f"{{id:{fixed_id},version:{new_version}}}\n"

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON5.write_text(final_json5, encoding="utf-8")
    OUT_VERSION.write_text(version_json5, encoding="utf-8")

    status = {
        "updated_at": now_bj_str(),
        "active_source_id": winner["source_id"],
        "active_source_label": winner["label"],
        "active_url": winner["url"],
        "upstream_version": winner["upstream_version"],
        "published_id": fixed_id,
        "published_version": new_version,
        "size_kb": winner["size_kb"],
        "body_sha256": winner["sha256"],
        "is_failover": winner["index"] > 0,
        "failed_attempts": failures,
    }
    OUT_STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[DONE] Published {display_name} -> id={fixed_id}, version={new_version}, changed={changed}"
    )

    # Optional manual test push notification (only when manually triggered with test_notify=true)
    if os.getenv("TEST_NOTIFY", "").strip().lower() == "true":
        test_msg = (
            f"测试时间：{now_bj_str()}\n"
            f"当前启用源：{winner['label']} (上游 v{winner['upstream_version']} -> 聚合 v{new_version})\n"
            f"规则体积：{winner['size_kb']} KB\n\n"
            f"收到这条消息说明云端告警通道已打通！平时正常更新保持静默，仅在主源自动切换或全部源失效时推送提醒。"
        )
        notify_mobile("✅ GKD 自动聚合中心测试通知", test_msg)
    # Notify mobile ONLY if we had to failover to a backup source (and it's a new switch)
    elif winner["index"] > 0 and prev_source_id != winner["source_id"]:
        msg = (
            f"检测时间：{now_bj_str()}\n"
            f"主订阅源暂时失效，云端已自动无缝切换至备用源：\n"
            f"当前启用：{winner['label']} (上游 v{winner['upstream_version']} -> 聚合 v{new_version})\n\n"
            f"你的手机 GKD 无需手动修改链接，下次自动更新即可无缝同步！"
        )
        notify_mobile("🔄 GKD 主源失效，已自动无缝切至备用源", msg)


if __name__ == "__main__":
    main()
