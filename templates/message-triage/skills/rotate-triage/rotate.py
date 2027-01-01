#!/usr/bin/env python3
"""按使用量/壳龄轮换 消息分诊官 的专有分诊 Chat（对齐发布官方案 A，--check-only 0-token 自动换壳）。

轨道档案位于分诊官 Bot 目录下 `specs/<track>.md`（可用 TRIAGE_BOT_HOME / TRIAGE_SPECS_DIR 覆盖），顶部为 ```json ... ``` 元数据块：
  {
    "track": "order-v1-uat",
    "status": "active",
    "targetBot": "order交付",
    "targetChat": "<chat-id>",
    "currentTriageChat": "<chat-id>",
    "previousChats": ["<chat-id>"],
    "dingtalkRules": ["order_uat_group"],
    "wosRules": ["order_uat_defects"],
    "createdAt": "2026-12-28T10:55:00+08:00",
    "lastRotatedAt": "2026-12-28T10:55:00+08:00"
  }

判定口径（status==active 的轨道）：
- 触发：turns >= --max-turns（默认 200，只读 Orca 会话库 journal_ended_turn_counts，回退 orca agent read）
  或 ageDays >= --max-days（默认 7）或 --force（不绕忙碌守卫）。
- 忙碌守卫（命中则 skip("busy")，不换壳）：旧分诊 Chat 仍有 open items（含无 Chat 归属的 open item）、
  该 Chat 存在 live_work=1 或 lifecycle_state in (running, pending) 的条目、或 lastTurn.state != "settled"。

真实换壳（默认执行，非 --check-only/--dry-run）：
1. 以旧分诊 Chat 标准标题（去掉已有「（归档 YYYYMMDD）」后缀）作 --subject，正文首行 `换壳续接：<track>` + 最新 spec 全文，
   调 `orca orchestration send --to bot:消息分诊官 --chat new --type handoff` 新建壳；轮询找到新壳并等 lastTurn settled。
2. 重绑该轨道所有钉钉规则（`watch.py patch --id <id> --target-chat <newChat>`）与 WOS 规则
   （`wos-watch.py patch --id <id> --target-chat <newChat>`，原位更新不删不重建），逐条回读核验 target 等于新 Chat；
   任一失败则全量回滚已重绑规则到旧 Chat 并中止（退出码 2，spec 不动）。
3. 原子写回 spec（重读最新 spec，仅替换头部 JSON 元数据块：更新 currentTriageChat、previousChats、lastRotatedAt）
   并回读校验；写入或回读失败时自动把已重绑规则回滚回旧 Chat（若新壳已落盘则一并还原 spec）并退出 2——
   此时规则、spec、新壳三方一致，消除「规则已切新壳、spec 仍写旧壳」的脑裂。
4. 旧壳收尾：best-effort 改名 `<标准标题>（归档 YYYYMMDD）`（标准标题去掉归档后缀与历史遗留「换壳续接：」前缀，
   失败只记 warning，不回滚），随后尝试
   `orca bot chats close <old> --bot 消息分诊官` 并复查 closed==true；若被 Orca 拒绝（如历史 Run / 未答复
   open_bot_requests）或关闭失败，**不回退改名、不回滚规则、不回滚 spec**，记录 warnings
   （oldChatClosed=false、closeStatus=refused|failed、closeReason）并正常返回退出码 0。

并发保护：运行期对 .rotate.lock 加非阻塞文件锁（fcntl.flock），已有实例在跑时直接报错退出 2。

退出码：0=换壳成功（含旧壳 close 被拒的优雅降级）/ --check-only 有到期且空闲；1=无到期或全部忙碌；2=运行错误。
"""

import argparse
try:
    import fcntl
except ImportError:  # Windows 无 fcntl：退化为不加锁（由忙碌守卫与单实例定时任务兜底）
    fcntl = None
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


def build_subprocess_invocation(cmd, windows: bool = None, comspec: str = None):
    if windows is None:
        windows = (os.name == "nt")
    if windows and cmd and str(cmd[0]).lower().endswith((".cmd", ".bat")):
        comspec = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/d", "/s", "/c", subprocess.list2cmdline([str(c) for c in cmd])], False
    return [str(c) for c in cmd], False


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


