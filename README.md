# Orca 多 Bot 协作体系 Playbook（三层规范 · 共享指南 · Worker 搭档续跑 · 记忆分层）

一套在真实多后端项目并行研发场景里持续迭代出来的 Orca Bots 工作体系：包含角色分工、**极薄 `SOUL.md` + 共享 SOP + 独享 `sop.md` 的三层规范架构**、共享 Worker 执行指南、Kimi Code 自定义子代理、按需工程 Skills 和配套开源插件。

> 本包所有模板与脚本均已脱敏：不包含任何个人姓名/公司邮箱/工号、钉钉群 ID、内部仓库绝对路径、真实测试单号、登录凭据或个人聊天记忆。示例中的项目名（如 `订单中心` / `order-service`）均为虚构占位。

## v0.2 更新要点（对齐三层规范与共享指南架构）

如果你之前看过初版（v0.1.0），这一版把「厚 SOUL 内嵌规则」升级成了当前的**三层规范 + 单一事实源指南**结构：
1. **极薄高频 `SOUL.md`（约 1,000~1,200 字，每轮常驻）**：只保留身份/仓库坐标、5 条硬红线、一气呵成底色、原生 Worker 首行引 `worker-guide.md`、双记忆分流与 SOP 触发路由表。
2. **公共共享指南层（`~/.orca/guides/`，按需读、单一事实源）**：
   - `project-bot-sop.md`：项目 Bot 跨项目共享的低频 SOP（指定模型路由、Worktree/Chat 治理、Git 解冲突、移交发布/质检、钉钉监听、写入门槛）；
   - `worker-guide.md`：所有 Worker 共享的执行宪法（防加戏、实证排障、一层子代理与阻塞回收、台账接力、`pmem.mjs` 读写门槛、`worker_done` 收尾）；
   - `interrogate.md`：质检官/高风险改动的实证对抗评审指南；
   - `correct.md`：同一类纠偏出现两次以上时，下沉为结构/类型/Hook/脚本硬检查，而不是继续往 `SOUL.md` 堆文字。
3. **项目独享 `./sop.md`（放各 Bot 目录，不进 `MEMORY.md`）**：只放该项目特有的环境到分支映射、授权群规则、资源锁和数据边界。`sop.md` 由脚本首次写入空白骨架，**绝不覆盖已有文件**。
4. **`MEMORY.md` 改为「默认不记（宁缺毋滥）」**：仅记所有者明确表达的长期个人协作偏好；业务口径和技术规则统一走 Project Memory 或 `./sop.md`，避免 Tidy-up 把临时结论腌成长期记忆。
5. **Project Memory 升级至社区市场版（`liujungh.project-memory`，v1.0.1+）**：支持 7 天回收站找回、Git 回滚、定时自动落盘、2 层存量审计（先读极薄索引全局规划删除/合并分组，再按组局部读原文合并）、`search` 检索与 `temp` 强制 `--expires`。
6. **派单 `--spec` 瘦身**：新开 Worker 时 `--spec` 首行固定写 `先读 ~/.orca/guides/worker-guide.md，项目仓路径 <repo>`，不再每次拼几百字角色模板；按需工程 Skill（`blast-radius`、`deslop`）一并随包分发，均带 `disable-model-invocation: true`（按需触发，不自动污染上下文）。

## 核心架构与角色分层

```text
所有者（你）
  ├── 规划师（Planner）          体系架构、蓝本与共享指南维护、新 Bot 三层初始化闭环、重复问题结构治理
  ├── 项目交付 Bot（Project）     每个业务后端一个极薄 Bot：SOUL + 公共 project-bot-sop + 独享 ./sop.md
  │     └── Orca 原生 Worker ── --spec 首行读 worker-guide.md，内部按需拉一层子代理（6 个角色契约）
  │           ├── 同线索优先 dispatch:<id> 原地续跑；并行写码才临时建 new-child worktree 用完回收
  │           └── 实时记忆：开工查 pmem 索引，收尾按门槛写 pmem（质检/只读任务免写）
  ├── 质检官（QA，公共横切）      只读代码盲审 + TEST 实跑验收；--chat new 隔离；对抗评审引 interrogate.md
  ├── 发布官（Release，公共横切） 后端发布 + 环境锁校验 + 前台有界就绪核验；UAT/PROD 前查 pmem [temp] 门禁
  └── 日常助手（Personal）        个人碎事/工具配置/一次性脚本；独立于正式业务仓与项目记忆

可选角色：消息分诊官（templates/optional-triage/）默认不需要。
  - 定向盯梢（等某群/某同事回复）：钉钉监听插件 + dingtalk-watch 直接挂 exec + targetChatId + TTL 直达当前 Chat，无需中转。
  - 仅跨项目公共群 / 告警群归属不清、需统一降噪路由时才建可选分诊官。
```

