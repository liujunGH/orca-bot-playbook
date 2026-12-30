# Orca 多 Bot 协作体系 Playbook（三层规范 · 共享指南 · 消息分诊 · Worker 实时插话 · 记忆分层）

一套在多后端项目并行研发场景里持续迭代的 Orca Bots 工作体系：**极薄 `SOUL.md` + 共享 SOP + 独享 `sop.md` 的三层规范**、`~/.orca/guides/` 单一事实源指南、监听唯一入口原则（私聊/无关短确认直连，群消息统一交 `消息分诊官` 降噪，防同批任务分叉）、Worker 搭档续跑与实时插话、个人/项目/Agent 自带记忆严格分层，以及配套开源插件和自写 Skills。

> 本包所有模板、脚本与 Skill 均已脱敏：不含真实姓名/公司邮箱/工号、钉钉群 CID、内部仓库绝对路径、真实单号、同事昵称或凭据。示例项目（如 `订单中心` / `order-service`）均为虚构占位。

## v0.3 更新要点（2026-12-30 对齐最新规则）

距离 v0.2.0（12-26）之后本体系有多项结构性演进，这一版全部对齐：

1. **Worker 默认运行时切换为 Claude Code（支持运行中实时插话）**：未指定模型时 Worker 默认 `--agent claude`；模型走 `~/.orca/guides/project-bot-sop.md` §1 统一配置的低成本模型（原版用 Magpie 分组路由 `group/cheap[1m]`，若你本机未配同名 Magpie 分组，只需改 `project-bot-sop.md` §1 那一行换成 `orca agent models` 里你的便宜模型 ID 即全体系生效）。
2. **新建 Bot 默认主控口径**：`orca bot create --offer` 默认显式传 `--agent claude`（避免继承发起者 Agent；`--offer` 原生支持 `--model`/`--effort`）。原版主控模型分档：交付类项目 Bot 与质检官配强推理档模型，日常助手类配低成本档模型（`--model` 按你本机模型目录自行配置）。
3. **监听唯一入口防分叉与新角色 `消息分诊官`（`templates/message-triage/`）**：
   - **私聊单聊、或与已有轨道无关的一次性短确认** → 可直连当前 Chat；**同一批任务/同一个群的消息统一收口到分诊轨道的同一个专有分诊 Chat**（所有相关规则 `targetChatId` 一致）——插件每条消息只投递给一个胜出规则，严禁一部分规则直连 Bot Chat、另一部分挂分诊官造成拆流（`targetChatId` 不唯一）；同群多规则若属于不同轨道，底层过滤范围必须互斥不重叠；
   - 高噪/广内容（联调大群、公共告警群、高频变更流）→ 统一向 `消息分诊官` 发 `--chat new` 注册**专有分诊 Chat**，按「1 个项目目标 Chat = 1 个专有分诊 Chat」隔离，每轨道一个 `./specs/<track>.md` 极薄档案；
   - 防膨胀换壳：内置 `rotate-triage/rotate.py`（按对话轮数 ≥200 或 ≥7 天触发换壳续接，支持 `--check-only` 预检实现 0-token 空跑跳过）；
   - 旧版中央路由式的 `optional-triage` 模板已废弃移除。
4. **SOP 与 SOUL 新增护栏**：
   - `project-bot-sop.md` 新增 §8 三条硬红线（权威来源冲突必须停下带方案裁决、外发前回查一手原文代发先确认渠道、写 SQL 前读 `sql/README.md`）；
   - 移交 `发布官` 单点触发防竞态（调用方不得重复构建）、移交 `质检官` 改为按风险触发（高风险/未覆盖交叉核对才移交，常规小修自检）；
   - 项目交付 `SOUL.md` 增加「产品已明确行为直接落实」与「明确 bug / 权威来源冲突 / 待确认」三分法；发布官增加「真实阻塞先报状态 & 单点触发」。
