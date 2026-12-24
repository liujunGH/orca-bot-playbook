#!/usr/bin/env python3
"""Cross-platform template installer for the Orca Bot Playbook (Windows / macOS / Linux).

Never creates or deletes Bots, never overwrites existing MEMORY.md, locks.md or routing.yaml,
and never touches Orca-managed AGENTS.md, CLAUDE.md or bot.json.
"""

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ROLES = [
    "project-delivery",
    "qa-reviewer",
    "release-manager",
    "planner",
    "daily-assistant",
    "optional-triage",
]
SKILLS = ("multi-agent-mode", "dingtalk-watch")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def copy_tree_clean(src: Path, dst: Path) -> None:
    def ignore(_dir, names):
        return [n for n in names if n in (".DS_Store", "__pycache__")]

    shutil.copytree(src, dst, ignore=ignore)


def install_kimi(kimi_dir: Path) -> None:
    agents_dst = kimi_dir / "agents"
    agents_dst.mkdir(parents=True, exist_ok=True)
    for src in sorted((ROOT_DIR / "kimi" / "agents").glob("*.md")):
        dst = agents_dst / src.name
        if dst.exists():
            shutil.copy2(dst, dst.with_name(f"{dst.name}.bak-{stamp()}"))
        shutil.copy2(src, dst)
        print(f"[kimi] installed agent: {dst}")

    agents_md = kimi_dir / "AGENTS.md"
    if agents_md.exists():
        print(f"[kimi] 已存在 {agents_md}，未覆盖。请参考 {ROOT_DIR / 'kimi' / 'AGENTS.md'} 手动合并「子代理编排」等章节。")
    else:
        shutil.copy2(ROOT_DIR / "kimi" / "AGENTS.md", agents_md)
        print(f"[kimi] installed: {agents_md}")
    print(f"[kimi] 提示：压缩阈值片段请按需手动合并 {ROOT_DIR / 'kimi' / 'config.snippet.toml'} 到 {kimi_dir / 'config.toml'}（本脚本不改 config.toml）。")


def install_skills(skills_dir: Path) -> None:
    skills_dir.mkdir(parents=True, exist_ok=True)
    for name in SKILLS:
        src = ROOT_DIR / "skills" / name
        dst = skills_dir / name
        if dst.is_symlink():
            dst.unlink()
        elif dst.exists():
            dst.rename(dst.with_name(f"{dst.name}.bak-{stamp()}"))
        copy_tree_clean(src, dst)
        print(f"[skills] installed: {dst}")