def find_bot_home(bot_name: str) -> Path:
    override = os.environ.get("TRIAGE_BOT_HOME")
    if override:
        return Path(override)
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "bot.json").exists():
        return candidate
    bots_root = Path(os.environ.get("ORCA_BOTS_DIR", str(Path.home() / ".orca" / "bots")))
    for bj in sorted(bots_root.glob("*/bot.json")):
        try:
            if json.loads(bj.read_text(encoding="utf-8")).get("name") == bot_name:
                return bj.parent
        except Exception:
            continue
    return candidate


def skill_script(env_name: str, skill_name: str, filename: str) -> Path:
    explicit = os.environ.get(env_name)
    if explicit:
        return Path(explicit)
    candidates = [
        Path.home() / ".agents" / "skills" / skill_name / "scripts" / filename,
        Path.home() / ".claude" / "skills" / skill_name / "scripts" / filename,
    ]
    return next((p for p in candidates if p.exists()), candidates[0])


BOT_NAME = os.environ.get("TRIAGE_BOT_NAME", "消息分诊官")
BOT_HOME = find_bot_home(BOT_NAME)
SPECS_DIR = Path(os.environ["TRIAGE_SPECS_DIR"]) if os.environ.get("TRIAGE_SPECS_DIR") else BOT_HOME / "specs"
ORCA_SESSION_DB = orca_session_db()
ORCA_BIN = orca_bin()
WATCH_PY = skill_script("DINGTALK_WATCH_SCRIPT", "dingtalk-watch", "watch.py")
WOS_WATCH_PY = skill_script("WOS_WATCH_SCRIPT", "wos-watch", "wos-watch.py")
PYTHON_BIN = os.environ.get("PYTHON", sys.executable)
LOCK_PATH = Path(__file__).resolve().parent / ".rotate.lock"

DEFAULT_MAX_TURNS = 200
DEFAULT_MAX_DAYS = 7.0
DEFAULT_FIND_TIMEOUT = 5.0
DEFAULT_SETTLE_TIMEOUT = 120.0
DEFAULT_POLL_INTERVAL = 0.5

JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
ARCHIVE_MARK = "归档"
ARCHIVE_SUFFIX_RE = re.compile(r"[（(]\s*归档[^）)]*[）)]\s*$")
HANDOFF_MARK_PREFIX = "换壳续接："
LEGACY_TITLE_PREFIX_RE = re.compile(r"^\s*换壳续接\s*[:：]\s*")


class RotationError(RuntimeError):
    """换壳流程中的可预期错误（CLI/DB/等待超时/规则重绑/关闭旧壳失败等）。"""


def sleep(seconds: float):
    time.sleep(seconds)


def now_ms() -> int:
    return int(time.time() * 1000)


def run_json(cmd, timeout=60):
    cmd = [orca_bin() if str(c) == ORCA_BIN else c for c in cmd]
    try:
        full_cmd, use_shell = build_subprocess_invocation(cmd)
        p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout, shell=use_shell, **subprocess_hidden_kwargs())
    except Exception as exc:
        raise RotationError(f"命令执行失败: {' '.join(str(c) for c in cmd)}: {exc}") from exc
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        detail = (p.stderr or raw or "").strip()
        raise RotationError(f"命令失败 ({p.returncode}): {' '.join(str(c) for c in cmd)}: {detail[:500]}")
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise RotationError(f"命令输出不是 JSON: {' '.join(str(c) for c in cmd)}: {raw[:200]}") from exc
    if isinstance(parsed, dict) and parsed.get("ok") is False:
        raise RotationError(f"命令返回 ok=false: {json.dumps(parsed, ensure_ascii=False)[:500]}")
    return parsed


def run_watch_cli(script: Path, args, timeout=60):
    """调用 watch.py / wos-watch.py 子命令并解析 stdout JSON。"""
    return run_json([PYTHON_BIN, str(script)] + list(args), timeout=timeout)


def list_bot_chats():
    """列出消息分诊官全部 Chat（--all 含 closed，用于排除已有壳并核对 close 结果）。"""
    res = run_json([ORCA_BIN, "bot", "chats", "--bot", BOT_NAME, "--all", "--json"])
    return (res.get("result") or {}).get("chats") or []