5. **Skill 加载通用约定**：本机自研/自定义 Skill 统一按文件路径读 `~/.agents/skills/<name>/SKILL.md`（不绑定 Kimi/Codex/Claude 特定运行时；有原生 Skill 工具时也可用工具），`orca skills get` 仅用于 Orca 内置指南 topics（避免与 `orchestration` 等 topic 撞名）。
6. **记忆系统边界（硬红线写进各 SOUL 与指南）**：所有 Orca Bot 与 Worker 只维护 Orca 侧设计的记忆（Bot `MEMORY.md` 与 Project Memory），**严禁读写、整理或代改 Codex / Kimi / Claude 等 Agent 工具自带的记忆目录**（如 `~/.codex/memories`），除非所有者明确点名要求。
7. **钉钉监听插件已独立发行（`dingtalk-copilot-direct`）**：独立插件 ID 为 `dingtalk-copilot-direct`（名称「钉钉个人副驾驶（直达定制版）」），发行分支 `custom/direct-copilot`，GitHub Release `v0.2.1`（支持 `excludePatterns`、`filtered` 拦截记录查询与 `replay` 误拦补投），本地最新分支另含播报 C/D 类屏蔽与防宽泛正则校验。`dingtalk-watch` Skill 与 `watch.py` 已同步全部新子命令并做跨平台/自动发现插件 key 增强。
8. **Project Memory 持续演进**：已上架社区插件市场（ID `liujungh.project-memory`，当前最新 Release `v1.2.9`，支持检索与记忆有效性优化、7 天回收站、2 层存量审计、跨项目严格串行整理）。

## 角色清单与核心架构

```text
所有者（你）
  ├── 规划师（Planner）          三层规范与共享指南治理、新 Bot 初始化、重复纠偏结构下沉（correct.md）
  ├── 项目交付 Bot（Project）     每个业务后端一个极薄 Bot：SOUL + 公共 project-bot-sop + 独享 ./sop.md
  │     └── Orca 原生 Worker ── 默认 --agent claude，--spec 首行读 worker-guide.md
  │           ├── 同线索优先 dispatch:<id> 原地续跑；并行写码才临时建 new-child worktree 用完回收
  │           └── 实时记忆：开工查 pmem 索引，收尾按门槛写 pmem（只读/质检任务免写）
  ├── 质检官（QA，公共横切）      只读代码盲审 + TEST 实跑验收；--chat new 隔离；高风险引 interrogate.md
  ├── 发布官（Release，公共横切） 后端发布单点触发 + 环境锁 + 前台有界就绪核验；真实阻塞先报状态
  ├── 消息分诊官（Triage，横切）   高噪群/广内容流过滤；1 目标 Chat = 1 专有分诊 Chat；吞噪 NO_REPLY / 放行 2~3 行 handoff
  └── 日常助手（Personal）        个人碎事与工具脚本；独立于业务仓与项目记忆
```

**记忆三层分离 + 外部记忆禁区**：
- Bot `MEMORY.md`：默认不记，仅记所有者长期个人偏好（无日期「记忆边界」顶行防 Tidy-up 乱写）；
- 项目独享 `./sop.md`：项目特有环境映射、授权群规则与资源锁，放在 Bot 目录里，不进 Tidy-up；
- Project Memory（`~/.orca/project-memory/`）：跨 Worker / 跨 Bot 共享的技术规则与发版门禁；
- **禁区**：绝不读写 `~/.codex/memories` 等 Agent 工具自带的记忆目录。

## 目录结构