### 记忆三层分离（各司其职，互不污染）
| 层级 | 存放位置 | 记什么 |
|---|---|---|
| Bot 个人协作记忆 | `~/.orca/bots/<Bot>/MEMORY.md` | **默认不记**；仅所有者长期个人偏好或跨项目通用方法论，顶部带无日期「记忆边界」行 |
| 项目独享规则 | `~/.orca/bots/<Bot>/sop.md` | 该项目特有的环境/分支/授权群/资源锁 SOP（人工或 Bot 维护，不经 Tidy-up 改写） |
| 项目共享技术记忆 | `~/.orca/project-memory/<项目>/` | 跨 Worker / 跨 Bot 共享的技术规则、环境坑、发版门禁（`reference` / `convention` / `temp`），带 7 天回收站与 Git 历史 |

## 目录内容清单

| 路径 | 内容 | 说明 |
|---|---|---|
| `docs/blueprint.md` | 脱敏通用版蓝本（三层规范、5 红线、Worker 规则、新建 Bot 闭环） | 初始化规划师时脚本会同步放入其 `memory/bot-blueprints.md` |
| `guides/*.md` | `worker-guide.md` / `project-bot-sop.md` / `interrogate.md` / `correct.md` | 通过 `--install-guides` 安装到 `~/.orca/guides/`（已有同名文件先备份） |
| `templates/project-delivery/` | 极薄 `SOUL.md` + `MEMORY.md` + `sop.example.md` + `locks.example.md` | 支持 `{{PROJECT_NAME}}` / `{{BACKEND_REPO}}` / `{{FRONTEND_REPO}}` 替换 |
| `templates/qa-reviewer/` | 质检官模板（引 `worker-guide.md` / `interrogate.md` / `blast-radius`） | 公共横切 Bot |
| `templates/release-manager/` | 发布官模板（发布工具解耦为按项目 SOP，含 pmem `[temp]` 门禁核对） | 公共横切 Bot |
| `templates/planner/` | 规划师模板（含 `worker-guide.md` 与 `correct.md` 引用） | 初始化时附带最新蓝本 |
| `templates/daily-assistant/` | 日常助手模板 | 个人事务隔离 |
| `templates/optional-triage/` | 可选消息分诊官 + 空白 `routing.example.yaml` | 默认不建 |
| `kimi/agents/*.md` | 6 个 Kimi 子代理：`wide-explorer` / `bounded-worker` / `complex-worker` / `browser-tester` / `risk-reviewer` / `image-reader` | 与 `worker-guide.md` 角色名对应 |
| `kimi/AGENTS.md` | 全局工程规则（禁计划模式、子代理编排） | 无个人信息 |
| `kimi/config.snippet.toml` | 自动压缩阈值 `compaction_trigger_ratio = 0.75` 片段 | 纯非敏感配置片段 |
| `skills/multi-agent-mode/` | 多代理委派 Skill（含多运行时适配文档） | 完整自包含目录 |
| `skills/blast-radius/`、`skills/deslop/` | 影响范围实证评估、提交前清理 AI 代码味 | 均带 `disable-model-invocation: true`，按需调用 |
| `skills/dingtalk-watch/` | `dingtalk-watch` Skill（`SKILL.md` + `watch.py`，支持自动发现插件 key 与 Windows 隐藏窗口） | 配合钉钉监听 Fork 插件使用 |
| `scripts/apply_templates.py` | **跨平台 Python 安装脚本**（Windows/macOS/Linux 推荐） | 支持 `--install-guides` |
| `scripts/apply-templates.sh` | Bash 版安装脚本（与 Python 版逻辑一致） | macOS/Linux 也可用 |

**刻意没有打包的内容**：本机各 Bot 现有的 `MEMORY.md` 记忆条目、真实的 `./sop.md`（本机含真实群 ID 与 @同事昵称，包内只给 `sop.example.md` 骨架）、`locks.md` 在途记录、运行状态文件、个人身份配置，以及含预设登录凭据的内部 Skill 和绑公司内网的发布/DB 工具。

## 复刻落地步骤

### 前置要求与平台支持
- 基础要求：已安装 Orca（建议 `≥ 1.4.323`；最低 `≥ 1.4.248`）与 Kimi Code CLI（`kimi`），以及 Python 3。
- 官方钉钉 `dws` CLI（仅使用钉钉监听时需要且已登录）与浏览器 Skill（如 `ego-browser`）均为可选。