def list_open_items():
    """列出消息分诊官当前 open items（Needs you / In progress / Waiting / Planned）。"""
    res = run_json([ORCA_BIN, "bot", "item", "list", "--bot", BOT_NAME, "--limit", "100", "--json"])
    return (res.get("result") or {}).get("items") or []


def strip_archive_suffix(title: str) -> str:
    return ARCHIVE_SUFFIX_RE.sub("", str(title or "")).strip()


def standard_title(title: str) -> str:
    """去掉归档后缀与历史遗留的「换壳续接：」前缀，避免新壳与归档标题叠前缀。"""
    cleaned = strip_archive_suffix(title)
    while True:
        stripped = LEGACY_TITLE_PREFIX_RE.sub("", cleaned, count=1).strip()
        if stripped == cleaned:
            return cleaned
        cleaned = stripped


def send_rotation_handoff(track: str, subject: str, spec_text: str):
    """以标准标题作 --subject 新建壳；正文首行 `换壳续接：<track>` + 接管强提醒 + 轨道档案全文。"""
    checklist = (
        "【接管纪律（后续每轮生效）】\n"
        "- 本轮仅回复 `已接管 " + track + "`，不触发业务转发；\n"
        "- 后续收到监听推送：放行首选 `python3 skills/rotate-triage/route-send.py --track " + track + " ...`（禁手敲 `--chat`），发完同步更新 `./specs/" + track + ".md`「近期已转发」（仅留最近 10 条），回合末尾一律输出 `NO_REPLY`（勿输出可见中文小结）；\n"
        "- 严禁对监听插件推送调用 `orchestration reply`。"
    )
    body = f"{HANDOFF_MARK_PREFIX}{track}\n\n{checklist}\n\n{spec_text}"
    fd, tmp_path = tempfile.mkstemp(prefix=f"rotate-triage-{track}-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        run_json(
            [
                ORCA_BIN,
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
                tmp_path,
                "--json",
            ]
        )
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def rename_chat(chat_id: str, name: str):
    run_json([ORCA_BIN, "chat", "rename", "--session", chat_id, "--name", name, "--json"])


def close_chat(chat_id: str):
    return run_json([ORCA_BIN, "bot", "chats", "close", chat_id, "--bot", BOT_NAME, "--json"])


def inspect_chat_stats(chat_id: str):
    """只读查询 Orca 会话库：turns 与未 settled 条目数。"""
    if ORCA_SESSION_DB.exists():
        try:
            conn = sqlite3.connect(f"file:{ORCA_SESSION_DB}?mode=ro", uri=True, timeout=2.0)
            try:
                conn.execute("PRAGMA query_only = ON")
                turns_row = conn.execute(
                    "SELECT COALESCE(SUM(count), 0) FROM journal_ended_turn_counts WHERE session_id = ?",
                    (chat_id,),
                ).fetchone()
                live_row = conn.execute(
                    "SELECT COUNT(*) FROM journal_items WHERE session_id = ? AND hidden = 0"
                    " AND (live_work = 1 OR lifecycle_state IN ('running', 'pending'))",
                    (chat_id,),
                ).fetchone()
            finally:
                conn.close()
            return {
                "turns": int(turns_row[0] or 0) if turns_row else 0,
                "unsettled": int(live_row[0] or 0) if live_row else 0,
                "source": "orca_db",
            }
        except sqlite3.Error:
            pass
    if not chat_id:
        return {"turns": 0, "unsettled": 0, "source": "none", "missing": True}
    try:
        res = run_json([ORCA_BIN, "agent", "read", f"orca_session_id:{chat_id}", "--limit", "100", "--json"])
        payload = res.get("result") if isinstance(res, dict) else {}
        entries = payload.get("entries") or []
        user_turns = sum(
            1
            for item in entries
            if isinstance(item, dict) and item.get("kind") == "message" and item.get("role") == "user"
        )
        return {"turns": user_turns, "unsettled": 0, "source": "agent_read_fallback"}
    except Exception as exc:
        return {"turns": 0, "unsettled": 0, "source": "error", "error": str(exc)}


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
        raise RotationError(f"Spec missing ```json ... ``` metadata block: {path}")
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise RotationError(f"Spec JSON 元数据解析失败: {path}: {exc}") from exc
    return meta, text, m.span(1)


