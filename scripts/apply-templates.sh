#!/usr/bin/env bash
# 将分享包模板应用到已在 Orca UI 创建好的 Bot，并可安装 Kimi 子代理、共享指南与自写 Skills。
# 绝不创建/删除 Bot，绝不覆盖已有 MEMORY.md、sop.md、locks.md，绝不修改 specs/*.md，绝不修改 Orca 管理的 AGENTS.md/bot.json。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOTS_DIR="${ORCA_BOTS_DIR:-$HOME/.orca/bots}"
KIMI_DIR="${KIMI_DIR:-$HOME/.kimi-code}"
SKILLS_DIR="${AGENTS_SKILLS_DIR:-$HOME/.agents/skills}"
GUIDES_DIR="${GUIDES_DIR:-$HOME/.orca/guides}"

ROLE=""
BOT_NAME=""
PROJECT_NAME=""
BACKEND_REPO=""
FRONTEND_REPO=""
INSTALL_KIMI=0
INSTALL_SKILLS=0
INSTALL_GUIDES=0

usage() {
  cat <<'EOF'
Usage:
  scripts/apply-templates.sh --role <角色模板> --bot-name '<Bot名称>' [选项]
  scripts/apply-templates.sh --install-kimi --install-skills --install-guides

角色模板 (--role):
  project-delivery | qa-reviewer | release-manager | planner | daily-assistant | message-triage

选项:
  --project-name <名称>    替换模板中的 {{PROJECT_NAME}}（默认取 --bot-name）
  --backend-repo <路径>    替换 {{BACKEND_REPO}}（project-delivery 建议必填）
  --frontend-repo <路径>   替换 {{FRONTEND_REPO}}（不传则写“无（纯后端项目）”）
  --install-kimi           安装 kimi/agents/*.md 到 ~/.kimi-code/agents/，并在无全局 AGENTS.md 时复制之（已有则跳过并提示手动合并）
  --install-skills         安装 skills/ 下全部 Skill 到 ~/.agents/skills/（同名目录先备份/解除软链再复制）
  --install-guides         安装 guides/*.md 到 ~/.orca/guides/（同名文件先备份再覆盖）

安全行为:
  - 按 ~/.orca/bots/*/bot.json 的 name 精确匹配目标 Bot 目录（可用环境变量 ORCA_BOTS_DIR 覆盖根目录用于测试）。
  - 覆写 SOUL.md 前自动备份为 SOUL.md.bak-YYYYMMDD-HHMMSS。
  - 目标已有 MEMORY.md、sop.md 或 locks.md 时保持原样不动；消息分诊官真实轨道档案 specs/*.md 绝不触碰。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --role) ROLE="${2:-}"; shift 2 ;;
    --bot-name) BOT_NAME="${2:-}"; shift 2 ;;
    --project-name) PROJECT_NAME="${2:-}"; shift 2 ;;
    --backend-repo) BACKEND_REPO="${2:-}"; shift 2 ;;
    --frontend-repo) FRONTEND_REPO="${2:-}"; shift 2 ;;
    --install-kimi) INSTALL_KIMI=1; shift ;;
    --install-skills) INSTALL_SKILLS=1; shift ;;
    --install-guides) INSTALL_GUIDES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ "$INSTALL_KIMI" -eq 1 ]]; then
  mkdir -p "$KIMI_DIR/agents"
  for f in "$ROOT_DIR"/kimi/agents/*.md; do
    base="$(basename "$f")"
    dst="$KIMI_DIR/agents/$base"
    if [[ -f "$dst" ]]; then
      cp "$dst" "$dst.bak-$(date +%Y%m%d-%H%M%S)"
    fi
    cp "$f" "$dst"
    echo "[kimi] installed agent: $dst"
  done
  if [[ -f "$KIMI_DIR/AGENTS.md" ]]; then
    echo "[kimi] 已存在 $KIMI_DIR/AGENTS.md，未覆盖。请参考 $ROOT_DIR/kimi/AGENTS.md 手动合并「子代理编排」等章节。"
  else
    cp "$ROOT_DIR/kimi/AGENTS.md" "$KIMI_DIR/AGENTS.md"
    echo "[kimi] installed: $KIMI_DIR/AGENTS.md"
  fi
  echo "[kimi] 提示：压缩阈值片段请按需手动合并 $ROOT_DIR/kimi/config.snippet.toml 到 $KIMI_DIR/config.toml（本脚本不改 config.toml）。"
fi

if [[ "$INSTALL_SKILLS" -eq 1 ]]; then
  mkdir -p "$SKILLS_DIR"
  for src in "$ROOT_DIR"/skills/*/; do
    [[ -d "$src" ]] || continue
    s="$(basename "$src")"
    dst="$SKILLS_DIR/$s"
    if [[ -e "$dst" || -L "$dst" ]]; then
      if [[ -L "$dst" ]]; then
        unlink "$dst"
      else
        mv "$dst" "$dst.bak-$(date +%Y%m%d-%H%M%S)"
      fi
    fi
    cp -R "$src" "$dst"
    find "$dst" \( -name ".DS_Store" -o -name "__pycache__" \) -exec rm -rf {} + 2>/dev/null || true
    echo "[skills] installed: $dst"
  done
fi

if [[ "$INSTALL_GUIDES" -eq 1 ]]; then
  mkdir -p "$GUIDES_DIR"
  for f in "$ROOT_DIR"/guides/*.md; do
    base="$(basename "$f")"
    dst="$GUIDES_DIR/$base"
    if [[ -f "$dst" ]]; then
      cp "$dst" "$dst.bak-$(date +%Y%m%d-%H%M%S)"
    fi
    cp "$f" "$dst"
    echo "[guides] installed: $dst"
  done
fi

if [[ -z "$ROLE" ]]; then
  if [[ "$INSTALL_KIMI" -eq 1 || "$INSTALL_SKILLS" -eq 1 || "$INSTALL_GUIDES" -eq 1 ]]; then
    exit 0
  fi
  usage >&2
  exit 2
fi

if [[ -z "$BOT_NAME" ]]; then
  echo "Error: --role 需要同时指定 --bot-name '<在 Orca 中创建的 Bot 名称>'" >&2
  exit 2
fi

TPL_DIR="$ROOT_DIR/templates/$ROLE"
if [[ ! -d "$TPL_DIR" || ! -f "$TPL_DIR/SOUL.md" ]]; then
  echo "Error: 未知角色模板: $ROLE" >&2
  exit 2
fi

if [[ ! -d "$BOTS_DIR" ]]; then
  echo "Error: 找不到 Orca Bots 目录: $BOTS_DIR" >&2
  exit 1
fi

TARGET_DIR="$(python3 - "$BOTS_DIR" "$BOT_NAME" <<'PY'
import json, sys
from pathlib import Path

root, want = Path(sys.argv[1]), sys.argv[2]
hits = []
for bj in sorted(root.glob("*/bot.json")):
    try:
        data = json.loads(bj.read_text(encoding="utf-8"))
    except Exception:
        continue
    if data.get("name") == want:
        hits.append(str(bj.parent))
if len(hits) == 1:
    print(hits[0])
elif not hits:
    print(f"NOT_FOUND: {want}", file=sys.stderr)
    sys.exit(1)
else:
    print(f"AMBIGUOUS: {hits}", file=sys.stderr)
    sys.exit(1)
PY
)" || { echo "Error: 在 $BOTS_DIR 下未找到唯一名为 '$BOT_NAME' 的 Bot。请先在 Orca 中创建该 Bot（或检查名字拼写）。" >&2; exit 1; }

