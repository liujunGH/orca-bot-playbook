#!/usr/bin/env python3
"""Minimal CLI wrapper around dingtalk-personal-copilot atomic rule handlers."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta

PLUGIN_ID = "dingtalk-personal-copilot"
def orca_bin() -> str:
    raw = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    found = shutil.which(raw)
    if found:
        return found
    if os.path.isfile(raw):
        return raw
    raise RuntimeError(f"找不到 orca 命令行（尝试值：{raw}）。请确认 Orca CLI 在 PATH 中，或设置 ORCA_CLI_COMMAND 为完整路径。")


def is_batch_path(value: str) -> bool:
    lower = value.lower()
    return lower.endswith(".cmd") or lower.endswith(".bat")


def build_subprocess_invocation(cmd, windows: bool = None, comspec: str = None):
    if windows is None:
        windows = (os.name == "nt")
    if windows and cmd and is_batch_path(cmd[0]):
        comspec = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        line = subprocess.list2cmdline([str(c) for c in cmd])
        return [comspec, "/d", "/s", "/c", line], False
    return list(cmd), False


def subprocess_hidden_kwargs():
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": startupinfo,
    }


def run_orca_json(args):
    cmd = [orca_bin()] + args + ["--json"]
    full_cmd, use_shell = build_subprocess_invocation(cmd)
    p = subprocess.run(full_cmd, capture_output=True, text=True, shell=use_shell, **subprocess_hidden_kwargs())
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        err = (p.stderr or raw or f"exit {p.returncode}").strip()
        raise RuntimeError(err)
    return json.loads(raw)


def resolve_plugin(explicit_key=None):
    key = explicit_key or os.environ.get("DINGTALK_COPILOT_PLUGIN_KEY") or ""
    data = run_orca_json(["plugin", "list"])
    plugins = (data.get("result") or {}).get("plugins") or []
    if key:
        matches = [p for p in plugins if p.get("pluginKey") == key]
    else:
        matches = [
            p for p in plugins
            if (p.get("pluginKey", "").split(".", 1)[-1] == PLUGIN_ID)
            or p.get("name") == PLUGIN_ID
        ]

    if not matches:
        raise RuntimeError(
            f"未在 Orca 找到钉钉监听插件（{PLUGIN_ID}）。请先加载插件：\n"
            f"  git clone -b feat/direct-chat-and-atomic-rules https://github.com/liujunGH/orca-dingtalk-copilot.git\n"
            f"  orca plugin dev load \"$(pwd)/orca-dingtalk-copilot\"   # 按提示加 --approve <fingerprint>"
        )

    dev_matches = [p for p in matches if p.get("isDev")]
    chosen = (dev_matches or matches)[0]
    if not chosen.get("isDev"):
        raise RuntimeError(
            f"当前插件以正式安装方式加载（pluginKey={chosen.get('pluginKey')}），而 Orca CLI 的 "
            f"`plugin dev request` 仅支持开发目录加载（dev load）的插件。\n"
            f"请任选其一：\n"
            f"  1. 用 dev 目录方式加载插件（与官方 README 一致，支持热更新）：\n"
            f"     git clone -b feat/direct-chat-and-atomic-rules https://github.com/liujunGH/orca-dingtalk-copilot.git\n"
            f"     orca plugin dev load \"$PWD/orca-dingtalk-copilot\"   # 按提示加 --approve <fingerprint>\n"
            f"  2. 直接在 Orca 右侧「钉钉个人副驾驶」面板里增删规则（面板调用不受 dev 限制）。\n"
            f"若本机同时存在多个插件实例，可用 --plugin-key 或环境变量 DINGTALK_COPILOT_PLUGIN_KEY 指定。"
        )
    return chosen["pluginKey"]


def call_plugin(plugin_key: str, method: str, data=None):
    cmd = [orca_bin(), "plugin", "dev", "request", plugin_key, method, "--json"]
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


def cmd_list(args):
    key = resolve_plugin(getattr(args, "plugin_key", None))
    res = call_plugin(key, "bridge.listRules")
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_add(args):
    key = resolve_plugin(getattr(args, "plugin_key", None))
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
    res = call_plugin(key, "bridge.upsertRule", payload)
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_remove(args):
    key = resolve_plugin(getattr(args, "plugin_key", None))
    res = call_plugin(key, "bridge.removeRule", {"id": args.id})
    print(json.dumps(res, ensure_ascii=False, indent=2))


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--plugin-key", default=argparse.SUPPRESS, help="Override plugin key (default: auto-detect via orca plugin list; env DINGTALK_COPILOT_PLUGIN_KEY)")
    parser = argparse.ArgumentParser(description="Manage Orca DingTalk real-time watch rules atomically.", parents=[common])
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List all active/saved watch rules", parents=[common])
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="Upsert a watch rule (hot reload, no restart)", parents=[common])
    p_add.add_argument("--id", required=True, help="Rule ID (alphanumeric/_/-, <=64 chars)")
    p_add.add_argument("--name", required=True, help="Human-readable rule name")
    p_add.add_argument("--kind", required=True, choices=["group", "all-group", "direct", "all-direct", "at-me"])
    p_add.add_argument("--targets", default="", help="Comma-separated chat IDs or openDingTalkIds")
    p_add.add_argument("--bot", required=True, help="Target Orca bot name, e.g. my-project-bot")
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
    p_add.add_argument("--no-autostart", action="store_true", help="Do not auto-start listener if stopped")
    p_add.set_defaults(func=cmd_add)

    p_rm = sub.add_parser("remove", help="Remove a watch rule and reclaim unused listener scope", parents=[common])
    p_rm.add_argument("--id", required=True, help="Rule ID to remove")
    p_rm.set_defaults(func=cmd_remove)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