def write_spec_meta_atomic(path: Path, mutate):
    """重读最新 spec，仅替换头部 JSON 元数据块，临时文件 + os.replace 原子落盘（防 lost-update）。"""
    text = path.read_text(encoding="utf-8")
    m = JSON_BLOCK_RE.search(text)
    if not m:
        raise RotationError(f"Spec missing ```json ... ``` metadata block: {path}")
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise RotationError(f"Spec JSON 元数据解析失败: {path}: {exc}") from exc
    meta = mutate(meta) or meta
    rendered = json.dumps(meta, ensure_ascii=False, indent=2)
    updated = text[: m.start(1)] + rendered + text[m.end(1) :]
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(updated)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return meta


def patch_dingtalk_rule(rule_id: str, new_chat: str):
    """钉钉规则原位 patch 目标 Chat（不删不重建、不冲其他字段）。"""
    return run_watch_cli(WATCH_PY, ["patch", "--id", rule_id, "--target-chat", new_chat])


def verify_dingtalk_rule(rule_id: str, new_chat: str):
    out = run_watch_cli(WATCH_PY, ["get", "--id", rule_id])
    actual = out.get("targetChatId") if isinstance(out, dict) else None
    if actual != new_chat:
        raise RotationError(f"钉钉规则回读校验失败：{rule_id} targetChatId={actual!r}，期望 {new_chat}")
    return actual


def patch_wos_rule(rule_id: str, new_chat: str):
    """WOS 规则原位 patch 目标 Chat（不 remove/create，保留基线快照）。"""
    return run_watch_cli(WOS_WATCH_PY, ["patch", "--id", rule_id, "--target-chat", new_chat])


def verify_wos_rule(rule_id: str, new_chat: str):
    out = run_watch_cli(WOS_WATCH_PY, ["get", "--id", rule_id])
    rule = out.get("rule") if isinstance(out, dict) else None
    actual = rule.get("targetChat") if isinstance(rule, dict) else None
    if actual != new_chat:
        raise RotationError(f"WOS 规则回读校验失败：{rule_id} targetChat={actual!r}，期望 {new_chat}")
    return actual


def busy_reasons_for_chat(chat: dict, open_items, stats: dict):
    """忙碌守卫：旧分诊 Chat 的 open item（含无 Chat 归属 open item）、live_work、lastTurn。"""
    reasons = []
    chat_id = chat.get("id")
    for item in open_items:
        item_chat = ((item.get("chat") or {}).get("id")) if isinstance(item, dict) else None
        if item_chat and item_chat != chat_id:
            continue
        reasons.append(f"open_items=#{item.get('number')}({item.get('status')})")
    if stats.get("unsettled", 0) > 0:
        reasons.append(f"live_work={stats['unsettled']}")
    last_turn = chat.get("lastTurn") or {}
    state = last_turn.get("state")
    if state != "settled":
        reasons.append(f"lastTurn={state}")
    return reasons


def title_matches(subject: str, title: str) -> bool:
    subject = subject.strip()
    title = title.strip()
    if not subject or not title or ARCHIVE_MARK in title:
        return False
    return title == subject or subject in title or title in subject


def wait_for_new_chat(track: str, subject: str, known_ids: set, args):
    """轮询查找新建的分诊壳：id 不在旧集合、未关闭非 Home、标题与旧标准标题匹配且不含归档。"""
    attempts = max(1, math.ceil(args.find_timeout / max(args.poll_interval, 0.01)))
    for i in range(attempts):
        chats = list_bot_chats()
        candidates = []
        for chat in chats:
            cid = chat.get("id")
            if not cid or cid in known_ids or chat.get("closed") or chat.get("home"):
                continue
            if not title_matches(subject, str(chat.get("title") or "")):
                continue
            candidates.append(chat)
        if candidates:
            candidates.sort(key=lambda c: c.get("lastActivityAt") or 0, reverse=True)
            return candidates[0]
        if i < attempts - 1:
            sleep(args.poll_interval)
    raise RotationError(f"新建分诊壳后未找到标题匹配「{subject}」的新 Chat（track={track}）")


