#!/usr/bin/env python3
"""分诊放行防呆转发脚本：按轨道名实时读取 spec 顶部 JSON 并校验目标会话后发送。

用法：
  route-send.py --track <track> --subject '<主题>' (--body '<正文>' | --body-file <path>)
                [--type handoff|question|status] [--target-key <jsonKey>] [--dry-run] [--json]

规则：
- 每次实时从磁盘读取分诊官 Bot 目录下 `specs/<track>.md`（可用 TRIAGE_BOT_HOME / TRIAGE_SPECS_DIR 覆盖）
  顶部 ```json``` 元数据块，绝不依赖上下文缓存。
- 默认路由到 spec 的 targetBot + targetChat；跨轨道/多版本转发用 --target-key <jsonKey> 读取
  extraTargets[<key>]（禁止手传裸 Chat ID）。
- 轨道 status != active 一律拒绝发送；存在 mergedIntoTrack 时明确提示改用并入后的轨道。
- 发送前调用 `orca bot chats --bot <targetBot> --all --json` 校验 targetChat 属于 targetBot、
  closed == false 且标题不含「【已退役】」/「（归档」/「(归档」，彻底拦截投回退役旧壳。
- --dry-run 完整执行校验并输出路由结果但不实际发送；正式发送调用
  `orca orchestration send --to bot:<targetBot> --chat <targetChat> --type <type> --subject <subject> --body-file <tmpfile> --json`
  并输出含 targetBot/targetChat/chatTitle/messageId 的结构化回执。

退出码：0=成功（含 --dry-run 校验通过）；2=参数/spec/校验/发送失败（拒绝发送）。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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


BOT_NAME = os.environ.get("TRIAGE_BOT_NAME", "消息分诊官")
BOT_HOME = find_bot_home(BOT_NAME)
SPECS_DIR = Path(os.environ["TRIAGE_SPECS_DIR"]) if os.environ.get("TRIAGE_SPECS_DIR") else BOT_HOME / "specs"
ORCA_BIN = orca_bin()

JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)
TRACK_RE = re.compile(r"^[A-Za-z0-9._-]+$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
RETIRED_TITLE_MARKS = ("【已退役】", "（归档", "(归档")


class RouteError(RuntimeError):
    """路由解析、校验或发送失败（拒绝投递）。"""


def run_json(cmd, timeout=60):
    cmd = [orca_bin() if str(c) == ORCA_BIN else c for c in cmd]
    try:
        full_cmd, use_shell = build_subprocess_invocation(cmd)
        p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout, shell=use_shell, **subprocess_hidden_kwargs())
    except Exception as exc:
        raise RouteError(f"命令执行失败: {' '.join(str(c) for c in cmd)}: {exc}") from exc
    raw = (p.stdout or "").strip()
    if p.returncode != 0:
        detail = (p.stderr or raw or "").strip()
        raise RouteError(f"命令失败 ({p.returncode}): {' '.join(str(c) for c in cmd)}: {detail[:500]}")
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise RouteError(f"命令输出不是 JSON: {' '.join(str(c) for c in cmd)}: {raw[:200]}") from exc
    if isinstance(parsed, dict) and parsed.get("ok") is False:
        raise RouteError(f"命令返回 ok=false: {json.dumps(parsed, ensure_ascii=False)[:500]}")
    return parsed


def load_spec(track: str):
    """实时从磁盘读取最新 specs/<track>.md 顶部 JSON 元数据（不缓存）。"""
    if not track or not TRACK_RE.match(track):
        raise RouteError(f"非法轨道名：{track!r}")
    path = SPECS_DIR / f"{track}.md"
    if not path.exists():
        raise RouteError(f"未找到轨道档案：{path}")
    text = path.read_text(encoding="utf-8")
    m = JSON_BLOCK_RE.search(text)
    if not m:
        raise RouteError(f"Spec missing ```json ... ``` metadata block: {path}")
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise RouteError(f"Spec JSON 元数据解析失败: {path}: {exc}") from exc
    return meta, path


def resolve_target(meta: dict, target_key: str):
    """解析 targetBot/targetChat；已关闭或已并轨轨道直接拒绝并指明去向。"""
    track = meta.get("track") or ""
    status = meta.get("status")
    if status != "active":
        merged = meta.get("mergedIntoTrack")
        if merged:
            hint = f"请改用并入后的轨道：route-send.py --track {merged} --subject ... --body ..."
            hint += "（跨轨道副路由按 spec extraTargets 别名加 --target-key <别名>）"
            raise RouteError(f"轨道 {track} 状态为 {status!r}，已并入 {merged}，拒绝投递；{hint}")
        raise RouteError(f"轨道 {track} 状态为 {status!r}（非 active），拒绝投递")

    default_bot = str(meta.get("targetBot") or "").strip()
    if target_key:
        if UUID_RE.match(target_key):
            raise RouteError("--target-key 只接受 spec JSON extraTargets 中的别名，禁止手传裸 Chat ID")
        extra = meta.get("extraTargets")
        if not isinstance(extra, dict) or not extra:
            raise RouteError(f"轨道 {track} 未配置 extraTargets，无法解析 --target-key={target_key!r}（禁止手传裸 Chat ID）")
        if target_key not in extra:
            available = ", ".join(sorted(str(k) for k in extra)) or "无"
            raise RouteError(f"轨道 {track} 的 extraTargets 无别名 {target_key!r}；可用别名：{available}（禁止手传裸 Chat ID）")
        value = extra[target_key]
        if isinstance(value, str):
            target_bot, target_chat = default_bot, value
        elif isinstance(value, dict):
            target_bot = str(value.get("targetBot") or value.get("bot") or default_bot).strip()
            target_chat = str(value.get("targetChat") or value.get("chat") or "").strip()
        else:
            raise RouteError(f"轨道 {track} 的 extraTargets[{target_key!r}] 格式不支持（需 Chat ID 字符串或对象）")
        source = f"extraTargets.{target_key}"
    else:
        target_bot = default_bot
        target_chat = str(meta.get("targetChat") or "").strip()
        source = "targetChat"

    if not target_bot or not target_chat:
        raise RouteError(f"轨道 {track} 缺少 targetBot/targetChat（{source}），拒绝投递")
    for name, value in (("targetBot", target_bot), ("targetChat", target_chat)):
        if "<" in value or ">" in value or any(ch.isspace() for ch in value):
            raise RouteError(f"轨道 {track} 的 {name} 是占位符或非法值：{value!r}，拒绝投递")
    return target_bot, target_chat, source


def list_bot_chats(bot: str):
    res = run_json([ORCA_BIN, "bot", "chats", "--bot", bot, "--all", "--json"])
    return (res.get("result") or {}).get("chats") or []


def validate_target_chat(target_bot: str, target_chat: str):
    """校验 targetChat 确实属于 targetBot、未关闭且标题未带退役/归档标记。"""
    chats = list_bot_chats(target_bot)
    chat = next((c for c in chats if isinstance(c, dict) and c.get("id") == target_chat), None)
    if chat is None:
        raise RouteError(f"目标会话 {target_chat} 不属于 Bot「{target_bot}」（orca bot chats 未找到），拒绝投递")
    title = str(chat.get("title") or "")
    if chat.get("closed"):
        raise RouteError(f"目标会话 {target_chat}（Bot「{target_bot}」）已关闭，拒绝投递：{title}")
    for mark in RETIRED_TITLE_MARKS:
        if mark in title:
            raise RouteError(f"目标会话 {target_chat}（Bot「{target_bot}」）标题含退役/归档标记「{mark}」，拒绝投递：{title}")
    return chat


def send_message(target_bot: str, target_chat: str, msg_type: str, subject: str, body_text: str):
    fd, tmp_path = tempfile.mkstemp(prefix="route-send-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body_text)
        return run_json(
            [
                ORCA_BIN,
                "orchestration",
                "send",
                "--to",
                f"bot:{target_bot}",
                "--chat",
                target_chat,
                "--type",
                msg_type,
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


def extract_message_id(res):
    if not isinstance(res, dict):
        return None
    result = res.get("result") if isinstance(res.get("result"), dict) else res
    if result.get("messageId"):
        return result["messageId"]
    message = result.get("message")
    if isinstance(message, dict) and message.get("id"):
        return message["id"]
    ids = result.get("messageIds")
    if isinstance(ids, list) and ids:
        return ids[0]
    relay = result.get("relay")
    if isinstance(relay, dict) and relay.get("messageId"):
        return relay["messageId"]
    return None


def run(args):
    if args.body_file:
        body_path = Path(args.body_file)
        if not body_path.exists():
            raise RouteError(f"正文文件不存在：{body_path}")
        body_text = body_path.read_text(encoding="utf-8")
    else:
        body_text = args.body or ""
    if not body_text.strip():
        raise RouteError("消息正文为空，拒绝发送")
    subject = (args.subject or "").strip()
    if not subject:
        raise RouteError("--subject 不能为空")

    meta, spec_path = load_spec(args.track)
    target_bot, target_chat, target_source = resolve_target(meta, args.target_key)
    chat = validate_target_chat(target_bot, target_chat)

    receipt = {
        "ok": True,
        "dryRun": bool(args.dry_run),
        "track": meta.get("track") or args.track,
        "targetKey": args.target_key or "",
        "targetSource": target_source,
        "targetBot": target_bot,
        "targetChat": target_chat,
        "chatTitle": str(chat.get("title") or ""),
        "type": args.type,
        "subject": subject,
        "messageId": None,
        "specPath": str(spec_path),
    }
    if not args.dry_run:
        res = send_message(target_bot, target_chat, args.type, subject, body_text)
        receipt["messageId"] = extract_message_id(res)
        if receipt["messageId"] is None:
            result = res.get("result") if isinstance(res, dict) else None
            receipt["duplicate"] = bool(isinstance(result, dict) and result.get("duplicate"))
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="分诊放行防呆转发：按轨道名现读 spec 并校验目标会话后发送。")
    parser.add_argument("--track", required=True, help="轨道名（对应 specs/<track>.md）")
    parser.add_argument("--subject", required=True, help="消息主题")
    body_group = parser.add_mutually_exclusive_group(required=True)
    body_group.add_argument("--body", help="消息正文")
    body_group.add_argument("--body-file", help="从文件读取消息正文")
    parser.add_argument("--type", choices=["handoff", "question", "status"], default="handoff", help="消息类型（默认 handoff）")
    parser.add_argument("--target-key", default="", help="按 spec JSON extraTargets 中的别名选择副路由（禁止手传裸 Chat ID）")
    parser.add_argument("--dry-run", action="store_true", help="只做实时校验并输出路由结果，不实际发送")
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认即 JSON，保留参数兼容）")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except RouteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