| 模块 | macOS / Linux | Windows |
|---|---|---|
| 三层 `SOUL.md`/`sop.md`/`MEMORY.md` 模板、`guides/` 共享指南、6 个 Kimi 子代理、多 Agent 编排 | 支持 | **支持**（文件和提示词与系统无关） |
| 安装脚本 | `python3 scripts/apply_templates.py`（或 `.sh`） | **`python scripts/apply_templates.py`**（纯 Python，不依赖 Bash） |
| 项目记忆插件 `project-memory` | 支持 | **支持**（含 `%APPDATA%`/`LOCALAPPDATA` 路径与 `.exe/.cmd` 兼容加固） |
| 钉钉实时监听插件 + `dingtalk-watch` | 支持（Fork 分支推荐 `dev load`） | **代码具备跨平台条件，上游未实测**：已加 `windowsHide` / `CREATE_NO_WINDOW` 隐藏控制台窗口防黑框，但插件作者标注 `Windows is unverified`，Windows 用户可安装后按下方清单实测通过再用 |

### 第 1 步：安装配套插件（按需）
**A. 项目共享记忆插件 `project-memory`（推荐直接从 Orca 社区插件市场安装）**
```bash
# 方式 1：社区市场 ID 一键安装（已上架，v1.0.1+）
orca plugin install liujungh.project-memory

# 方式 2：直接从 GitHub 源安装最新 tag
orca plugin install liujunGH/orca-project-memory
# 以上两种按提示加 --approve <fingerprint> 重跑一次授权
```
安装后插件 Worker 首次运行会把 `pmem.mjs` 自动同步到 `~/.orca/project-memory/bin/pmem.mjs`（支持 `index` / `search` / `read` / `save --expires`）。默认定时自动落盘并带 7 天回收站与本地 Git 历史；未安装该插件时，SOUL 里的 pmem 段落会自动跳过，不影响核心编排。

**B. 钉钉实时监听插件 Fork 版（仅需要钉钉监听时安装）**
`dingtalk-watch` 的 `watch.py` 通过 `plugin dev request` 与运行中的插件 worker 通信（Orca CLI 目前仅对 **dev 目录加载**的插件开放此入口），因此命令行管理规则请按官方 README 以 **dev 目录**方式加载：
```bash
git clone -b feat/direct-chat-and-atomic-rules https://github.com/liujunGH/orca-dingtalk-copilot.git
cd orca-dingtalk-copilot
orca plugin dev load "$PWD"
# 按提示加 --approve <fingerprint> 重跑一次授权，并确保官方 dws 已登录
```
> 注意：必须用 `feat/direct-chat-and-atomic-rules` 分支（含直达 Chat、到期停用、原子热更新、休眠自愈与 Windows 隐藏窗口支持）。已向上游提交 PR（`https://github.com/wds980312/orca-dingtalk-copilot/pull/2`），上游正式版合并后可换装上游社区原版。
> - **dev 使用注意**：① 不要在该克隆目录里切到 `main` 等其他分支（热重载会把运行代码换成无原子接口的版本），更新只在 Fork 分支 `git pull`；② `plugin install` 正式安装的 key 与 dev 目录 key 不同，换装正式版前务必先 `orca plugin dev unload <目录>` 卸载 dev 版，避免双实例重复监听。
> - `watch.py` 会自动发现插件 key（支持 `--plugin-key` 或 `DINGTALK_COPILOT_PLUGIN_KEY` 覆盖）；若正式安装插件，也可直接在「钉钉个人副驾驶」面板里管理规则。面板主动回复遵循 `【AI助手回复，非本人】` 标识。

**Windows 用户 `dev load` 后的 5 步验证清单**：① `dws` 已登录且能查通讯录；② 面板状态正常无报错；③ 测试群挂 `mode=exec` 规则看状态变 `ready`；④ 小号发命中消息确认唤醒当前 Chat 且桌面无黑窗口残留；⑤ 停用规则确认监听停止。

### 第 2 步：一键安装共享指南、Kimi 子代理与自写 Skills
```bash
# macOS / Linux
python3 scripts/apply_templates.py --install-kimi --install-skills --install-guides

# Windows（PowerShell 或 CMD）
python scripts/apply_templates.py --install-kimi --install-skills --install-guides
```
说明：
- `--install-guides` 把 4 个共享指南写入 `~/.orca/guides/`（同名文件先备份为 `.bak-<时间戳>`）。各 Bot 的 `SOUL.md` 和 `--spec` 都引用这个目录，**建议必装**。
- `--install-skills` 安装 `multi-agent-mode`、`blast-radius`、`deslop`、`dingtalk-watch` 到 `~/.agents/skills/`（同名目录先备份/解除软链）。
- `--install-kimi` 安装 6 个子代理到 `~/.kimi-code/agents/`；`~/.kimi-code/AGENTS.md` 若已存在则不覆盖（提示手动合并）。
- 压缩阈值片段 `kimi/config.snippet.toml` 请按需手动合并进 `~/.kimi-code/config.toml`（脚本不改你的 `config.toml`）。