def wait_for_new_chat_settled(new_chat_id: str, not_before_ms: int, args):
    """等待新壳本次 handoff 回合结束（lastTurn.state=settled 且时间不早于发送时刻）。"""
    attempts = max(1, math.ceil(args.settle_timeout / max(args.poll_interval, 0.01)))
    last_state = "missing"
    for i in range(attempts):
        chats = list_bot_chats()
        entry = next((c for c in chats if c.get("id") == new_chat_id), None)
        if entry is None or entry.get("closed") or entry.get("home"):
            raise RotationError(f"新壳 {new_chat_id} 不存在或已关闭，中止换壳")
        last_turn = entry.get("lastTurn") or {}
        last_state = last_turn.get("state")
        last_at = int(last_turn.get("at") or 0)
        if last_state == "settled" and last_at >= not_before_ms:
            return entry
        if i < attempts - 1:
            sleep(args.poll_interval)
    raise RotationError(f"等待新壳 {new_chat_id} settled 超时（lastTurn={last_state}），中止换壳，旧壳与 spec 未改动")


def _rollback_rules(rebound, target_chat: str):
    """best-effort 把已重绑规则 patch 回 target_chat，返回失败明细列表。"""
    rollback_errors = []
    for kind, rid in reversed(rebound):
        try:
            (patch_dingtalk_rule if kind == "dingtalk" else patch_wos_rule)(rid, target_chat)
        except Exception as rollback_exc:
            rollback_errors.append(f"{kind}:{rid}: {rollback_exc}")
    return rollback_errors


def _rebind_all_rules(dt_ids, wos_ids, new_chat: str, old_chat: str):
    """逐条 patch + 回读校验；任一失败则 best-effort 回滚所有已重绑规则到旧 chat 并抛错。"""
    rebound = []
    try:
        for rid in dt_ids:
            patch_dingtalk_rule(rid, new_chat)
            rebound.append(("dingtalk", rid))
            verify_dingtalk_rule(rid, new_chat)
        for rid in wos_ids:
            patch_wos_rule(rid, new_chat)
            rebound.append(("wos", rid))
            verify_wos_rule(rid, new_chat)
    except RotationError as exc:
        rollback_errors = _rollback_rules(rebound, old_chat)
        detail = f"；回滚失败: {'; '.join(rollback_errors)}" if rollback_errors else "；已回滚已重绑规则到旧 Chat"
        raise RotationError(f"规则重绑失败中止（新壳未启用）: {exc}{detail}") from exc


def _restore_spec_after_failed_write(spec_path: Path, old_chat: str, new_chat: str, prev_rotated_at):
    """写 spec 报错但落盘已切到新壳时，best-effort 还原 currentTriageChat/previousChats/lastRotatedAt。"""
    try:
        meta, _text, _span = parse_spec(spec_path)
    except Exception as exc:
        return f"spec 回读失败无法确认是否需要还原: {exc}"
    if meta.get("currentTriageChat") != new_chat:
        return None

    def _revert(latest_meta):
        latest_meta["currentTriageChat"] = old_chat
        prev = [p for p in (latest_meta.get("previousChats") or []) if p != old_chat]
        if prev:
            latest_meta["previousChats"] = prev
        else:
            latest_meta.pop("previousChats", None)
        if prev_rotated_at is None:
            latest_meta.pop("lastRotatedAt", None)
        else:
            latest_meta["lastRotatedAt"] = prev_rotated_at
        return latest_meta

    try:
        write_spec_meta_atomic(spec_path, _revert)
    except Exception as exc:
        return f"spec 还原失败: {exc}"
    return None


def classify_close_failure(error_text: str) -> str:
    """区分 Orca 有意拒绝（refused）与一般关闭失败，用于降级告警分类。"""
    lowered = (error_text or "").lower()
    if "refused" in lowered or "running workers, unread mail or an unanswered request" in lowered:
        return "refused"
    return "failed"


