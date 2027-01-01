#!/usr/bin/env python3
"""项目 Bot 换壳一键切路由脚本（只改分诊轨道档案的 targetChat，绝不动监听规则目标）。

背景：走分诊官的监听规则始终投递到分诊官自己当前 Chat（spec 元数据 `currentTriageChat`），
再由分诊官按 spec `targetChat` handoff 给项目 Bot 当前会话。项目 Bot 换壳时，
只需要把受影响轨道 spec 的 `targetChat` 从旧 Chat 切到新 Chat，**严禁修改分诊官名下
监听规则的 targetChat（否则会拆流/触发插件 Bot-Chat 归属校验失败）**。

轨道档案位于分诊官 Bot 目录下 `specs/<track>.md`（可用 TRIAGE_BOT_HOME / TRIAGE_SPECS_DIR 覆盖）。

用法：
  switch-target.py --track <name> --to-chat <newChatId> [--dry-run] [--json]
  switch-target.py --target-bot <bot> --from-chat <oldChatId> --to-chat <newChatId> [--dry-run] [--json]

执行内容：
1. 校验目标轨道 status == active（非 active 默认拒绝并提示 mergedIntoTrack，`--allow-closed` 可覆写）；
   校验 --to-chat 确实属于目标 Bot 且未关闭（`orca bot chats --bot <bot> --all --json`）。
2. 按 --track 或 --target-bot + --from-chat 定位受影响轨道 spec（可多轨道）。
3. 巡检并输出：关联钉钉/WOS 规则当前指向（硬断言必须指向 `currentTriageChat`，漂移即告警并阻断写入）；
   同群其他轨道重叠/高优 exclusive 提示；项目 Bot 名下绑定旧 Chat 的直连钉钉/WOS 规则与 Orca Automations 清单。
4. --dry-run 只打印报告不写盘；正式执行时重读最新 spec、仅原子更新头部 JSON 元数据块
   （`targetChat`、`previousTargetChats`、`lastTargetSwitchedAt`），写后回读校验。

退出码：0=成功（含 dry-run 无阻断）；1=按 --target-bot/--from-chat 未匹配到轨道；2=参数/校验/运行错误或存在阻断级告警。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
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

JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


class SwitchError(RuntimeError):
    """切路由流程中的可预期错误。"""


def run_json(cmd, timeout=60):
    cmd = [orca_bin() if str(c) == ORCA_BIN else c for c in cmd]
    try:
        full_cmd, use_shell = build_subprocess_invocation(cmd)
        p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout, shell=use_shell, **subprocess_hidden_kwargs())
    except Exception as exc:
        raise SwitchError(f"命令执行失败: {' '.join(str(c) for c in cmd)}: {exc}") from exc
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        detail = (p.stderr or raw or "").strip()
        raise SwitchError(f"命令失败 ({p.returncode}): {' '.join(str(c) for c in cmd)}: {detail[:500]}")
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise SwitchError(f"命令输出不是 JSON: {' '.join(str(c) for c in cmd)}: {raw[:200]}") from exc
    if isinstance(parsed, dict) and parsed.get("ok") is False:
        raise SwitchError(f"命令返回 ok=false: {json.dumps(parsed, ensure_ascii=False)[:500]}")
    return parsed


def list_bot_chats(bot: str):
    res = run_json([ORCA_BIN, "bot", "chats", "--bot", bot, "--all", "--json"])
    return (res.get("result") or {}).get("chats") or []


def list_dingtalk_rules():
    res = run_json([PYTHON_BIN, str(WATCH_PY), "list"])
    rules = res.get("rules") if isinstance(res, dict) else []
    return rules if isinstance(rules, list) else []


def list_wos_rules():
    res = run_json([PYTHON_BIN, str(WOS_WATCH_PY), "list"])
    out = []
    for entry in (res.get("rules") or []) if isinstance(res, dict) else []:
        if isinstance(entry, dict) and isinstance(entry.get("rule"), dict):
            out.append(entry["rule"])
        elif isinstance(entry, dict) and entry.get("id"):
            out.append(entry)
    return out


def list_automations():
    res = run_json([ORCA_BIN, "automations", "list", "--json"])
    return (res.get("result") or {}).get("automations") or []


def parse_spec(path: Path):
    text = path.read_text(encoding="utf-8")
    m = JSON_BLOCK_RE.search(text)
    if not m:
        raise SwitchError(f"Spec missing ```json ... ``` metadata block: {path}")
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise SwitchError(f"Spec JSON 元数据解析失败: {path}: {exc}") from exc
    return meta, text


def write_spec_meta_atomic(path: Path, mutate):
    text = path.read_text(encoding="utf-8")
    m = JSON_BLOCK_RE.search(text)
    if not m:
        raise SwitchError(f"Spec missing ```json ... ``` metadata block: {path}")
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise SwitchError(f"Spec JSON 元数据解析失败: {path}: {exc}") from exc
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


def load_specs():
    specs = []
    if not SPECS_DIR.exists():
        return specs
    for spec_path in sorted(SPECS_DIR.glob("*.md")):
        meta, _text = parse_spec(spec_path)
        specs.append({"path": spec_path, "meta": meta, "track": meta.get("track") or spec_path.stem})
    return specs


def select_specs(specs, args):
    if args.track:
        matched = [s for s in specs if s["track"] == args.track or s["path"].stem == args.track]
        if not matched:
            raise SwitchError(f"未找到轨道：{args.track}")
        return matched
    if args.target_bot and args.from_chat:
        return [
            s for s in specs
            if s["meta"].get("targetBot") == args.target_bot and s["meta"].get("targetChat") == args.from_chat
        ]
    raise SwitchError("请指定 --track，或同时指定 --target-bot 与 --from-chat")


def validate_to_chat(target_bot: str, to_chat: str):
    chats = list_bot_chats(target_bot)
    chat = next((c for c in chats if isinstance(c, dict) and c.get("id") == to_chat), None)
    if chat is None:
        raise SwitchError(f"--to-chat 不属于 Bot「{target_bot}」：{to_chat}（请用 orca bot chats --bot '{target_bot}' --all --json 核对）")
    if chat.get("closed"):
        raise SwitchError(f"--to-chat 已关闭：{to_chat}（bot={target_bot}）")
    return chat


def build_report(specs, target_bot: str, to_chat: str, dry_run: bool, selected_specs):
    dt_rules = list_dingtalk_rules()
    wos_rules = list_wos_rules()
    automations = list_automations()
    dt_by_id = {r.get("id"): r for r in dt_rules if isinstance(r, dict) and r.get("id")}
    wos_by_id = {r.get("id"): r for r in wos_rules if isinstance(r, dict) and r.get("id")}

    rule_track_map = {}
    for spec in specs:
        for rid in (spec["meta"].get("dingtalkRules") or []):
            rule_track_map[rid] = spec["track"]

    alerts = []
    checks_dt = []
    checks_wos = []
    tracks = []
    old_targets = set()

    for spec in selected_specs:
        meta = spec["meta"]
        track = spec["track"]
        old_target = str(meta.get("targetChat") or "")
        old_targets.add(old_target)
        triage = str(meta.get("currentTriageChat") or "")
        tracks.append(
            {
                "track": track,
                "specPath": str(spec["path"]),
                "oldTargetChat": old_target,
                "newTargetChat": to_chat,
                "currentTriageChat": triage,
                "changed": old_target != to_chat,
                "verified": False,
            }
        )

        our_dt_ids = []
        for rid in (meta.get("dingtalkRules") or []):
            our_dt_ids.append(rid)
            rule = dt_by_id.get(rid)
            if rule is None:
                alerts.append({"kind": "rule_missing", "blocking": False, "ruleType": "dingtalk", "ruleId": rid, "track": track})
                checks_dt.append({"id": rid, "track": track, "targetChatId": None, "expected": triage, "match": False})
                continue
            actual = str(rule.get("targetChatId") or "")
            match = actual == triage
            checks_dt.append(
                {"id": rid, "track": track, "targetChatId": actual, "expected": triage, "match": match, "bot": rule.get("bot")}
            )
            if not match:
                points_to_project = actual in {old_target, to_chat}
                alerts.append(
                    {
                        "kind": "rule_target_drift",
                        "blocking": True,
                        "ruleType": "dingtalk",
                        "ruleId": rid,
                        "track": track,
                        "expected": triage,
                        "actual": actual,
                        "pointsToProjectBotChat": points_to_project,
                        "message": "监听规则必须指向分诊官 currentTriageChat，严禁指向项目 Bot Chat；请人工修正后再切换 targetChat",
                    }
                )

        for rid in (meta.get("wosRules") or []):
            rule = wos_by_id.get(rid)
            if rule is None:
                alerts.append({"kind": "rule_missing", "blocking": False, "ruleType": "wos", "ruleId": rid, "track": track})
                checks_wos.append({"id": rid, "track": track, "targetChat": None, "expected": triage, "match": False})
                continue
            actual = str(rule.get("targetChat") or "")
            match = actual == triage
            checks_wos.append(
                {"id": rid, "track": track, "targetChat": actual, "expected": triage, "match": match, "bot": rule.get("bot")}
            )
            if not match:
                points_to_project = actual in {old_target, to_chat}
                alerts.append(
                    {
                        "kind": "rule_target_drift",
                        "blocking": True,
                        "ruleType": "wos",
                        "ruleId": rid,
                        "track": track,
                        "expected": triage,
                        "actual": actual,
                        "pointsToProjectBotChat": points_to_project,
                        "message": "WOS 监听规则必须指向分诊官 currentTriageChat，严禁指向项目 Bot Chat；请人工修正后再切换 targetChat",
                    }
                )

        our_rule_ids = set(our_dt_ids)
        for rid in our_dt_ids:
            rule = dt_by_id.get(rid)
            if rule is None:
                continue
            targets = set(rule.get("targets") or [])
            if not targets:
                continue
            our_priority = rule.get("priority") or 0
            for other in dt_rules:
                if not isinstance(other, dict) or other.get("id") in our_rule_ids or not other.get("enabled"):
                    continue
                if not (set(other.get("targets") or []) & targets):
                    continue
                other_priority = other.get("priority") or 0
                if other.get("exclusive") and other_priority >= our_priority:
                    alerts.append(
                        {
                            "kind": "same_group_overlap",
                            "blocking": False,
                            "track": track,
                            "ruleId": rid,
                            "otherRuleId": other.get("id"),
                            "otherTrack": rule_track_map.get(other.get("id"), ""),
                            "otherPriority": other_priority,
                            "otherExclusive": True,
                            "message": "同群其他轨道存在更高/同级 exclusive 规则，可能截走本轨道消息",
                        }
                    )

    direct_dt = [
        {"id": r.get("id"), "name": r.get("name"), "priority": r.get("priority") or 0, "exclusive": bool(r.get("exclusive"))}
        for r in dt_rules
        if isinstance(r, dict) and r.get("bot") == target_bot and r.get("targetChatId") in old_targets and r.get("targetChatId")
    ]
    direct_wos = [
        {"id": r.get("id"), "name": r.get("name")}
        for r in wos_rules
        if isinstance(r, dict) and r.get("bot") == target_bot and r.get("targetChat") in old_targets and r.get("targetChat")
    ]
    bound_automations = []
    for a in automations:
        if not isinstance(a, dict):
            continue
        chat_id = ((a.get("bot") or {}).get("chat") or {}).get("sessionId")
        if chat_id and chat_id in old_targets:
            bound_automations.append({"id": a.get("id"), "name": a.get("name"), "enabled": a.get("enabled"), "chat": chat_id})

    return {
        "tracks": tracks,
        "alerts": alerts,
        "checks": {"dingtalkRules": checks_dt, "wosRules": checks_wos},
        "projectBotBindings": {
            "targetBot": target_bot,
            "oldTargetChats": sorted(t for t in old_targets if t),
            "directDingtalkRules": direct_dt,
            "directWosRules": direct_wos,
            "automations": bound_automations,
        },
    }


def build_parser():
    parser = argparse.ArgumentParser(description="项目 Bot 换壳：切分诊轨道 targetChat（不动监听规则目标）。")
    parser.add_argument("--track", help="只处理指定 track 名的轨道")
    parser.add_argument("--target-bot", default="", help="按目标项目 Bot 反查受影响轨道（需配合 --from-chat）")
    parser.add_argument("--from-chat", default="", help="旧项目 Bot Chat ID（按 targetBot + targetChat==from-chat 反查轨道）")
    parser.add_argument("--to-chat", required=True, help="新的项目 Bot Chat ID（必须属于 targetBot 且未关闭）")
    parser.add_argument("--dry-run", action="store_true", help="只输出检查报告，不写盘")
    parser.add_argument("--allow-closed", action="store_true", help="允许切换 status != active 的轨道（默认拒绝）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认即 JSON，保留参数兼容）")
    return parser


def run(args):
    specs = load_specs()
    selected = select_specs(specs, args)
    if not selected:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dryRun": bool(args.dry_run),
                    "selector": {"track": args.track or "", "targetBot": args.target_bot, "fromChat": args.from_chat},
                    "toChat": args.to_chat,
                    "tracks": [],
                    "alerts": [],
                    "checks": {"dingtalkRules": [], "wosRules": []},
                    "projectBotBindings": {},
                    "note": "no matching track",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    closed_tracks = [
        {
            "track": s["track"],
            "status": s["meta"].get("status"),
            "mergedIntoTrack": s["meta"].get("mergedIntoTrack"),
        }
        for s in selected
        if s["meta"].get("status") != "active"
    ]
    if closed_tracks and not args.allow_closed:
        detail = "；".join(
            f"{c['track']}(status={c['status']}"
            + (f", 已并入 {c['mergedIntoTrack']}" if c["mergedIntoTrack"] else "")
            + ")"
            for c in closed_tracks
        )
        raise SwitchError(f"目标轨道非 active，默认拒绝切换：{detail}；如确需切换请加 --allow-closed")

    target_bots = {str(s["meta"].get("targetBot") or "") for s in selected}
    if len(target_bots) != 1 or "" in target_bots:
        raise SwitchError(f"受影响轨道的 targetBot 不一致或缺失：{sorted(target_bots)}")
    target_bot = target_bots.pop()
    if args.target_bot and args.target_bot != target_bot:
        raise SwitchError(f"--target-bot={args.target_bot} 与轨道 targetBot={target_bot} 不一致")

    validate_to_chat(target_bot, args.to_chat)

    if args.track and args.from_chat:
        mismatched = [s["track"] for s in selected if s["meta"].get("targetChat") != args.from_chat]
        if mismatched:
            raise SwitchError(f"--from-chat={args.from_chat} 与轨道当前 targetChat 不一致：{mismatched}")

    report = build_report(specs, target_bot, args.to_chat, args.dry_run, selected)
    blocking = [a for a in report["alerts"] if a.get("blocking")]
    result = {
        "ok": not blocking,
        "dryRun": bool(args.dry_run),
        "selector": {"track": args.track or "", "targetBot": args.target_bot or target_bot, "fromChat": args.from_chat or ""},
        "targetBot": target_bot,
        "toChat": args.to_chat,
        **report,
    }
    if closed_tracks:
        result["closedTracks"] = closed_tracks
        result["warnings"] = [
            "已按 --allow-closed 切换非 active 轨道：" + "、".join(c["track"] for c in closed_tracks)
        ]
    if blocking:
        result["note"] = "存在阻断级告警（规则目标漂移），未写入任何 spec"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    for track_entry, spec in zip(report["tracks"], selected):
        if not track_entry["changed"]:
            track_entry["verified"] = True
            continue
        old_target = track_entry["oldTargetChat"]

        def _mutate(latest_meta, _old=old_target):
            latest_meta["targetChat"] = args.to_chat
            prev = list(latest_meta.get("previousTargetChats") or [])
            if _old and _old not in prev:
                prev.append(_old)
            latest_meta["previousTargetChats"] = prev
            latest_meta["lastTargetSwitchedAt"] = now_iso
            return latest_meta

        write_spec_meta_atomic(spec["path"], _mutate)
        fresh_meta, _ = parse_spec(spec["path"])
        if fresh_meta.get("targetChat") != args.to_chat:
            raise SwitchError(f"spec 回读校验失败：{spec['track']} targetChat={fresh_meta.get('targetChat')!r}，期望 {args.to_chat}")
        track_entry["verified"] = True

    result["switchedAt"] = now_iso
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except SwitchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