### 第 3 步：在 Orca 中创建 Bot
在 Orca UI 手动新建 Bot，或让规划师发卡片（`orca bot create --offer --agent kimi`，**必须显式传 `--agent kimi`** 防继承其他 Agent），点击 **Create bot** 完成创建。

### 第 4 步：应用角色模板
按 Bot 在 Orca 中的**实际名称**执行（脚本读 `bot.json` 的 `name` 匹配真实目录）：

```bash
# macOS / Linux 用 python3；Windows 把开头的 python3 换成 python
python3 scripts/apply_templates.py --role planner --bot-name "规划师"
python3 scripts/apply_templates.py --role qa-reviewer --bot-name "质检官"
python3 scripts/apply_templates.py --role release-manager --bot-name "发布官"
python3 scripts/apply_templates.py --role daily-assistant --bot-name "日常助手"

# 项目交付 Bot（纯后端项目省略 --frontend-repo 即可）
python3 scripts/apply_templates.py \
  --role project-delivery --bot-name "订单交付" \
  --project-name "订单中心" \
  --backend-repo "/path/to/order-service" \
  --frontend-repo "/path/to/order-service-web"
```

脚本安全保证：
- 覆写 `SOUL.md` 前自动备份为 `SOUL.md.bak-<时间戳>`；
- **绝不覆盖**已有的 `MEMORY.md`、`sop.md`、`locks.md`、`routing.yaml`（仅在文件不存在时写入初始骨架/模板）；
- 绝不修改 Orca 托管的 `AGENTS.md`、`CLAUDE.md`、`bot.json`；
- 首次执行后，打开目标 Bot 目录下的 `sop.md`，把你们项目的分支映射和授权群规则填进去即可（**不要把填了真实群 ID 的 `sop.md` 发回公开仓库**）。
- 演练可用 `ORCA_BOTS_DIR`（和 `GUIDES_DIR`）环境变量指向临时目录（Windows PowerShell 用 `$env:ORCA_BOTS_DIR="D:/temp/test-bots"`）。

### 第 5 步（可选）：给常驻公共 Bot 配低成本默认模型
```bash
orca agent models --agent kimi
orca bot set --bot "质检官" --agent kimi --model "<你的低成本模型ID>"
orca bot set --bot "发布官" --agent kimi --model "<你的低成本模型ID>"
```

## 备选：用 Orca 原生通道单独分享 Skill

在 Orca `Settings → Share Skills` 开启权限后，可用 `orca skills share --skill blast-radius --skill deslop --bundle-name "Code Review & Clean Kit"` 生成非公开安装链接单独分享某几个 Skill。

## 来源致谢与二次开发说明

- **Bot 三层规范、蓝本与安装脚本**：来自我自己的多后端项目协作实践与多轮复盘沉淀。
- **`kimi/agents/` 与 `multi-agent-mode` Skill**：整理自本机长期使用的子代理角色契约（兼容多运行时），`kimi/agents/` 下文件可直接用于 Kimi Code，无需运行 `multi-agent-mode` 内针对 ZCode/Codex 目录的同步脚本。
- **`blast-radius` 与 `deslop` Skill**：借鉴社区工程规范理念整理的自用轻量版（`disable-model-invocation: true`）。
- **`dingtalk-watch` Skill**：为监听插件原子规则接口编写的命令行薄封装，不含插件本体代码。
- **钉钉实时监听插件本体**：Fork 自上游 [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot)（MIT License，版权及许可声明保留于上游仓库）。本分支增加直达 Chat、规则到期回收、原子热更新、休眠自愈与 Windows 隐藏窗口支持的动机说明，见 [`docs/fork-attribution-section.md`](docs/fork-attribution-section.md)。
- **项目共享记忆插件**：`orca-project-memory` 为独立自研插件（`liujungh.project-memory`，许可证 `LicenseRef-MITNC-1.0`，详见其仓库 `LICENSE`）。

## 许可与免责说明

本包模板与脚本可自由修改复用，请按所在团队安全规范落地。`orca-plugin` 插件生态归属 Orca 社区；钉钉监听 Fork 为非官方插件，默认 `exec` 只唤醒不自动回群，请谨慎开启 `auto` 自动回复模式。