def rotate_track(spec_path: Path, meta: dict, track: str, old_chat: dict, chats, args):
    """单轨道真实换壳（消除脑裂顺序）：
    建新壳并 settled -> 重绑并回读校验规则（失败回滚规则、spec 不动）-> 原子回写 spec 并回读
    -> 旧壳归档改名 + best-effort close（被拒/失败保留归档改名与已切通的新壳/规则/spec，记 warnings 正常退出 0）。
    """
    old_id = old_chat["id"]
    old_title = standard_title(str(old_chat.get("title") or meta.get("title") or ""))
    if not old_title:
        raise RotationError(f"轨道 {track} 旧壳缺少标准标题，无法创建同标题新壳")
    if ARCHIVE_MARK in old_title:
        raise RotationError(f"轨道 {track} 旧壳标题异常（含归档标记）: {old_title}")

    known_ids = {c.get("id") for c in chats if c.get("id")}
    known_ids.add(old_id)
    previous = meta.get("previousChats") or []
    for prev in previous:
        if isinstance(prev, str):
            known_ids.add(prev)
        elif isinstance(prev, dict) and prev.get("id"):
            known_ids.add(prev["id"])

    # 发送前重读最新 spec 全文，避免用旧快照交接
    _, latest_text, _ = parse_spec(spec_path)
    send_started_ms = now_ms()
    send_rotation_handoff(track, old_title, latest_text)
    new_chat = wait_for_new_chat(track, old_title, known_ids, args)
    new_chat_id = new_chat["id"]
    wait_for_new_chat_settled(new_chat_id, send_started_ms, args)

    # ② 规则重绑 + 逐条回读校验；任一失败全量回滚已重绑规则到旧壳并中止（spec 不动）
    dt_ids = [rid for rid in (meta.get("dingtalkRules") or []) if isinstance(rid, str) and rid]
    wos_ids = [rid for rid in (meta.get("wosRules") or []) if isinstance(rid, str) and rid]
    _rebind_all_rules(dt_ids, wos_ids, new_chat_id, old_id)

    # ③ 原子写回 spec 并回读校验：此时规则、spec、新壳三方一致；写入或回读失败则回滚规则到旧壳并中止
    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    prev_rotated_at = meta.get("lastRotatedAt")

    def _mutate(latest_meta):
        latest_meta["currentTriageChat"] = new_chat_id
        prev = list(latest_meta.get("previousChats") or [])
        prev.append(old_id)
        latest_meta["previousChats"] = prev
        latest_meta["lastRotatedAt"] = now_iso
        return latest_meta

    rebound = [("dingtalk", rid) for rid in dt_ids] + [("wos", rid) for rid in wos_ids]
    try:
        write_spec_meta_atomic(spec_path, _mutate)
        _, verify_text, _ = parse_spec(spec_path)
        verify_meta = json.loads(JSON_BLOCK_RE.search(verify_text).group(1))
        if verify_meta.get("currentTriageChat") != new_chat_id:
            raise RotationError(f"spec 回读校验失败：currentTriageChat={verify_meta.get('currentTriageChat')!r}，期望 {new_chat_id}")
    except Exception as exc:
        rollback_errors = _rollback_rules(rebound, old_id)
        restore_error = _restore_spec_after_failed_write(spec_path, old_id, new_chat_id, prev_rotated_at)
        if restore_error:
            rollback_errors.append(f"spec: {restore_error}")
        detail = f"；回滚失败: {'; '.join(rollback_errors)}" if rollback_errors else "；已回滚已重绑规则到旧 Chat，spec 保持旧壳"
        raise RotationError(f"spec 写入/回读校验失败中止（新壳未启用）: {exc}{detail}") from exc

    # ④ 旧壳收尾：归档改名（best-effort）+ close（被拒/失败优雅降级，不回滚）
    warnings = []
    archive_title = f"{old_title}（{ARCHIVE_MARK} {datetime.now().strftime('%Y%m%d')}）"
    archived = False
    rename_error = None
    try:
        rename_chat(old_id, archive_title)
        fresh = list_bot_chats()
        old_entry = next((c for c in fresh if c.get("id") == old_id), None)
        if old_entry and archive_title in str(old_entry.get("title") or ""):
            archived = True
        else:
            rename_error = "rename_not_applied"
    except Exception as exc:
        rename_error = str(exc)
    if not archived:
        warnings.append(f"旧壳归档改名未生效（{old_id}）: {rename_error or 'unknown'}")

    old_chat_closed = False
    close_status = "closed"
    close_reason = ""
    try:
        close_res = close_chat(old_id)
        entries = ((close_res or {}).get("result") or {}).get("chats") if isinstance(close_res, dict) else None
        close_entry = (
            next((c for c in entries if isinstance(c, dict) and c.get("chatId") == old_id), None)
            if isinstance(entries, list)
            else None
        )
        if close_entry and close_entry.get("status") == "refused":
            close_reason = str(close_entry.get("reason") or "refused")
            close_status = classify_close_failure(f"refused {close_reason}")
        else:
            fresh = list_bot_chats()
            old_entry = next((c for c in fresh if c.get("id") == old_id), None)
            if old_entry and old_entry.get("closed"):
                old_chat_closed = True
            else:
                close_status = "failed"
                close_reason = "close returned but old chat is still open"
    except Exception as exc:
        close_reason = str(exc)
        close_status = classify_close_failure(close_reason)
    if not old_chat_closed:
        warnings.append(
            f"旧壳未关闭（{old_id}），closeStatus={close_status}，原因：{close_reason}；"
            "已保留归档改名、规则与 spec 均已切到新壳，可待人工或下次巡检处理"
        )

    return {
        "track": track,
        "oldChat": old_id,
        "oldTitle": old_title,
        "newChat": new_chat_id,
        "newTitle": new_chat.get("title"),
        "dingtalkRules": dt_ids,
        "wosRules": wos_ids,
        "archived": archived,
        "archivedTitle": archive_title if archived else None,
        "renameError": rename_error,
        "oldChatClosed": old_chat_closed,
        "closedOld": old_chat_closed,
        "closeStatus": close_status,
        "closeReason": close_reason,
        "warnings": warnings,
        "rotatedAt": now_iso,
    }


