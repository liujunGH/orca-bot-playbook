#!/usr/bin/env python3
import argparse
import json
import re
from pathlib import Path

HOME = Path.home()
SKILL_ROOT = HOME / ".codex" / "skills" / "multi-agent-mode"
ZCODE_AGENTS = HOME / ".zcode" / "agents"

ROLE_TOOLS = {
    "bounded-worker": ["Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite", "Edit", "Write"],
    "complex-worker": ["Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite", "Edit", "Write"],
    "wide-explorer": ["Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite"],
    "risk-reviewer": ["Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite"],
    "browser-tester": ["Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite"],
    "image-reader": ["Read", "ReadMediaFile"],
}

READ_ONLY_ROLES = {"wide-explorer", "risk-reviewer", "browser-tester", "image-reader"}


def parse_role(path: Path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not match:
        raise ValueError(f"Invalid role frontmatter: {path}")
    frontmatter, body = match.groups()
    name_match = re.search(r"^name:\s*(.+?)\s*$", frontmatter, re.M)
    desc_match = re.search(r"^description:\s*(.+?)\s*$", frontmatter, re.M)
    if not name_match or not desc_match:
        raise ValueError(f"Missing name or description: {path}")
    name = name_match.group(1).strip().strip('"\'')
    description = desc_match.group(1).strip().strip('"\'')
    return name, description, body.strip()


def write_text(path: Path, content: str, force: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        print(f"skip existing: {path}")
        return
    path.write_text(content, encoding="utf-8")
    print(f"wrote: {path}")


def ensure_symlink(path: Path, target: Path, force: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        current_target = path.readlink()
        if current_target == target:
            print(f"skip linked: {path}")
            return
        if not force:
            print(f"skip conflicting link: {path} -> {current_target}")
            return
        path.unlink()
    elif path.exists():
        print(f"skip existing non-link: {path}")
        return
    path.symlink_to(target, target_is_directory=True)
    print(f"linked: {path} -> {target}")


def kimi_agent(name: str, description: str, body: str, tools):
    lines = ["---", f"name: {json.dumps(name, ensure_ascii=False)}", f"description: {json.dumps(description, ensure_ascii=False)}", "tools:"]
    lines.extend(f"  - {tool}" for tool in tools)
    lines.extend(["subagents: []", "---", "", body, ""])
    return "\n".join(lines)


def claude_agent(name: str, description: str, body: str, tools):
    claude_tools = [tool for tool in tools if tool != "ReadMediaFile"]
    lines = ["---", f"name: {name}", f"description: {json.dumps(description, ensure_ascii=False)}", f"tools: {', '.join(claude_tools)}", "---", "", body, ""]
    return "\n".join(lines)


def opencode_agent(name: str, description: str, body: str, tools):
    lines = ["---", f"description: {json.dumps(description, ensure_ascii=False)}", "mode: subagent", "permissions:", "  - action: subagent", '    resource: "*"', "    effect: deny"]
    if name in READ_ONLY_ROLES:
        lines.extend(["  - action: edit", '    resource: "*"', "    effect: deny"])
    if name in {"wide-explorer", "risk-reviewer", "image-reader"}:
        lines.extend(["  - action: shell", '    resource: "*"', "    effect: deny"])
    if name == "browser-tester":
        lines.extend([
            "  - action: browser",
            '    resource: "*"',
            "    effect: allow",
            "  - action: skill",
            '    resource: "browser"',
            "    effect: allow",
        ])
    lines.extend(["---", "", body, ""])
    return "\n".join(lines)


def mimo_agent(name: str, description: str, body: str, tools):
    lines = ["---", f"description: {json.dumps(description, ensure_ascii=False)}", "mode: subagent", "permission:", "  task: deny"]
    if name in READ_ONLY_ROLES:
        lines.append("  edit: deny")
    else:
        lines.append("  edit: allow")
    if name == "image-reader":
        lines.extend(["  bash: deny", "  webfetch: deny"])
    elif name == "browser-tester":
        lines.extend(["  bash: allow", "  webfetch: allow"])
    else:
        lines.append("  bash: allow")
    lines.extend(["---", "", body, ""])
    return "\n".join(lines)




def main():
    parser = argparse.ArgumentParser(description="Sync multi-agent-mode roles into native agent directories")
    parser.add_argument("--force", action="store_true", help="overwrite existing generated files and conflicting links")
    args = parser.parse_args()

    roles = {}
    for name in ROLE_TOOLS:
        source = ZCODE_AGENTS / f"{name}.md"
        if not source.exists():
            raise FileNotFoundError(source)
        parsed_name, description, body = parse_role(source)
        if parsed_name != name:
            raise ValueError(f"Role name mismatch: {source} says {parsed_name}")
        roles[name] = (description, body)

    for name, tools in ROLE_TOOLS.items():
        description, body = roles[name]
        write_text(HOME / ".kimi-code" / "agents" / f"{name}.md", kimi_agent(name, description, body, tools), args.force)
        write_text(HOME / ".claude" / "agents" / f"{name}.md", claude_agent(name, description, body, tools), args.force)
        write_text(HOME / ".config" / "opencode" / "agents" / f"{name}.md", opencode_agent(name, description, body, tools), args.force)
        write_text(HOME / ".config" / "mimocode" / "agents" / f"{name}.md", mimo_agent(name, description, body, tools), args.force)

    ensure_symlink(HOME / ".agents" / "skills" / "multi-agent-mode", SKILL_ROOT, args.force)
    generic_skill = HOME / ".agents" / "skills" / "multi-agent-mode"
    ensure_symlink(HOME / ".claude" / "skills" / "multi-agent-mode", generic_skill, args.force)


if __name__ == "__main__":
    main()