| 路径 | 内容 |
|---|---|
| `guides/` | `worker-guide.md`（Worker 执行宪法）、`project-bot-sop.md`（项目 Bot 公共 SOP）、`interrogate.md`（对抗评审）、`correct.md`（纠错结构下沉） |
| `docs/blueprint.md` | 指针化瘦身版通用蓝本（初始化规划师时自动复制到其 `memory/bot-blueprints.md`） |
| `templates/project-delivery/` | 项目交付极薄 `SOUL.md` + `MEMORY.md` + `sop.example.md` + `locks.example.md` |
| `templates/qa-reviewer/` | 质检官 `SOUL.md` + `MEMORY.md` |
| `templates/release-manager/` | 发布官 `SOUL.md` + `MEMORY.md` |
| `templates/planner/` | 规划师 `SOUL.md` + `MEMORY.md` |
| `templates/daily-assistant/` | 日常助手 `SOUL.md` + `MEMORY.md` |
| `templates/message-triage/` | **消息分诊官** `SOUL.md` + `MEMORY.md` + 低频细则 `sop.md` + `specs.example.md` + `skills/rotate-triage/rotate.py` |
| `kimi/agents/*.md` | 6 个 Kimi 子代理角色定义（`wide-explorer` 等；非 Kimi 运行时的子代理映射见 `multi-agent-mode` 适配文档） |
| `kimi/AGENTS.md` | 全局工程规则与 Skill 加载约定（兼容 Kimi；Claude 主控也可通过 import 引用） |
| `kimi/config.snippet.toml` | Kimi 自动压缩阈值 `compaction_trigger_ratio = 0.75` 片段 |
| `skills/multi-agent-mode/` | 多代理委派 Skill（含各运行时适配文档） |
| `skills/blast-radius/`、`skills/deslop/` | 影响范围实证评估、提交前清理 AI 代码味（均带 `disable-model-invocation: true`） |
| `skills/dingtalk-watch/` | 钉钉实时监听 Skill（含新版 `watch.py`：`add/patch/remove/list/exclude/filtered/replay`，自动识别插件 key、Windows 隐藏窗口防黑框） |
| `scripts/apply_templates.py` | 跨平台 Python 安装脚本（Windows/macOS/Linux 推荐） |
| `scripts/apply-templates.sh` | Bash 版安装脚本（逻辑一致） |

**刻意未打包**：本机真实 `./sop.md`（含真实群 CID 与 @昵称）、真实 `./specs/*.md` 轨道档案（含真实会话 UUID/群 CID/同事名）、`MEMORY.md` 已有记忆、`locks.md` 在途记录，以及绑公司内网的 WOS 查询/发布/缺陷监听插件与 Skill（消息分诊官模板已做兼容：未安装 WOS 插件时只做钉钉轨道且换壳脚本不会误关 WOS 轨道）。

## 复刻落地步骤

### 前置要求与平台支持
- 已安装 Orca（建议 `≥ 1.4.326`；使用 Claude Worker 实时插话需要较新 Orca，最低 `≥ 1.4.323`）、Python 3，以及你选择的执行 Agent（如 Claude Code 或 Kimi Code CLI）。

| 模块 | macOS / Linux | Windows |
|---|---|---|
| 三层规范模板、`guides/` 指南、消息分诊官与 `rotate.py`、6 个子代理 | 支持 | **支持**（纯 Python 脚本路径按 `Path` 处理） |
| 安装脚本 | `python3 scripts/apply_templates.py`（或 `.sh`） | **`python scripts/apply_templates.py`**（不依赖 Bash） |
| `project-memory` 插件 | 支持 | **支持**（含 Windows 路径与命令兼容） |
| 钉钉监听定制插件 + `dingtalk-watch` | 支持（`watch.py` 要求 `dev load`） | 代码已加 `windowsHide`/`CREATE_NO_WINDOW` 防黑框与 `.cmd` 兼容，但插件上游机制标注 Windows 未实测，装后按下方清单实测验证 |

### 第 1 步：安装配套插件（按需）
**A. 项目共享记忆插件 `project-memory`（推荐社区市场一键安装）**
```bash
orca plugin install liujungh.project-memory
# 或从 GitHub 源安装：orca plugin install liujunGH/orca-project-memory
# 按提示加 --approve <fingerprint> 重跑一次授权
```
插件 Worker 启动后自动同步 `~/.orca/project-memory/bin/pmem.mjs`（`index/search/read/save --expires`）。后台整理跨项目严格串行。未装此插件时 SOUL 自动跳过 pmem 段落。

**B. 钉钉直达监听定制插件 `dingtalk-copilot-direct`（仅需要钉钉监听时安装）**

这里有个关键机制必须二选一（与 `local.` 前缀有关）：
- **需要 `dingtalk-watch` / `watch.py` 命令行管理规则（含让 `消息分诊官` 自动挂规则）→ 必须 `dev load`**：
  `plugin dev request` 只接受 dev 方式加载的插件（key 为 `local.dingtalk-copilot-direct`）。
  ```bash
  git clone -b custom/direct-copilot https://github.com/liujunGH/orca-dingtalk-copilot.git
  cd orca-dingtalk-copilot
  orca plugin dev load "$PWD"
  # 按提示加 --approve <fingerprint> 重跑授权；确保官方 dws 已登录（Orca ≥ 1.4.311）
  ```
  想装稳定 tag 而非最新分支，可 `git checkout v0.2.1`（核心 `targetChatId`/到期/`excludePatterns`/`filtered`/`replay` 接口在 `v0.2.1` 已具备）。