echo "[bot] 目标目录: $TARGET_DIR (role=$ROLE)"

STAMP="$(date +%Y%m%d-%H%M%S)"
if [[ -f "$TARGET_DIR/SOUL.md" ]]; then
  cp "$TARGET_DIR/SOUL.md" "$TARGET_DIR/SOUL.md.bak-$STAMP"
  echo "[bot] 已备份原 SOUL.md -> SOUL.md.bak-$STAMP"
fi

PROJECT_NAME="${PROJECT_NAME:-$BOT_NAME}"
BACKEND_REPO="${BACKEND_REPO:-<请填写后端仓库绝对路径>}"
FRONTEND_REPO="${FRONTEND_REPO:-无（纯后端项目，忽略前端只读条目）}"

render_tpl() {
  python3 - "$1" "$2" "$PROJECT_NAME" "$BACKEND_REPO" "$FRONTEND_REPO" <<'PY'
import sys
from pathlib import Path

src, dst, proj, backend, frontend = sys.argv[1:6]
text = Path(src).read_text(encoding="utf-8")
text = (text.replace("{{PROJECT_NAME}}", proj)
            .replace("{{BACKEND_REPO}}", backend)
            .replace("{{FRONTEND_REPO}}", frontend))
if "{{" in text:
    raise SystemExit(f"仍有未替换占位符，请检查模板: {src}")
Path(dst).write_text(text, encoding="utf-8")
PY
}

