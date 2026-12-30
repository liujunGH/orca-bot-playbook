#!/usr/bin/env python3
"""Cross-platform template installer for the Orca Bot Playbook (Windows / macOS / Linux).

Never creates or deletes Bots, never overwrites existing MEMORY.md, sop.md or locks.md, and never touches specs/*.md,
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
    "message-triage",
]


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
    for src in sorted(p for p in (ROOT_DIR / "skills").iterdir() if p.is_dir()):
        dst = skills_dir / src.name
        if dst.is_symlink():
            dst.unlink()
        elif dst.exists():
            dst.rename(dst.with_name(f"{dst.name}.bak-{stamp()}"))
        copy_tree_clean(src, dst)
        print(f"[skills] installed: {dst}")


def install_guides(guides_dir: Path) -> None:
    guides_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted((ROOT_DIR / "guides").glob("*.md")):
        dst = guides_dir / src.name
        if dst.exists():
            shutil.copy2(dst, dst.with_name(f"{dst.name}.bak-{stamp()}"))
        shutil.copy2(src, dst)
        print(f"[guides] installed: {dst}")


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


def render_template(src_path: Path, dst_path: Path, proj: str, backend: str, frontend: str) -> None:
    text = src_path.read_text(encoding="utf-8")
    text = (
        text.replace("{{PROJECT_NAME}}", proj)
        .replace("{{BACKEND_REPO}}", backend)
        .replace("{{FRONTEND_REPO}}", frontend)
    )
    if "{{" in text:
        raise RuntimeError(f"仍有未替换占位符，请检查模板: {src_path}")
    dst_path.write_text(text, encoding="utf-8")


def apply_role(role: str, bot_name: str, bots_dir: Path, project_name: str | None, backend_repo: str | None, frontend_repo: str | None) -> None:
    tpl_dir = ROOT_DIR / "templates" / role
    if not (tpl_dir / "SOUL.md").is_file():
        raise RuntimeError(f"未知角色模板: {role}")

    target = find_bot_dir(bots_dir, bot_name)
    print(f"[bot] 目标目录: {target} (role={role})")

    ts = stamp()
    proj = project_name or bot_name
    backend = backend_repo or "<请填写后端仓库绝对路径>"
    frontend = frontend_repo or "无（纯后端项目，忽略前端只读条目）"

    soul_dst = target / "SOUL.md"
    if soul_dst.exists():
        shutil.copy2(soul_dst, soul_dst.with_name(f"SOUL.md.bak-{ts}"))
        print(f"[bot] 已备份原 SOUL.md -> SOUL.md.bak-{ts}")
    render_template(tpl_dir / "SOUL.md", soul_dst, proj, backend, frontend)
    print("[bot] 已写入 SOUL.md")

    mem_dst = target / "MEMORY.md"
    if mem_dst.exists():
        print(f"[bot] 保留已有 MEMORY.md 未覆盖（建议核对顶部是否为新版「默认不记」边界，参考 {tpl_dir / 'MEMORY.md'}）。")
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
        sop_dst = target / "sop.md"
        if sop_dst.exists():
            print("[bot] 已存在独享 sop.md，保持原样未覆盖。")
        else:
            render_template(tpl_dir / "sop.example.md", sop_dst, proj, backend, frontend)
            print("[bot] 已写入独享 sop.md 骨架（请自行补充项目分支映射/授权群规则，勿外发真实群 ID）")

        locks_dst = target / "locks.md"
        locks_tpl = tpl_dir / "locks.example.md"
        if locks_dst.exists():
            print("[bot] 已存在 locks.md，保持原样未覆盖。")
        elif locks_tpl.exists():
            shutil.copy2(locks_tpl, locks_dst)
            print("[bot] 已写入空白 locks.md 资源锁表")

    if role == "message-triage":
        sop_dst = target / "sop.md"
        if sop_dst.exists():
            print("[bot] 已存在消息分诊官独享 sop.md，保持原样未覆盖。")
        else:
            shutil.copy2(tpl_dir / "sop.md", sop_dst)
            print("[bot] 已写入消息分诊官低频细则 sop.md")

        rot_tpl = tpl_dir / "skills/rotate-triage/rotate.py"
        rot_dst = target / "skills/rotate-triage/rotate.py"
        rot_dst.parent.mkdir(parents=True, exist_ok=True)
        if rot_dst.exists():
            shutil.copy2(rot_dst, rot_dst.with_name(f"rotate.py.bak-{ts}"))
        shutil.copy2(rot_tpl, rot_dst)
        rot_dst.chmod(0o755)
        print(f"[bot] 已安装换壳脚本 skills/rotate-triage/rotate.py -> {rot_dst}")

        (target / "specs").mkdir(parents=True, exist_ok=True)
        ex_dst = target / "specs.example.md"
        if not ex_dst.exists():
            shutil.copy2(tpl_dir / "specs.example.md", ex_dst)
            print(f"[bot] 已写入轨道档案骨架示例 {ex_dst}（参考后可自建 specs/<track>.md）")

    print("完成。重启或新开该 Bot 会话即可按新 SOUL 工作。")


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply Orca Bot Playbook templates (Windows / macOS / Linux).")
    parser.add_argument("--role", choices=ROLES, help="Template role to apply")
    parser.add_argument("--bot-name", help="Exact Bot name as shown in Orca")
    parser.add_argument("--project-name", help="Replace {{PROJECT_NAME}} (defaults to --bot-name)")
    parser.add_argument("--backend-repo", help="Replace {{BACKEND_REPO}} (absolute path)")
    parser.add_argument("--frontend-repo", help="Replace {{FRONTEND_REPO}} (omit for backend-only project)")
    parser.add_argument("--install-kimi", action="store_true", help="Install kimi/agents and global AGENTS.md (if absent)")
    parser.add_argument("--install-skills", action="store_true", help="Install all bundled skills (multi-agent-mode, blast-radius, deslop, dingtalk-watch)")
    parser.add_argument("--install-guides", action="store_true", help="Install guides/*.md to ~/.orca/guides/ (existing files backed up)")
    args = parser.parse_args()

    home = Path.home()
    bots_dir = Path(os.environ.get("ORCA_BOTS_DIR", str(home / ".orca" / "bots")))
    kimi_dir = Path(os.environ.get("KIMI_DIR", str(home / ".kimi-code")))
    skills_dir = Path(os.environ.get("AGENTS_SKILLS_DIR", str(home / ".agents" / "skills")))
    guides_dir = Path(os.environ.get("GUIDES_DIR", str(home / ".orca" / "guides")))

    try:
        if args.install_kimi:
            install_kimi(kimi_dir)
        if args.install_skills:
            install_skills(skills_dir)
        if args.install_guides:
            install_guides(guides_dir)
        if args.role:
            if not args.bot_name:
                parser.error("--role requires --bot-name")
            if not bots_dir.is_dir():
                raise RuntimeError(f"找不到 Orca Bots 目录: {bots_dir}")
            apply_role(args.role, args.bot_name, bots_dir, args.project_name, args.backend_repo, args.frontend_repo)
        elif not (args.install_kimi or args.install_skills or args.install_guides):
            parser.print_help()
            return 2
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