- **只用面板手工管理规则、不用命令行 → 可直接正式安装 Release tag**：
  `orca plugin install liujunGH/orca-dingtalk-copilot@v0.2.1`（正式安装 key 不带 `local.` 前缀，`plugin install` 的实例面板操作不受 dev 限制；此时运行 `watch.py` 会明确提示你改用面板或 dev load）。
- **切换正式版前防双实例**：dev 目录加载的 key 和正式安装的 key 不同、**不会互相覆盖而是同时监听**。以后换正式安装前，先 `orca plugin dev unload <本地克隆目录>` 卸载 dev 实例，避免同一条钉钉消息被两个插件重复投递。加载后也不要在该克隆目录乱切到上游 `main` 分支（热重载会把代码换成无原子接口版本）。

### 第 2 步：一键安装共享指南、子代理与自写 Skills
```bash
# macOS / Linux
python3 scripts/apply_templates.py --install-kimi --install-skills --install-guides

# Windows（PowerShell 或 CMD）
python scripts/apply_templates.py --install-kimi --install-skills --install-guides
```
- `--install-guides`：写 `~/.orca/guides/` 4 个指南（已有同名文件先备份为 `.bak-<时间戳>`），**必装**（各 SOUL 与 `--spec` 首行都引用它）。
- `--install-skills`：写 `multi-agent-mode`、`blast-radius`、`deslop`、`dingtalk-watch` 到 `~/.agents/skills/`。所有 Bot/Worker 按 `~/.agents/skills/<name>/SKILL.md` 读取即可（若你用的运行时只自动发现自家目录下的 Skill，也可把 `~/.agents/skills` 下的子目录软链到 `~/.claude/skills/` 等目录）。
- `--install-kimi`：安装 6 个子代理文件到 `~/.kimi-code/agents/`（**Kimi 子代理文件是 Kimi 运行时格式**；如果你的 Bot 主控用 Claude Code，Claude 的 `Task` 子代理默认内置类型或可在 `~/.claude/agents/` 下另配，本包不强行往 `~/.claude/` 写文件）。`~/.kimi-code/AGENTS.md` 已存在时不覆盖。
- **全局规则文件适配（因主控 Agent 而异）**：
  - Kimi Code 主控：随包 `kimi/AGENTS.md` 放 `~/.kimi-code/AGENTS.md`；
  - Claude Code 主控：Claude 读 `~/.claude/CLAUDE.md`。你可手动把随包 `kimi/AGENTS.md` 内容复制进 `~/.claude/CLAUDE.md`，或在 `~/.claude/CLAUDE.md` 写一行 `@<全局规则文件绝对路径>`（Claude 原生 import 语法）。
- 压缩阈值 `kimi/config.snippet.toml` 仅对 Kimi Code 适用，手动合并进 `~/.kimi-code/config.toml` 即可（脚本不改任何 `config.toml`）。

### 第 3 步：在 Orca 创建 Bot 并应用角色模板
在 Orca UI 新建 Bot（或让规划师 `orca bot create --offer --agent claude --model '<你的模型ID>'` 发卡片），点 **Create bot** 后执行脚本（按 `bot.json` 里的 `name` 精确匹配目录）：

```bash
# macOS / Linux 用 python3；Windows 换成 python
python3 scripts/apply_templates.py --role planner --bot-name "规划师"
python3 scripts/apply_templates.py --role qa-reviewer --bot-name "质检官"
python3 scripts/apply_templates.py --role release-manager --bot-name "发布官"
python3 scripts/apply_templates.py --role daily-assistant --bot-name "日常助手"

python3 scripts/apply_templates.py \
  --role project-delivery --bot-name "订单交付" \
  --project-name "订单中心" \
  --backend-repo "/path/to/order-service" \
  --frontend-repo "/path/to/order-service-web"

# 高噪群分诊角色（本机有高噪大群需要过滤时建；脚本会顺带安装 sop.md、rotate.py 与 specs.example.md）
python3 scripts/apply_templates.py --role message-triage --bot-name "消息分诊官"
```

