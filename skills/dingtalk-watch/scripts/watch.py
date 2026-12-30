#!/usr/bin/env python3
"""Minimal CLI wrapper around local.dingtalk-copilot-direct atomic rule handlers."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

MAX_RULES = 200
MIN_STRUCTURED_EXCLUDE_PATTERN_CHARS = 16
REGEX_LITERAL_RE = re.compile(r"^/([\s\S]+)/([a-z]*)$")
CURRENT_PLUGIN_KEY = ""


def is_batch_path(value: str) -> bool:
    lower = value.lower()
    return lower.endswith(".cmd") or lower.endswith(".bat")


def build_subprocess_invocation(cmd, windows: bool = None, comspec: str = None):
    if windows is None:
        windows = (os.name == "nt")
    if windows and cmd and is_batch_path(str(cmd[0])):
        comspec = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        line = subprocess.list2cmdline([str(c) for c in cmd])
        return [comspec, "/d", "/s", "/c", line], False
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
    found = shutil.which(raw)
    if found:
        return found
    if os.path.isfile(raw):
        return raw
    raise RuntimeError(f"找不到 orca 命令行（尝试值：{raw}）。请确认 Orca CLI 在 PATH 中，或设置 ORCA_CLI_COMMAND 为完整路径。")


def run_orca_json(args):
    cmd = [orca_bin()] + list(args) + ["--json"]
    full_cmd, use_shell = build_subprocess_invocation(cmd)
    p = subprocess.run(full_cmd, capture_output=True, text=True, shell=use_shell, **subprocess_hidden_kwargs())
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        raise RuntimeError((p.stderr or raw or f"exit {p.returncode}").strip())
    return json.loads(raw)


def resolve_plugin_key(explicit_key: str = None) -> str:
    key = explicit_key or os.environ.get("DINGTALK_COPILOT_PLUGIN_KEY") or ""
    data = run_orca_json(["plugin", "list"])
    plugins = (data.get("result") or {}).get("plugins") or []
    if key:
        matches = [p for p in plugins if p.get("pluginKey") == key]
    else:
        candidates = [
            p for p in plugins
            if (p.get("pluginKey", "").split(".", 1)[-1] in ("dingtalk-copilot-direct", "dingtalk-personal-copilot"))
        ]
        preferred = [p for p in candidates if p.get("pluginKey", "").endswith(".dingtalk-copilot-direct") or p.get("pluginKey") == "local.dingtalk-copilot-direct"]
        matches = preferred or candidates
    if not matches:
        raise RuntimeError(
            "未在 Orca 找到钉钉监听插件（dingtalk-copilot-direct）。请先安装并加载插件：\n"
            "  git clone -b custom/direct-copilot https://github.com/liujunGH/orca-dingtalk-copilot.git\n"
            "  orca plugin dev load \"$(pwd)/orca-dingtalk-copilot\"   # 按提示加 --approve <fingerprint>"
        )
    dev_matches = [p for p in matches if p.get("isDev")]
    chosen = (dev_matches or matches)[0]
    if not chosen.get("isDev"):
        raise RuntimeError(
            f"当前插件以正式安装方式加载（pluginKey={chosen.get('pluginKey')}），而 Orca CLI 的 "
            "`plugin dev request` 仅支持开发目录加载（dev load）的插件。\n"
            "请任选其一：\n"
            "  1. 用 dev 目录方式加载插件（支持 watch.py 命令行管理）：\n"
            "     git clone -b custom/direct-copilot https://github.com/liujunGH/orca-dingtalk-copilot.git\n"
            "     orca plugin dev load \"$PWD/orca-dingtalk-copilot\"   # 按提示加 --approve <fingerprint>\n"
            "  2. 直接在 Orca 的「钉钉个人副驾驶（直达定制版）」面板里增删规则（面板不受 dev 限制）。\n"
            "若同时存在多个插件实例，可用 --plugin-key 或环境变量 DINGTALK_COPILOT_PLUGIN_KEY 指定。"
        )
    return chosen["pluginKey"]


def _regex_source(pattern: str) -> str:
    match = REGEX_LITERAL_RE.match(pattern.strip())
    return match.group(1) if match else pattern.strip()


def _split_top_level_alternation(source: str):
    branches = []
    current = []
    escaped = False
    in_class = False
    depth = 0
    for ch in source:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\":
            current.append(ch)
            escaped = True
            continue
        if in_class:
            current.append(ch)
            if ch == "]":
                in_class = False
            continue
        if ch == "[":
            in_class = True
            current.append(ch)
            continue
        if ch == "(":
            depth += 1
            current.append(ch)
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            current.append(ch)
            continue
        if ch == "|" and depth == 0:
            branches.append("".join(current))
            current = []
            continue
        current.append(ch)
    branches.append("".join(current))
    return branches


def _literal_segments(source: str):
    cleaned = re.sub(r"\[(?:\\.|[^\]\\])*\]", " ", source)
    cleaned = re.sub(r"\\[sSdDwWbB]", " ", cleaned)
    cleaned = re.sub(r"\\[nrt]", " ", cleaned)
    cleaned = re.sub(r"\\(.)", r"\1", cleaned)
    cleaned = re.sub(r"\{[^}]*\}", " ", cleaned)
    return re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]+", cleaned)


def validate_exclude_pattern(pattern: str, force: bool = False) -> str:
    pattern = (pattern or "").strip()
    if not pattern:
        return "排除正则不能为空"
    if force:
        return ""
    if len(pattern) < MIN_STRUCTURED_EXCLUDE_PATTERN_CHARS:
        return (
            f"排除正则过短（当前 {len(pattern)} 字，至少 {MIN_STRUCTURED_EXCLUDE_PATTERN_CHARS} 字）："
            "请写多段结构特征 AND 组合（如 卡片头[\\s\\S]{0,80}固定标题[\\s\\S]{0,120}成功），"
            "避免单一短词或人名误伤正常消息；确需覆盖请显式加 --force"
        )
    source = _regex_source(pattern)
    segments = _literal_segments(source)
    if not segments:
        return (
            "排除正则缺少具体字面特征（不能只由通配符或字符类组成），"
            "请写多段结构特征 AND 组合；确需覆盖请显式加 --force"
        )
    branches = _split_top_level_alternation(source)
    if len(branches) >= 2:
        plain = [branch.strip().lstrip("^").rstrip("$") for branch in branches]
        if all(re.fullmatch(r"[A-Za-z0-9_\u4e00-\u9fff]+", branch) and len(branch) <= 8 for branch in plain):
            return (
                "排除正则不能只是若干短关键词或人名的或（|）组合，"
                "请写多段结构特征 AND 组合；确需覆盖请显式加 --force"
            )
    has_chain = bool(re.search(r"\[\\s\\S\]|\.\*|\.\+|\.\{0,\d+\}|\\s[*+{]?|\\S[*+{]|\\d[*+{]", source))
    if len(segments) == 1 and not source.startswith("^") and re.search(r"(?:\[\\s\\S\]|\.)[*+{]", source):
        return (
            "排除正则过宽（单个短特征被通配符包裹），请至少组合两段具体特征；确需覆盖请显式加 --force"
        )
    if len(segments) < 2:
        return (
            "排除正则缺少多段结构特征（至少 2 段具体字面特征，并用 [\\s\\S]、.*、.+ 等串联分隔符连接）："
            "请写多段结构特征 AND 组合；确需覆盖请显式加 --force"
        )
    if not has_chain and all(re.fullmatch(r"[\u4e00-\u9fff]{1,3}", segment) for segment in segments):
        return (
            "排除正则疑似纯人名或短关键词罗列，"
            "请写多段结构特征 AND 组合；确需覆盖请显式加 --force"
        )
    return ""


def call_plugin(method: str, data=None):
    cmd = [orca_bin(), "plugin", "dev", "request", CURRENT_PLUGIN_KEY, method, "--json"]
    if data is not None:
        cmd.extend(["--data", json.dumps(data, ensure_ascii=False)])
    full_cmd, use_shell = build_subprocess_invocation(cmd)
    p = subprocess.run(full_cmd, capture_output=True, text=True, shell=use_shell, **subprocess_hidden_kwargs())
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        err = (p.stderr or raw or f"exit {p.returncode}").strip()
        print(err, file=sys.stderr)
        sys.exit(p.returncode)
    try:
        parsed = json.loads(raw)
    except Exception:
        print(raw)
        return None
    if not parsed.get("ok"):
        print(json.dumps(parsed, ensure_ascii=False, indent=2), file=sys.stderr)
        sys.exit(1)
    return parsed.get("result", {}).get("result")


def cmd_list(_args):
    res = call_plugin("bridge.listRules")
    rules = res.get("rules") if isinstance(res, dict) else []
    if not isinstance(rules, list):
        rules = []
    temporary = sum(
        1 for rule in rules
        if isinstance(rule, dict) and str(rule.get("expiresAt") or "").strip()
    )
    output = dict(res) if isinstance(res, dict) else {"rules": rules}
    output["summary"] = {
        "total": len(rules),
        "permanent": len(rules) - temporary,
        "temporary": temporary,
        "maxRules": MAX_RULES,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


def cmd_filtered(_args):
    res = call_plugin("bridge.listFiltered")
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_replay(args):
    if args.all and args.message_ids:
        print("--all 不能与 messageId 同时使用", file=sys.stderr)
        sys.exit(2)
    if not args.all and not args.message_ids:
        print("请指定至少一个 messageId，或使用 --all", file=sys.stderr)
        sys.exit(2)
    payload = {"all": True} if args.all else {"messageIds": args.message_ids}
    if args.force:
        payload["force"] = True
    res = call_plugin("bridge.replayFiltered", payload)
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_exclude(args):
    rule_id = (getattr(args, "rule_id", None) or getattr(args, "rule_id_opt", "") or "").strip()
    if not rule_id:
        print("请指定规则 ID（位置参数或 --id）", file=sys.stderr)
        sys.exit(2)
    res = call_plugin("bridge.listRules")
    rules = res.get("rules") if isinstance(res, dict) else []
    if not isinstance(rules, list):
        rules = []
    rule = next((item for item in rules if isinstance(item, dict) and item.get("id") == rule_id), None)
    if rule is None:
        print(f"规则不存在：{rule_id}", file=sys.stderr)
        sys.exit(1)
    pattern = ((getattr(args, "pattern", None) or getattr(args, "pattern_opt", "") or "")).strip()
    if not pattern:
        print("排除正则不能为空", file=sys.stderr)
        sys.exit(2)
    if args.exclude_cmd == "add":
        validation_error = validate_exclude_pattern(pattern, bool(getattr(args, "force", False)))
        if validation_error:
            print(validation_error, file=sys.stderr)
            sys.exit(2)
    existing = rule.get("excludePatterns")
    patterns = [item.strip() for item in existing if isinstance(item, str) and item.strip()] if isinstance(existing, list) else []
    if args.exclude_cmd == "add":
        if pattern not in patterns:
            patterns.append(pattern)
    else:
        patterns = [item for item in patterns if item != pattern]
    rule_payload = {key: value for key, value in rule.items() if key != "listenerStatus"}
    rule_payload["excludePatterns"] = patterns
    payload = {"rule": rule_payload, "autoStart": False}
    call_plugin("bridge.upsertRule", payload)
    output = {
        "ok": True,
        "action": args.exclude_cmd,
        "ruleId": rule_id,
        "excludePatterns": patterns,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


def cmd_add(args):
    expires_at = args.expires_at or ""
    if not expires_at and args.ttl_hours and args.ttl_hours > 0:
        expires_at = (datetime.now().astimezone() + timedelta(hours=args.ttl_hours)).isoformat(timespec="seconds")

    targets = [t.strip() for t in (args.targets or "").split(",") if t.strip()]
    rule = {
        "id": args.id,
        "name": args.name,
        "enabled": not args.disabled,
        "kind": args.kind,
        "targets": targets,
        "bot": args.bot,
        "prefix": args.pattern,
        "allowedSenders": args.senders or "",
        "mode": args.mode,
        "sessionMode": args.session_mode,
        "matchMode": args.match_mode,
        "replyPrompt": args.reply_prompt or "",
        "targetChatId": args.target_chat or "",
        "expiresAt": expires_at,
        "priority": args.priority,
        "exclusive": args.exclusive,
    }
    labels = {}
    for item in args.label or []:
        if "=" in item:
            k, v = item.split("=", 1)
            if k.strip() and v.strip():
                labels[k.strip()] = v.strip()

    payload = {"rule": rule, "autoStart": not args.no_autostart}
    if labels:
        payload["labels"] = labels
    res = call_plugin("bridge.upsertRule", payload)
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_patch(args):
    res = call_plugin("bridge.listRules")
    rules = res.get("rules") if isinstance(res, dict) else []
    rule = next((item for item in rules if isinstance(item, dict) and item.get("id") == args.id), None)
    if rule is None:
        print(f"规则不存在：{args.id}（patch 仅修改已存在规则，新增请用 add）", file=sys.stderr)
        sys.exit(1)
    rule_payload = {k: v for k, v in rule.items() if k != "listenerStatus"}
    if args.pattern:
        rule_payload["prefix"] = args.pattern
    if args.match_mode:
        rule_payload["matchMode"] = args.match_mode
    if args.append_targets:
        existing_targets = list(rule_payload.get("targets") or [])
        for t in args.append_targets.split(","):
            t = t.strip()
            if t and t not in existing_targets:
                existing_targets.append(t)
        rule_payload["targets"] = existing_targets
    if args.targets is not None and args.targets != "":
        rule_payload["targets"] = [t.strip() for t in args.targets.split(",") if t.strip()]
    if args.ttl_hours is not None and args.ttl_hours > 0:
        rule_payload["expiresAt"] = (datetime.now().astimezone() + timedelta(hours=args.ttl_hours)).isoformat(timespec="seconds")
    if args.priority is not None:
        rule_payload["priority"] = args.priority
    if args.exclusive is not None:
        rule_payload["exclusive"] = args.exclusive
    payload = {"rule": rule_payload, "autoStart": not args.no_autostart}
    out = call_plugin("bridge.upsertRule", payload)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_remove(args):
    res = call_plugin("bridge.removeRule", {"id": args.id})
    print(json.dumps(res, ensure_ascii=False, indent=2))


def main():
    global CURRENT_PLUGIN_KEY
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--plugin-key", default=argparse.SUPPRESS, help="Override plugin key (default: auto-detect; env DINGTALK_COPILOT_PLUGIN_KEY)")
    parser = argparse.ArgumentParser(description="Manage Orca DingTalk real-time watch rules atomically.", parents=[common])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List all active/saved watch rules", parents=[common])
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="Upsert a watch rule (hot reload, no restart)", parents=[common])
    p_add.add_argument("--id", required=True, help="Rule ID (alphanumeric/_/-, <=64 chars)")
    p_add.add_argument("--name", required=True, help="Human-readable rule name")
    p_add.add_argument("--kind", required=True, choices=["group", "all-group", "direct", "all-direct", "at-me"])
    p_add.add_argument("--targets", default="", help="Comma-separated chat IDs or openDingTalkIds")
    p_add.add_argument("--bot", required=True, help="Target Orca bot name, e.g. my-project-bot / 消息分诊官")
    p_add.add_argument("--target-chat", default="", help="Target Orca chat ID for direct delivery (exec mode only)")
    p_add.add_argument("--pattern", default=".+", help="Trigger keywords or regex")
    p_add.add_argument("--match-mode", default="regex", choices=["contains", "prefix", "regex"])
    p_add.add_argument("--senders", default="", help="Comma-separated allowed sender openDingTalkIds")
    p_add.add_argument("--mode", default="exec", choices=["exec", "review", "auto"])
    p_add.add_argument("--session-mode", default="continuous", choices=["continuous", "topic", "single"])
    p_add.add_argument("--reply-prompt", default="", help="Extra prompt note attached to delivered events")
    p_add.add_argument("--ttl-hours", type=float, default=48.0, help="Auto-expire hours (0 = no expiry; default 48h)")
    p_add.add_argument("--expires-at", default="", help="Explicit ISO-8601 expiry timestamp (overrides --ttl-hours)")
    p_add.add_argument("--label", action="append", help="Optional display label key=value (repeatable)")
    p_add.add_argument("--disabled", action="store_true", help="Create rule disabled")
    p_add.add_argument("--priority", type=int, default=0, help="Rule priority for exclusive winner selection (default: 0)")
    p_add.add_argument("--exclusive", dest="exclusive", action="store_true", default=False, help="Exclusive mode: highest-priority exclusive match wins and skips other matched rules (default: false)")
    p_add.add_argument("--no-exclusive", dest="exclusive", action="store_false", help="Explicitly disable exclusive mode")
    p_add.add_argument("--no-autostart", action="store_true", help="Do not auto-start listener if stopped")
    p_add.set_defaults(func=cmd_add)

    p_patch = sub.add_parser("patch", help="Partially update an existing rule without wiping unspecified fields (safe for scope merge)", parents=[common])
    p_patch.add_argument("--id", required=True, help="Existing rule ID to patch in place")
    p_patch.add_argument("--pattern", default="", help="New trigger regex/pattern (keeps old pattern when omitted)")
    p_patch.add_argument("--match-mode", default="", choices=["", "contains", "prefix", "regex"], help="Optional new match mode")
    p_patch.add_argument("--append-targets", default="", help="Comma-separated targets to append to existing targets (deduped, never wipes existing)")
    p_patch.add_argument("--targets", default=None, help="Full replacement targets (explicit overwrite only)")
    p_patch.add_argument("--ttl-hours", type=float, default=None, help="Optional new TTL in hours from now")
    p_patch.add_argument("--priority", type=int, default=None, help="Optional new priority (keeps existing when omitted)")
    p_patch.add_argument("--exclusive", dest="exclusive", action="store_true", default=None, help="Turn exclusive mode on (keeps existing when omitted)")
    p_patch.add_argument("--no-exclusive", dest="exclusive", action="store_false", help="Turn exclusive mode off (keeps existing when omitted)")
    p_patch.add_argument("--no-autostart", action="store_true", help="Do not auto-start listener if stopped")
    p_patch.set_defaults(func=cmd_patch)

    p_rm = sub.add_parser("remove", help="Remove a watch rule and reclaim unused listener scope", parents=[common])
    p_rm.add_argument("--id", required=True, help="Rule ID to remove")
    p_rm.set_defaults(func=cmd_remove)

    p_filtered = sub.add_parser("filtered", help="List recent locally filtered messages", parents=[common])
    p_filtered.set_defaults(func=cmd_filtered)

    p_replay = sub.add_parser("replay", help="Replay filtered messages to their current rule target chats", parents=[common])
    p_replay.add_argument("message_ids", nargs="*", help="Filtered message IDs to replay")
    p_replay.add_argument("--all", action="store_true", help="Replay all not-yet-replayed filtered records")
    p_replay.add_argument("--force", action="store_true", help="Replay even if the record was already replayed")
    p_replay.set_defaults(func=cmd_replay)

    p_exclude = sub.add_parser("exclude", help="Add or remove a rule excludePatterns regex", parents=[common])
    exclude_sub = p_exclude.add_subparsers(dest="exclude_cmd", required=True)
    p_exclude_add = exclude_sub.add_parser("add", help="Append a multi-feature regex to a rule excludePatterns (deduped)")
    p_exclude_add.add_argument("rule_id", nargs="?", help="Rule ID")
    p_exclude_add.add_argument("pattern", nargs="?", help="Multi-feature regex (at least 16 chars and 2 literal segments)")
    p_exclude_add.add_argument("--id", dest="rule_id_opt", default="", help="Rule ID (alias for positional)")
    p_exclude_add.add_argument("--pattern", dest="pattern_opt", default="", help="Multi-feature regex (alias for positional)")
    p_exclude_add.add_argument("--force", action="store_true", help="Explicitly bypass the broad-pattern guard (plugin validation still applies)")
    p_exclude_add.set_defaults(func=cmd_exclude)
    p_exclude_remove = exclude_sub.add_parser("remove", help="Remove a regex from a rule excludePatterns")
    p_exclude_remove.add_argument("rule_id", nargs="?", help="Rule ID")
    p_exclude_remove.add_argument("pattern", nargs="?", help="Regex to remove")
    p_exclude_remove.add_argument("--id", dest="rule_id_opt", default="", help="Rule ID (alias for positional)")
    p_exclude_remove.add_argument("--pattern", dest="pattern_opt", default="", help="Regex to remove (alias for positional)")
    p_exclude_remove.set_defaults(func=cmd_exclude)

    args = parser.parse_args()
    try:
        CURRENT_PLUGIN_KEY = resolve_plugin_key(getattr(args, "plugin_key", None))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()