def find_bot_dir(bots_dir: Path, bot_name: str) -> Path:
    hits = []
    for bj in sorted(bots_dir.glob("*/bot.json")):
        try:
            data = json.loads(bj.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("name") == bot_name:
            hits.append(bj.parent)
    if len(hits) != 1:
        raise RuntimeError(
            f"在 {bots_dir} 下找到 {len(hits)} 个名为 '{bot_name}' 的 Bot。请先在 Orca 中创建该 Bot，并检查 --bot-name 是否与界面名称完全一致。"
        )
    return hits[0]


def render_soul(tpl_path: Path, dst_path: Path, proj: str, backend: str, frontend: str) -> None:
    text = tpl_path.read_text(encoding="utf-8")
    text = (
        text.replace("{{PROJECT_NAME}}", proj)
        .replace("{{BACKEND_REPO}}", backend)
        .replace("{{FRONTEND_REPO}}", frontend)
    )
    if "{{" in text:
        raise RuntimeError(f"仍有未替换占位符，请检查模板: {tpl_path}")
    dst_path.write_text(text, encoding="utf-8")


def apply_role(role: str, bot_name: str, bots_dir: Path, project_name: str | None, backend_repo: str | None, frontend_repo: str | None) -> None:
    tpl_dir = ROOT_DIR / "templates" / role
    if not (tpl_dir / "SOUL.md").is_file():
        raise RuntimeError(f"未知角色模板: {role}")

    target = find_bot_dir(bots_dir, bot_name)
    print(f"[bot] 目标目录: {target} (role={role})")

    ts = stamp()
    soul_dst = target / "SOUL.md"
    if soul_dst.exists():
        shutil.copy2(soul_dst, soul_dst.with_name(f"SOUL.md.bak-{ts}"))
        print(f"[bot] 已备份原 SOUL.md -> SOUL.md.bak-{ts}")

    proj = project_name or bot_name
    backend = backend_repo or "<请填写后端仓库绝对路径>"
    frontend = frontend_repo or "无（纯后端项目，忽略前端只读条目）"
    render_soul(tpl_dir / "SOUL.md", soul_dst, proj, backend, frontend)
    print("[bot] 已写入 SOUL.md")

    mem_dst = target / "MEMORY.md"
    if mem_dst.exists():
        print(f"[bot] 保留已有 MEMORY.md 未覆盖（请确认顶部含无日期「记忆边界」行，可参考 {tpl_dir / 'MEMORY.md'}）。")
    else:
        shutil.copy2(tpl_dir / "MEMORY.md", mem_dst)
        print("[bot] 已写入初始 MEMORY.md")

    if role == "planner":
        mem_dir = target / "memory"
        mem_dir.mkdir(parents=True, exist_ok=True)
        bp_dst = mem_dir / "bot-blueprints.md"
        if bp_dst.exists():
            shutil.copy2(bp_dst, bp_dst.with_name(f"bot-blueprints.md.bak-{ts}"))
        shutil.copy2(ROOT_DIR / "docs" / "blueprint.md", bp_dst)
        print("[bot] 已写入 memory/bot-blueprints.md")

    if role == "project-delivery":
        locks_dst = target / "locks.md"
        locks_tpl = tpl_dir / "locks.example.md"
        if locks_dst.exists():
            print("[bot] 已存在 locks.md，保持原样未覆盖。")
        elif locks_tpl.exists():
            shutil.copy2(locks_tpl, locks_dst)
            print("[bot] 已写入空白 locks.md 资源锁表")

    if role == "optional-triage":
        routing_dst = target / "routing.yaml"
        if routing_dst.exists():
            print("[bot] 已存在 routing.yaml，保持原样未覆盖。")
        else:
            shutil.copy2(tpl_dir / "routing.example.yaml", routing_dst)
            print("[bot] 已写入 routing.yaml 示例模板（含占位身份，请本机填写，切勿外发）。")

    print("完成。重启或新开该 Bot 会话即可按新 SOUL 工作。")


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply Orca Bot Playbook templates (Windows / macOS / Linux).")
    parser.add_argument("--role", choices=ROLES, help="Template role to apply")
    parser.add_argument("--bot-name", help="Exact Bot name as shown in Orca")
    parser.add_argument("--project-name", help="Replace {{PROJECT_NAME}} (defaults to --bot-name)")
    parser.add_argument("--backend-repo", help="Replace {{BACKEND_REPO}} (absolute path)")
    parser.add_argument("--frontend-repo", help="Replace {{FRONTEND_REPO}} (omit for backend-only project)")
    parser.add_argument("--install-kimi", action="store_true", help="Install kimi/agents and global AGENTS.md (if absent)")
    parser.add_argument("--install-skills", action="store_true", help="Install multi-agent-mode and dingtalk-watch skills")
    args = parser.parse_args()

    home = Path.home()
    bots_dir = Path(os.environ.get("ORCA_BOTS_DIR", str(home / ".orca" / "bots")))
    kimi_dir = Path(os.environ.get("KIMI_DIR", str(home / ".kimi-code")))
    skills_dir = Path(os.environ.get("AGENTS_SKILLS_DIR", str(home / ".agents" / "skills")))

    try:
        if args.install_kimi:
            install_kimi(kimi_dir)
        if args.install_skills:
            install_skills(skills_dir)
        if args.role:
            if not args.bot_name:
                parser.error("--role requires --bot-name")
            if not bots_dir.is_dir():
                raise RuntimeError(f"找不到 Orca Bots 目录: {bots_dir}")
            apply_role(args.role, args.bot_name, bots_dir, args.project_name, args.backend_repo, args.frontend_repo)
        elif not (args.install_kimi or args.install_skills):
            parser.print_help()
            return 2
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