安全保证：覆盖 `SOUL.md`（及分诊官 `rotate.py`）前自动备份为 `.bak-<时间戳>`；**绝不覆盖**已有的 `MEMORY.md`、`sop.md`、`locks.md`；**绝不修改** `specs/` 下的真实轨道档案；绝不改 Orca 托管的 `AGENTS.md`/`CLAUDE.md`/`bot.json`。可用 `ORCA_BOTS_DIR`（及 `GUIDES_DIR`）环境变量指向临时目录先演练。

### 第 4 步：配置项目 Bot 与消息分诊官（按需）
1. **填项目独享 `./sop.md`**：在项目交付 Bot 目录里编辑首次生成的 `sop.md`（分支映射、授权群规则——**含真实群 ID 的 `sop.md` 切勿外发**）。
2. **Worker 默认模型入口**：如果你本机没有 Magpie 的 `group/cheap[1m]` 分组，编辑 `~/.orca/guides/project-bot-sop.md` §1 第一行，把 `--model 'group/cheap[1m]'` 换成你本机的便宜模型 ID（或在 Orca 配好同名分组）。
3. **向 `消息分诊官` 注册分诊轨道（在项目 Bot 会话里发一句话即可）**：例如让项目 Bot 用 `--chat new --type handoff` 向 `消息分诊官` 发注册单，写明「轨道名 `<track>`、目标 Bot 与当前 Chat ID、要挂载的群 CID 与放行/吞噪口径」；分诊官会自己建好 `./specs/<track>.md`、把规则挂到它新建的专有分诊 Chat，并回你分诊 Chat ID。以后项目 Bot 只接收 2~3 行摘要；**同一批任务追加「临时盯群里某人一句回复」等诉求也直接发消息给那个专有分诊 Chat**，由分诊官优先在原轨道档案 `./specs/<track>.md` 放行口径里落实（0 规则改动）；确因底层正则太窄漏消息时才用 `watch.py patch` 局部扩展正则/目标（保留原 `targets`/`targetChatId`），绝不另挂 `targetChatId` 不同的直连规则拆流。
4. **（可选）配置分诊官定期换壳自动化**：在 Orca 自动化里配一个工作日定时触发（如 `09:10`）绑定 `消息分诊官`，prompt 写「执行 `python3 skills/rotate-triage/rotate.py`，把达标轨道换壳，无需换壳则简短结束」；进阶可把 `python3 skills/rotate-triage/rotate.py --check-only` 挂为自动化 `precheck`（无轨道达标时退出码 1，0-token 不唤醒模型）。也可先在命令行用 `python3 <分诊官目录>/skills/rotate-triage/rotate.py --dry-run` 预览。

### 第 5 步（可选）：给常驻公共 Bot 配默认模型
```bash
orca agent models --agent claude   # 或你常用的 agent，查看可用 model ID
orca bot set --bot "质检官" --agent claude --model "<你的低成本或强推理模型ID>"
```

## 来源致谢与二次开发说明

- **Bot 三层规范、蓝本与安装脚本**：来自我自己的多后端项目实践与复盘沉淀。
- **`kimi/agents/` 与 `multi-agent-mode` Skill**：整理自本机子代理角色契约（Kimi 子代理格式在 `kimi/agents/`；多运行时适配文档在 `multi-agent-mode/references/`）。
- **`blast-radius` 与 `deslop` Skill**：借鉴社区工程规范理念整理的自用轻量版（带 `disable-model-invocation: true`）。
- **钉钉监听插件本体**：Fork 自上游 [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot)（MIT License，上游版权与许可声明完整保留），现已独立演进为 `dingtalk-copilot-direct` 定制版；动机与差异说明见 [`docs/fork-attribution-section.md`](docs/fork-attribution-section.md)。
- **Project Memory 插件**：独立自研项目共享记忆插件（社区市场 `liujungh.project-memory`，许可证 `LicenseRef-MITNC-1.0`，详见其仓库）。

## 许可与免责说明

模板与脚本可自由修改复用。`dingtalk-copilot-direct` 是非官方钉钉插件（基于官方 `dws` 能力），默认 `exec` 只唤醒不自动回群；请谨慎开启 `auto` 自动回复，并自行测试所在操作系统下的后台进程表现。
