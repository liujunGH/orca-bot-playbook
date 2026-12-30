#!/usr/bin/env python3
"""Usage- and age-aware chat rotation for 消息分诊官.

Each active track spec in <bot_home>/specs/<track>.md starts with a
```json ... ``` metadata block:
  {
    "track": "order-v1-uat",
    "status": "active",
    "targetBot": "order交付",
    "targetChat": "<chat-id>",
    "currentTriageChat": "<chat-id>",
    "dingtalkRules": ["order_uat_group"],
    "wosRules": [],
    "createdAt": "2026-12-28T10:55:00+08:00",
    "lastRotatedAt": "2026-12-28T10:55:00+08:00"
  }

Rotation triggers for an active track (with at least one enabled rule) when ANY holds:
- Usage threshold: completed turns in `currentTriageChat` >= --max-turns (default 200,
  read-only O(1) query from Orca `journal_ended_turn_counts`, fallback to `orca agent read`).
- Age cap: elapsed days since `lastRotatedAt` (fallback `createdAt` / file mtime) >= --max-days (default 7).
- Manual override: `--force`.

With `--check-only` (used by Orca Automation `--precheck`):
- Exits 0 if at least one active track needs rotation.
- Exits 1 if no track needs rotation (Orca records `skipped_precheck` with 0 tokens).
"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BOT_NAME = os.environ.get("TRIAGE_BOT_NAME", "消息分诊官")


def find_bot_home() -> Path:
    override = os.environ.get("TRIAGE_BOT_HOME")
    if override:
        return Path(override)
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "bot.json").exists():
        return candidate
    bots_root = Path(os.environ.get("ORCA_BOTS_DIR", str(Path.home() / ".orca" / "bots")))
    for bj in sorted(bots_root.glob("*/bot.json")):
        try:
            if json.loads(bj.read_text(encoding="utf-8")).get("name") == BOT_NAME:
                return bj.parent
        except Exception:
            continue
    return candidate


BOT_HOME = find_bot_home()
SPECS_DIR = Path(os.environ["TRIAGE_SPECS_DIR"]) if os.environ.get("TRIAGE_SPECS_DIR") else BOT_HOME / "specs"
CACHE = {}


def is_batch_path(value: str) -> bool:
    lower = value.lower()
    return lower.endswith(".cmd") or lower.endswith(".bat")


def build_subprocess_invocation(cmd, windows: bool = None, comspec: str = None):
    if windows is None:
        windows = (os.name == "nt")
    if windows and cmd and is_batch_path(str(cmd[0])):
        comspec = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/d", "/s", "/c", subprocess.list2cmdline([str(c) for c in cmd])], False
    return list(cmd), False


def subprocess_hidden_kwargs():
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": startupinfo,
    }


def orca_bin() -> str:
    raw = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    return shutil.which(raw) or (raw if os.path.isfile(raw) else raw)


def orca_session_db() -> Path:
    if os.environ.get("ORCA_SESSION_DB"):
        return Path(os.environ["ORCA_SESSION_DB"])
    home = Path.home()
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
        candidates = [appdata / "orca" / "agent-session-domain.db", home / "AppData" / "Local" / "orca" / "agent-session-domain.db"]
    elif sys.platform == "darwin":
        candidates = [
            home / "Library" / "Application Support" / "orca" / "agent-session-domain.db",
            home / "Library" / "Application Support" / "Orca" / "agent-session-domain.db",
        ]
    else:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config")))
        candidates = [cfg / "orca" / "agent-session-domain.db", cfg / "Orca" / "agent-session-domain.db"]
    return next((p for p in candidates if p.exists()), candidates[0])


ORCA_SESSION_DB = orca_session_db()


def resolve_plugin_key(cache_key: str, env_name: str, suffixes: tuple, required: bool = True):
    if cache_key in CACHE:
        return CACHE[cache_key]
    explicit = os.environ.get(env_name)
    if explicit:
        CACHE[cache_key] = explicit
        return explicit
    try:
        res = run_json([orca_bin(), "plugin", "list", "--json"])
        plugins = (res.get("result") or {}).get("plugins") or []
    except Exception:
        plugins = []
    matches = [p for p in plugins if isinstance(p, dict) and p.get("pluginKey", "").split(".", 1)[-1] in suffixes]
    chosen = None
    if matches:
        dev = [p for p in matches if p.get("isDev")]
        chosen = (dev or matches)[0]["pluginKey"]
    CACHE[cache_key] = chosen
    return chosen

DEFAULT_MAX_TURNS = 200
DEFAULT_MAX_DAYS = 7.0

JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


def run_json(cmd, timeout=60):
    full_cmd, use_shell = build_subprocess_invocation(cmd)
    p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout, shell=use_shell, **subprocess_hidden_kwargs())
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr or raw}")
    parsed = json.loads(raw)
    if isinstance(parsed, dict) and parsed.get("ok") is False:
        raise RuntimeError(f"Command returned ok=false: {json.dumps(parsed, ensure_ascii=False)}")
    return parsed


def call_plugin(plugin_key: str, method: str, data=None):
    if not plugin_key:
        raise RuntimeError("目标监听插件未加载，无法执行 plugin dev request")
    cmd = [orca_bin(), "plugin", "dev", "request", plugin_key, method, "--json"]
    if data is not None:
        cmd.extend(["--data", json.dumps(data, ensure_ascii=False)])
    res = run_json(cmd)
    return (res.get("result") or {}).get("result") if isinstance(res, dict) else res


def list_bot_chats():
    res = run_json([orca_bin(), "bot", "chats", "--bot", BOT_NAME, "--json"])
    return (res.get("result") or {}).get("chats") or []


def inspect_chat_usage(chat_id: str):
    """Read completed turn count without waking the agent."""
    if not chat_id:
        return {"turns": 0, "source": "none", "missing": True}
    if ORCA_SESSION_DB.exists():
        try:
            conn = sqlite3.connect(f"file:{ORCA_SESSION_DB}?mode=ro", uri=True, timeout=2.0)
            try:
                row = conn.execute(
                    "SELECT COALESCE(SUM(count), 0) FROM journal_ended_turn_counts WHERE session_id = ?",
                    (chat_id,),
                ).fetchone()
                turns = int(row[0] or 0) if row else 0
                return {"turns": turns, "source": "orca_db", "missing": False}
            finally:
                conn.close()
        except Exception:
            pass
    try:
        res = run_json([orca_bin(), "agent", "read", f"orca_session_id:{chat_id}", "--limit", "100", "--json"])
        payload = res.get("result") if isinstance(res, dict) else {}
        entries = payload.get("entries") or []
        user_turns = sum(
            1
            for item in entries
            if isinstance(item, dict) and item.get("kind") == "message" and item.get("role") == "user"
        )
        return {"turns": user_turns, "source": "agent_read_fallback", "missing": False}
    except Exception as exc:
        return {"turns": 0, "source": "error", "missing": False, "error": str(exc)}


def parse_iso_ts(raw: str):
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def track_age_days(meta: dict, spec_path: Path) -> float:
    ts = parse_iso_ts(str(meta.get("lastRotatedAt") or "")) or parse_iso_ts(str(meta.get("createdAt") or ""))
    if ts is None:
        ts = datetime.fromtimestamp(spec_path.stat().st_mtime, tz=timezone.utc)
    now = datetime.now(timezone.utc)
    return round(max(0.0, (now - ts).total_seconds() / 86400.0), 2)


def parse_spec(path: Path):
    text = path.read_text(encoding="utf-8")
    m = JSON_BLOCK_RE.search(text)
    if not m:
        raise ValueError(f"Spec missing ```json ... ``` metadata block: {path}")
    meta = json.loads(m.group(1))
    return meta, text, m.span(1)


def write_spec_meta(path: Path, text: str, span, meta: dict):
    rendered = json.dumps(meta, ensure_ascii=False, indent=2)
    updated = text[: span[0]] + rendered + text[span[1] :]
    path.write_text(updated, encoding="utf-8")


def remaining_ttl_hours(expires_at: str) -> float:
    if not expires_at:
        return 0.0
    dt = parse_iso_ts(expires_at)
    if dt is None:
        return 168.0
    now = datetime.now(timezone.utc)
    hours = (dt - now).total_seconds() / 3600.0
    return max(1.0, round(hours, 2))


def rebind_dingtalk_rule(rule: dict, new_chat: str):
    payload_rule = {k: v for k, v in rule.items() if k != "listenerStatus"}
    payload_rule["bot"] = BOT_NAME
    payload_rule["targetChatId"] = new_chat
    call_plugin(CACHE.get("dt"), "bridge.upsertRule", {"rule": payload_rule, "autoStart": True})


def rebind_wos_rule(rule: dict, new_chat: str):
    rule_id = rule["id"]
    ttl_hours = remaining_ttl_hours(str(rule.get("expiresAt") or ""))
    payload = {
        "id": rule_id,
        "name": rule["name"],
        "bot": BOT_NAME,
        "targetChat": new_chat,
        "projectCode": rule["projectCode"],
        "projectName": rule["projectName"],
        "ttlHours": ttl_hours,
        "includeExisting": False,
    }
    if rule.get("connectionName"):
        payload["connectionName"] = rule["connectionName"]
    if rule.get("iterationCode") and rule.get("iterationName"):
        payload["iterationCode"] = rule["iterationCode"]
        payload["iterationName"] = rule["iterationName"]
    if rule.get("states"):
        payload["states"] = rule["states"]
    if rule.get("assignees"):
        payload["assignees"] = rule["assignees"]
    if rule.get("events"):
        payload["events"] = rule["events"]
    if rule.get("pollIntervalSec"):
        payload["pollIntervalSec"] = rule["pollIntervalSec"]
    if rule.get("commentProbeEnabled") is False:
        payload["commentProbeEnabled"] = False
    if rule.get("commentPollIntervalSec"):
        payload["commentPollIntervalSec"] = rule["commentPollIntervalSec"]
    if rule.get("coalesceSeconds") is not None:
        payload["coalesceSeconds"] = rule["coalesceSeconds"]
    if rule.get("instruction"):
        payload["instruction"] = rule["instruction"]
    if rule.get("quietStart") and rule.get("quietEnd"):
        payload["quietStart"] = rule["quietStart"]
        payload["quietEnd"] = rule["quietEnd"]
    else:
        payload["allDay"] = True

    call_plugin(CACHE.get("wos"), "woswatch.removeRule", {"id": rule_id})
    call_plugin(CACHE.get("wos"), "woswatch.createRule", payload)


def open_fresh_triage_chat(track: str, spec_path: Path, old_chat_ids: set):
    subject = f"换壳续接：{track}"
    run_json(
        [
            orca_bin(),
            "orchestration",
            "send",
            "--to",
            f"bot:{BOT_NAME}",
            "--chat",
            "new",
            "--type",
            "handoff",
            "--subject",
            subject,
            "--body-file",
            str(spec_path),
            "--json",
        ]
    )
    for _ in range(10):
        chats = list_bot_chats()
        for chat in chats:
            cid = chat.get("id")
            if not cid or cid in old_chat_ids or chat.get("home") or chat.get("closed"):
                continue
            title = str(chat.get("title") or "")
            if track in title or subject in title:
                return cid
        new_candidates = [
            c for c in chats if c.get("id") and c["id"] not in old_chat_ids and not c.get("home") and not c.get("closed")
        ]
        if new_candidates:
            new_candidates.sort(key=lambda c: c.get("lastActivityAt") or 0, reverse=True)
            return new_candidates[0]["id"]
        time.sleep(0.5)
    raise RuntimeError(f"Opened new chat for {track} but could not locate its chat ID")


def main():
    parser = argparse.ArgumentParser(description="Usage- and age-aware rotation for 消息分诊官 tracks.")
    parser.add_argument("--track", help="Only inspect/rotate a specific track name")
    parser.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS, help=f"Rotate when user turns >= N (default {DEFAULT_MAX_TURNS})")
    parser.add_argument("--max-days", type=float, default=DEFAULT_MAX_DAYS, help=f"Rotate when age >= D days (default {DEFAULT_MAX_DAYS})")
    parser.add_argument("--force", action="store_true", help="Rotate active tracks regardless of usage/age")
    parser.add_argument("--dry-run", action="store_true", help="Inspect without rotating")
    parser.add_argument("--check-only", action="store_true", help="Precheck mode: exit 0 if any track needs rotation, exit 1 otherwise")
    args = parser.parse_args()

    if not SPECS_DIR.exists():
        print(json.dumps({"ok": True, "due": [], "rotated": [], "skipped": [], "note": "specs directory empty"}, ensure_ascii=False))
        sys.exit(1 if args.check_only else 0)

    dt_plugin = resolve_plugin_key("dt", "DINGTALK_COPILOT_PLUGIN_KEY", ("dingtalk-copilot-direct", "dingtalk-personal-copilot"))
    if not dt_plugin:
        raise SystemExit("未找到 dev 加载的钉钉监听插件（dingtalk-copilot-direct）")
    dt_state = call_plugin(dt_plugin, "bridge.listRules") or {}
    dt_map = {
        r["id"]: r
        for r in (dt_state.get("rules") or [])
        if isinstance(r, dict) and r.get("id") and r.get("enabled")
    }

    wos_plugin = resolve_plugin_key("wos", "WOS_WATCH_PLUGIN_KEY", ("wos-defect-watch",), required=False)
    wos_map = {}
    if wos_plugin:
        try:
            wos_state = call_plugin(wos_plugin, "woswatch.getSnapshot") or {}
            for entry in (wos_state.get("rules") or []):
                r = entry.get("rule") if isinstance(entry, dict) else None
                if isinstance(r, dict) and r.get("id") and r.get("enabled") and r.get("status") == "active":
                    wos_map[r["id"]] = r
        except Exception:
            wos_map = {}

    due = []
    rotated = []
    skipped = []

    for spec_path in sorted(SPECS_DIR.glob("*.md")):
        meta, text, span = parse_spec(spec_path)
        track = meta.get("track") or spec_path.stem
        if args.track and track != args.track:
            continue
        if meta.get("status") != "active":
            skipped.append({"track": track, "reason": f"status={meta.get('status')}"})
            continue

        dt_ids = [rid for rid in (meta.get("dingtalkRules") or []) if rid in dt_map]
        declared_wos = meta.get("wosRules") or []
        wos_ids = [rid for rid in declared_wos if rid in wos_map]
        if declared_wos and not wos_plugin:
            skipped.append({"track": track, "reason": "wos_plugin_unavailable_preserve"})
            continue
        if not dt_ids and not wos_ids:
            if not args.dry_run:
                meta["status"] = "closed"
                write_spec_meta(spec_path, text, span, meta)
            skipped.append({"track": track, "reason": "no_active_rules_auto_closed"})
            continue

        current_chat = str(meta.get("currentTriageChat") or "")
        usage = inspect_chat_usage(current_chat)
        age_days = track_age_days(meta, spec_path)

        reasons = []
        if args.force:
            reasons.append("forced")
        if usage.get("turns", 0) >= args.max_turns:
            reasons.append(f"turns={usage['turns']}>={args.max_turns}")
        if age_days >= args.max_days:
            reasons.append(f"ageDays={age_days}>={args.max_days}")

        if not reasons:
            skipped.append(
                {
                    "track": track,
                    "reason": "below_threshold",
                    "turns": usage.get("turns", 0),
                    "source": usage.get("source", ""),
                    "ageDays": age_days,
                }
            )
            continue

        item = {
            "track": track,
            "reasons": reasons,
            "oldChat": current_chat,
            "turns": usage.get("turns", 0),
            "source": usage.get("source", ""),
            "ageDays": age_days,
            "dingtalkRules": dt_ids,
            "wosRules": wos_ids,
        }
        due.append(item)

        if args.dry_run or args.check_only:
            continue

        existing_chat_ids = {c.get("id") for c in list_bot_chats() if c.get("id")}
        new_chat = open_fresh_triage_chat(track, spec_path, existing_chat_ids)
        for rid in dt_ids:
            rebind_dingtalk_rule(dt_map[rid], new_chat)
        for rid in wos_ids:
            rebind_wos_rule(wos_map[rid], new_chat)

        meta["currentTriageChat"] = new_chat
        meta["lastRotatedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
        write_spec_meta(spec_path, text, span, meta)
        item["newChat"] = new_chat
        rotated.append(item)

    print(
        json.dumps(
            {
                "ok": True,
                "thresholds": {"maxTurns": args.max_turns, "maxDays": args.max_days},
                "due": due,
                "rotated": rotated,
                "skipped": skipped,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.check_only:
        sys.exit(0 if due else 1)


if __name__ == "__main__":
    main()