def build_parser():
    parser = argparse.ArgumentParser(description="按使用量/壳龄轮换 消息分诊官 的专有分诊 Chat（默认真实执行，--check-only 仅做 0-token precheck）。")
    parser.add_argument("--track", help="只检查/轮换指定 track 名的轨道")
    parser.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS, help=f"turns >= N 触发换壳（默认 {DEFAULT_MAX_TURNS}）")
    parser.add_argument("--max-days", type=float, default=DEFAULT_MAX_DAYS, help=f"壳龄 >= D 天触发换壳（默认 {DEFAULT_MAX_DAYS}）")
    parser.add_argument("--find-timeout", type=float, default=DEFAULT_FIND_TIMEOUT, help=f"新建壳后等待新 Chat 出现秒数（默认 {DEFAULT_FIND_TIMEOUT}）")
    parser.add_argument("--settle-timeout", type=float, default=DEFAULT_SETTLE_TIMEOUT, help=f"等待新壳 settled 秒数（默认 {DEFAULT_SETTLE_TIMEOUT}）")
    parser.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL, help=f"轮询间隔秒数（默认 {DEFAULT_POLL_INTERVAL}）")
    parser.add_argument("--force", action="store_true", help="忽略阈值对所有 active 轨道换壳（不绕过忙碌守卫）")
    parser.add_argument("--dry-run", action="store_true", help="只检查并输出计划，不做任何外部变更")
    parser.add_argument("--check-only", action="store_true", help="Precheck 模式：有到期且空闲轨道退出 0，否则退出 1")
    return parser