render_tpl "$TPL_DIR/SOUL.md" "$TARGET_DIR/SOUL.md"
echo "[bot] 已写入 SOUL.md"

if [[ -f "$TARGET_DIR/MEMORY.md" ]]; then
  echo "[bot] 保留已有 MEMORY.md 未覆盖（建议核对顶部是否为新版「默认不记」边界，参考 $TPL_DIR/MEMORY.md）。"
else
  cp "$TPL_DIR/MEMORY.md" "$TARGET_DIR/MEMORY.md"
  echo "[bot] 已写入初始 MEMORY.md"
fi

if [[ "$ROLE" == "planner" ]]; then
  mkdir -p "$TARGET_DIR/memory"
  if [[ -f "$TARGET_DIR/memory/bot-blueprints.md" ]]; then
    cp "$TARGET_DIR/memory/bot-blueprints.md" "$TARGET_DIR/memory/bot-blueprints.md.bak-$STAMP"
  fi
  cp "$ROOT_DIR/docs/blueprint.md" "$TARGET_DIR/memory/bot-blueprints.md"
  echo "[bot] 已写入 memory/bot-blueprints.md"
fi

if [[ "$ROLE" == "project-delivery" ]]; then
  if [[ -f "$TARGET_DIR/sop.md" ]]; then
    echo "[bot] 已存在独享 sop.md，保持原样未覆盖。"
  else
    render_tpl "$TPL_DIR/sop.example.md" "$TARGET_DIR/sop.md"
    echo "[bot] 已写入独享 sop.md 骨架（请自行补充项目分支映射/授权群规则，勿外发真实群 ID）"
  fi
  if [[ -f "$TARGET_DIR/locks.md" ]]; then
    echo "[bot] 已存在 locks.md，保持原样未覆盖。"
  elif [[ -f "$TPL_DIR/locks.example.md" ]]; then
    cp "$TPL_DIR/locks.example.md" "$TARGET_DIR/locks.md"
    echo "[bot] 已写入空白 locks.md 资源锁表"
  fi
fi

if [[ "$ROLE" == "message-triage" ]]; then
  if [[ -f "$TARGET_DIR/sop.md" ]]; then
    echo "[bot] 已存在消息分诊官独享 sop.md，保持原样未覆盖。"
  else
    cp "$TPL_DIR/sop.md" "$TARGET_DIR/sop.md"
    echo "[bot] 已写入消息分诊官低频细则 sop.md"
  fi
  mkdir -p "$TARGET_DIR/skills/rotate-triage"
  ROT_DST="$TARGET_DIR/skills/rotate-triage/rotate.py"
  if [[ -f "$ROT_DST" ]]; then
    cp "$ROT_DST" "$ROT_DST.bak-$STAMP"
  fi
  cp "$TPL_DIR/skills/rotate-triage/rotate.py" "$ROT_DST"
  chmod +x "$ROT_DST"
  echo "[bot] 已安装换壳脚本 skills/rotate-triage/rotate.py -> $ROT_DST"
  mkdir -p "$TARGET_DIR/specs"
  if [[ ! -f "$TARGET_DIR/specs.example.md" ]]; then
    cp "$TPL_DIR/specs.example.md" "$TARGET_DIR/specs.example.md"
    echo "[bot] 已写入轨道档案骨架示例 $TARGET_DIR/specs.example.md"
  fi
fi

echo "完成。重启或新开该 Bot 会话即可按新 SOUL 工作。"