def run(args):
    if not SPECS_DIR.exists():
        print(
            json.dumps(
                {"ok": True, "due": [], "rotated": [], "skipped": [], "failed": [], "tracks": [], "note": "specs directory empty"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1 if args.check_only else 0

    due = []
    rotated = []
    skipped = []
    failed = []
    tracks = []

    for spec_path in sorted(SPECS_DIR.glob("*.md")):
        meta, _text, _span = parse_spec(spec_path)
        track = meta.get("track") or spec_path.stem
        if args.track and track != args.track:
            continue
        if meta.get("status") != "active":
            skipped.append({"track": track, "reason": f"status={meta.get('status')}"})
            continue

        dt_ids = [rid for rid in (meta.get("dingtalkRules") or []) if isinstance(rid, str) and rid]
        wos_ids = [rid for rid in (meta.get("wosRules") or []) if isinstance(rid, str) and rid]
        if not dt_ids and not wos_ids:
            if not args.dry_run and not args.check_only:
                write_spec_meta_atomic(spec_path, lambda m: {**m, "status": "closed"})
            skipped.append({"track": track, "reason": "no_active_rules_auto_closed"})
            continue

        current_chat_id = str(meta.get("currentTriageChat") or "")
        chats = list_bot_chats()
        old_chat = next((c for c in chats if c.get("id") == current_chat_id), None)
        if old_chat is None or old_chat.get("closed"):
            skipped.append({"track": track, "reason": "no_active_triage_chat", "chat": current_chat_id})
            continue

        stats = inspect_chat_stats(current_chat_id)
        age_days = track_age_days(meta, spec_path)
        open_items = list_open_items()

        reasons = []
        if args.force:
            reasons.append("forced")
        if stats.get("turns", 0) >= args.max_turns:
            reasons.append(f"turns={stats['turns']}>={args.max_turns}")
        if age_days >= args.max_days:
            reasons.append(f"ageDays={age_days}>={args.max_days}")

        busy_reasons = busy_reasons_for_chat(old_chat, open_items, stats)
        entry = {
            "track": track,
            "chat": current_chat_id,
            "title": old_chat.get("title"),
            "turns": stats.get("turns", 0),
            "source": stats.get("source", ""),
            "ageDays": age_days,
            "due": bool(reasons),
            "reasons": reasons,
            "busy": bool(busy_reasons),
            "skip": "",
        }
        tracks.append(entry)

        if not reasons:
            entry["skip"] = "below_threshold"
            skipped.append(
                {
                    "track": track,
                    "reason": "below_threshold",
                    "turns": stats.get("turns", 0),
                    "source": stats.get("source", ""),
                    "ageDays": age_days,
                }
            )
            continue

        due_item = {
            "track": track,
            "reasons": reasons,
            "oldChat": current_chat_id,
            "oldTitle": old_chat.get("title"),
            "turns": stats.get("turns", 0),
            "ageDays": age_days,
            "busy": bool(busy_reasons),
            "dingtalkRules": dt_ids,
            "wosRules": wos_ids,
        }
        due.append(due_item)

        if busy_reasons:
            entry["skip"] = "busy: " + "; ".join(busy_reasons)
            skipped.append({"track": track, "reason": "busy", "detail": busy_reasons, "oldChat": current_chat_id})
            continue

        if args.dry_run or args.check_only:
            continue

        try:
            result = rotate_track(spec_path, meta, track, old_chat, chats, args)
        except RotationError as exc:
            print(f"ERROR: {track}: {exc}", file=sys.stderr)
            failed.append({"track": track, "error": str(exc)})
            entry["error"] = str(exc)
            break
        rotated.append(result)
        entry["rotated"] = True
        entry["newChat"] = result["newChat"]
        entry["oldChatClosed"] = result.get("oldChatClosed", False)
        entry["warnings"] = list(result.get("warnings") or [])
        for warning in result.get("warnings") or []:
            print(f"WARNING: {track}: {warning}", file=sys.stderr)

    print(
        json.dumps(
            {
                "ok": not failed,
                "thresholds": {"maxTurns": args.max_turns, "maxDays": args.max_days},
                "due": due,
                "rotated": rotated,
                "skipped": skipped,
                "failed": failed,
                "warnings": [w for item in rotated for w in (item.get("warnings") or [])],
                "tracks": tracks,
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    if args.check_only:
        runnable = [item for item in due if not item.get("busy")]
        return 0 if runnable else 1
    if failed:
        return 2
    return 0


def acquire_rotation_lock():
    """非阻塞文件锁：防止定时与人工并发运行重入；不删除锁文件避免 unlink 竞态。"""
    if fcntl is None:
        return None
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise RotationError(f"已有另一个 rotate.py 实例在运行（锁文件 {LOCK_PATH} 被占用），本次退出: {exc}") from exc
    return fd


def release_rotation_lock(fd):
    if fd is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def main(argv=None):
    args = build_parser().parse_args(argv)
    lock_fd = None
    try:
        lock_fd = acquire_rotation_lock()
        return run(args)
    except RotationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        if lock_fd is not None:
            release_rotation_lock(lock_fd)


if __name__ == "__main__":
    sys.exit(main())
