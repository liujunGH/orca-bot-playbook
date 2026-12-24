# Orca 多 Bot 协作体系 Playbook（角色分层 · Worker 续跑 · 记忆分层 · 插件增强）

这是一套在真实后端研发场景里跑通并迭代出来的 Orca Bots 使用体系：既包含角色分工与调度方法论，也包含可直接落地的 `SOUL.md` 模板、Kimi Code 自定义子代理、自写 Skills 和配套开源插件。

> 本包所有模板均已脱敏：不包含任何个人姓名/工号、钉钉群 ID、内部仓库绝对路径、真实测试单号、登录凭据或个人聊天记忆。项目名（如 `订单中心` / `order-service`）仅为示例占位。

## 1. 为什么做这套体系（动机与来源说明）

这不是把官方配置重新抄一遍，而是我在用 Orca 同时推进多个后端项目版本开发时，被真实效率瓶颈逼着一步步改出来的工作流：后端口径严谨、联调等回复碎片化、多版本并行容易撞环境，而 AI 模型请求又贵又慢。我的目标只有一个——**让便宜的模型底座把确定性流程跑完，把贵模型和人脑只花在真正的业务决策和跨边界排障上**。

直接拿默认模板建多个 Bot，很快就会撞上四个具体的坑：
1. **过度保守空转**：Orca 新建 Bot 默认带 `I start by reading and reporting only.`，范围很明确了还在反复请示只读汇报；不传 `--agent` 创建时还会继承发起者当前的 Agent（比如规划师用 Antigravity，建出来的新 Bot 全变成 Antigravity）。
2. **Worker 越开越多、重复扫仓**：每个小任务都新开 Worker、新建 worktree，互不知道上下文；或者绕到后台 CLI 派单，在 Orca 面板看不见进度也续跑不了。
3. **跨项目串味与记忆污染**：一个质检 Bot 聊多个项目，把 A 项目的临时口径当成 B 项目的规则；凌晨自动整理（Tidy-up）把一次性任务进度写进长期记忆。
4. **群消息轮询烧 token / 中转套娃**：为了等同事一句回复挂定时轮询，或者所有消息先进「消息中枢」再二次转派，链路长、上下文断档。

## 2. 核心架构与角色分层

```text
所有者（你）
  ├── 规划师（Planner）          体系架构、蓝本维护、新 Bot 初始化闭环、跨 Bot 协调规划
  ├── 项目交付 Bot（Project）     每个业务后端一个极薄 Bot：「1 项目 = 1 交付 Bot」，统筹版本开发/Git 闭环/联调
  │     └── Orca 原生 Worker ── 内部一层子代理（multi-agent-mode + 6 个自定义角色，按需并发）
  │           ├── 同线索优先 dispatch:<id> 续跑，不重扫全仓
  │           └── 并行写代码才临时开 new-child worktree，合并干净后回收
  ├── 质检官（QA，公共横切）      只读代码盲审 + TEST 实跑验收；一单一 --chat new，绝不存单项目记忆
  ├── 发布官（Release，公共横切） 后端发布触发 + 环境锁校验 + 前台有界就绪核验；0 套娃
  └── 日常助手（Personal）        个人碎事/工具配置/一次性脚本；与正式业务仓和发布流程隔离
```

**可选角色：消息分诊官（`templates/optional-triage/`）默认不需要。**
- 定向盯梢（等某群/某同事回复推进当前任务）：由钉钉监听插件 + `dingtalk-watch` Skill 直接挂 `exec` + `targetChatId` + `ttl-hours` 规则，**0-token 过滤后直达当前项目 Bot 的 Chat**，事完自动过期或手动删除——这条链路里完全不需要「消息中枢」中转。
- 只有当你有**跨项目归属不清的公共群或生产告警群**，需要先统一降噪、聚线索再 handoff 给不同项目 Bot 时，才建可选的 `消息分诊官`。

### 关键设计取舍
- **5 条硬红线 + 6 条放权规则**：只锁死前端直改、生产写操作/发布、强推/绕钩子、未授权外部发言、单测冒充实跑/泄密；其余本地可逆改动、秒级只读自查、明确范围内执行一律放开。
- **Worker 当搭档而非一次性筷子**：同版本衔接任务用 `orca orchestration send --to dispatch:<id>` 续跑；只有真并行写码、跨仓、换模型或需独立盲审视角才新开 Worker。
- **两层记忆物理隔离**：
  - Bot 自己的 `MEMORY.md`：只记跨任务稳定的个人协作偏好/硬约定，顶部写**无日期「记忆边界」行**防止 Tidy-up 清掉或写入临时状态。
  - 项目共享技术记忆（`orca-project-memory` 插件）：存在 `~/.orca/project-memory/<项目>/`，按仓库隔离，Worker 开工 `pmem.mjs index` 查索引、`worker_done` 前按防错门槛 `save`，质检官只读避假 Bug。零 MCP、无常驻进程、不碰 `AGENTS.md`。
- **成本控制**：调度/质检/发布等常驻 Bot 底座配低成本模型（`orca bot set --model`），Worker 默认 `--agent kimi` 吃默认模型，所有者点名强模型时先查 `orca agent models` 再指定 `--agent <agent> --model <id>`；Kimi Code 自动压缩阈值调到 `0.75`（约 75% 上下文再压缩，减少长会话丢现场）。

## 3. 目录内容清单

| 路径 | 内容 | 来源与说明 |
|---|---|---|
| `docs/blueprint.md` | 脱敏通用版 v3 蓝本（红线、放权、Worker 续跑、模型路由、新建 Bot 闭环） | 原 `bot-blueprints.md` 去业务/个人绑定版 |
| `templates/project-delivery/` | 项目交付 Bot `SOUL.md` + `MEMORY.md` + 空白 `locks.example.md`（含 `{{...}}` 占位符） | 通用化自 APS/SMS 交付 Bot |
| `templates/qa-reviewer/` | 质检官 `SOUL.md` + `MEMORY.md` | 直接脱敏通用化 |
| `templates/release-manager/` | 发布官 `SOUL.md` + `MEMORY.md`（发布工具解耦为按项目 Skill/SOP） | 不再绑死单一内部平台 |
| `templates/planner/` | 规划师 `SOUL.md` + `MEMORY.md`（脚本自动附带蓝本到其 `memory/`） | 规划师角色通用版 |
| `templates/daily-assistant/` | 日常助手 `SOUL.md` + `MEMORY.md` | 日常助手通用版 |
| `templates/optional-triage/` | 可选消息分诊官模板 + `routing.example.yaml`（空白身份） | 仅跨项目公共群场景选用 |
| `kimi/agents/*.md` | 6 个 Kimi 子代理角色：`wide-explorer` / `bounded-worker` / `complex-worker` / `browser-tester` / `risk-reviewer` / `image-reader` | 与 `--spec` 里的角色名一一对应 |
| `kimi/AGENTS.md` | 全局规则（禁计划模式、子代理编排、工程规范） | 无个人信息，已校验 |
| `kimi/config.snippet.toml` | 自动压缩阈值 `compaction_trigger_ratio = 0.75` 片段 | 只含非敏感片段，绝不含 API Key |
| `skills/multi-agent-mode/` | 多代理委派 Skill（含各运行时适配文档） | 自包含目录（非软链） |
| `skills/dingtalk-watch/` | `dingtalk-watch` Skill（`SKILL.md` + `scripts/watch.py`） | 配合钉钉监听 Fork 插件做直达监听 |
| `scripts/apply_templates.py` + `apply-templates.sh` | 跨平台（Python）与 Bash 两版模板应用脚本（按 `bot.json` 的 `name` 匹配目录、自动备份、不覆盖已有记忆） | 见下方用法 |

**刻意没有打包的内容**：各 Bot 现有的 `MEMORY.md` 记忆条目、`memory/journal/`、`locks.md` 里的在途锁记录、`state/` 运行状态、`routing.yaml` 里的真实个人身份、含预设账号凭据的内部 Skill、以及绑定公司内网的 WOS/DB 查询 Skill。

## 4. 复刻落地步骤

### 前置要求与平台支持
- 基础要求：已安装 Orca（≥ 1.4.248；项目记忆插件要求 ≥ 1.4.248，钉钉插件要求 ≥ 1.4.311）与 Kimi Code CLI（`kimi`），以及 Python 3（跑安装脚本用）。
- 官方钉钉 `dws` CLI（**仅在使用钉钉监听时需要**，且需已登录）与浏览器 Skill（如 `ego-browser`，可选）不影响核心编排。

| 模块 | macOS / Linux | Windows |
|---|---|---|
| 全部 Bot `SOUL.md` / `MEMORY.md` 模板、6 个 Kimi 子代理、多 Agent 编排 | 支持 | **支持**（模板与提示词跟操作系统无关） |
| 安装脚本 | `python3 scripts/apply_templates.py`（也可用原 `apply-templates.sh`） | **`python scripts/apply_templates.py`**（纯 Python 跨平台，不依赖 Bash） |
| 项目记忆插件 `project-memory` | 支持 | **支持**（插件源码已适配 Windows `%APPDATA%` 路径与 `.exe/.cmd` 命令解析） |
| 钉钉实时监听插件 + `dingtalk-watch` | 支持（本分支推荐 `dev load`） | **代码具备跨平台条件，但上游未实测**：可执行文件解析已适配 `PATHEXT` 优先找 `dws.exe`（原生二进制可直接运行），休眠唤醒检测用的是纯 JS 定时器漂移（跨平台通用）。唯一差异是作者标注了 `Windows is unverified`、停止监听时 Windows 为硬杀子进程（直接子进程无孤儿句柄风险，影响很小）。我们的 Fork 分支与 `watch.py` 已补齐 Windows 子进程隐藏控制台窗口参数（`windowsHide` / `CREATE_NO_WINDOW`，遇到 `.cmd`/`.bat` 自动经隐藏 `cmd` 调用，不弹黑窗口）。Windows 用户**可以安装试用**，按下方验证清单实测通过后再正式使用 |

### 第 1 步：安装配套插件（按需）
**A. 项目共享记忆插件 `orca-project-memory`（公开仓库，正式安装即可）**
```bash
orca plugin install liujunGH/orca-project-memory
# 按提示加上 --approve <fingerprint> 重跑一次授权
```
该命令会安装仓库最新的 `vX.Y.Z` 版本 tag（当前为 `v1.0.0`）。安装后插件 Worker 首次运行会把 `pmem.mjs` 自动同步到 `~/.orca/project-memory/bin/pmem.mjs`，SOUL 模板里引用的正是这个路径。若后续社区插件市场已完成收录，也可直接在 Orca 插件市场搜 `Project Memory` 安装。

**B. 钉钉实时监听插件 Fork 版 `orca-dingtalk-copilot`（仅需要钉钉监听时安装）**
随包的 `dingtalk-watch/scripts/watch.py` 通过 Orca CLI 的 `plugin dev request` 与运行中的插件 worker 通信（Orca CLI 目前仅对 **dev 目录加载** 的插件开放此入口，正式 `plugin install` 的插件会被 CLI 拒绝；规则由 worker 内存态维护，外部脚本也不应绕过接口直改存储文件）。因此命令行管理规则请按插件官方 README 以 **dev 目录**方式加载：
```bash
git clone -b feat/direct-chat-and-atomic-rules https://github.com/liujunGH/orca-dingtalk-copilot.git
cd orca-dingtalk-copilot
orca plugin dev load "$PWD"
# 按提示加上 --approve <fingerprint> 重跑一次授权，并确保官方 dws 已登录
```
> 注意：必须用 `feat/direct-chat-and-atomic-rules` 分支（包含直达 Chat、到期停用、原子规则热更新等能力）；上游 default 分支的 v0.1.6 tag 不含这些规则接口。我们已把这些能力作为 PR 提交给上游作者审查（见 `https://github.com/wds980312/orca-dingtalk-copilot/pull/2`）；若未来上游正式版本合并了这些能力，可直接换装上游社区原版插件。`watch.py` 会自动发现插件 key（支持 `--plugin-key` 或 `DINGTALK_COPILOT_PLUGIN_KEY` 覆盖）；若你用 `plugin install` 正式安装了插件，也可直接打开 Orca 的「钉钉个人副驾驶」面板在界面上管理规则（面板不受 dev 限制）。面板侧主动回复遵循插件默认的 `【AI助手回复，非本人】` 标识。

**Windows 用户 `dev load` 后的 5 步快速验证清单**：① 确认 `dws` 已登录（能正常执行 `dws contact` 类查询命令）；② 打开「钉钉个人副驾驶」面板确认插件状态正常无报错；③ 在一个测试群挂一条 `mode=exec` 的测试规则并启动监听，看规则行状态是否变为 `ready`；④ 用小号或同事账号在测试群发一条命中关键词的消息，确认当前 Chat 被唤醒收到；⑤ 停用该规则，确认监听状态停止。以上全部通过即可正常使用 `dingtalk-watch` 直达监听；若第②或第③步报错，把面板诊断信息反馈给 Fork 分支排查，不影响其他 Bot 模板使用。
> Windows 小贴士：如果 Bot 在 Windows 上自己写 Node 脚本调后台命令（如 `dws`、`git`、`orca`），记得给 `spawn`/`exec` 加上 `windowsHide: true`，否则后台进程默认会弹出黑色 cmd 窗口。


### 第 2 步：安装 Kimi 子代理、全局规则与自写 Skills
```bash
# macOS / Linux
python3 scripts/apply_templates.py --install-kimi --install-skills

# Windows（PowerShell 或 CMD）
python scripts/apply_templates.py --install-kimi --install-skills
```
（用 Bash 的环境也可以继续跑 `./scripts/apply-templates.sh`，两个脚本逻辑与保护规则完全一致。）
> Kimi Code 用户直接用脚本装进 `~/.kimi-code/agents/` 的 6 个角色文件即可，无需运行 `multi-agent-mode/scripts/sync-agent-roles.py`（那是给装有 ZCode/Claude/Codex 等多运行时环境批量同步用的）。

然后手动把 `kimi/config.snippet.toml` 里的 `[loop_control]` 片段合并到 `~/.kimi-code/config.toml`（脚本刻意不改你的 `config.toml`，避免碰模型供应商和密钥配置）。

### 第 3 步：在 Orca 中创建 Bot（必须走 UI 卡片确认）
在 Orca 界面手动新建 Bot，或让已有的规划师 Bot 发起创建卡片：
- **显式指定 Agent 为 `kimi`**（例如规划师派卡片时必须 `orca bot create --offer --agent kimi`，否则会继承发起者的 Agent）。
- 所有者在卡片上点击 **Create bot** 完成创建。

### 第 4 步：把脱敏模板应用到对应 Bot
按 Bot 在 Orca 里的**实际名称**执行（脚本会读 `~/.orca/bots/*/bot.json` 找到真实目录，不关心目录叫 `bot-3` 还是别的）：

```bash
# macOS / Linux 用 python3；Windows 把开头的 python3 换成 python 即可
python3 scripts/apply_templates.py --role planner --bot-name "规划师"
python3 scripts/apply_templates.py --role qa-reviewer --bot-name "质检官"
python3 scripts/apply_templates.py --role release-manager --bot-name "发布官"
python3 scripts/apply_templates.py --role daily-assistant --bot-name "日常助手"

# 项目交付 Bot：按你的项目替换名称和仓库路径（以下仅为示例）
# Windows 示例：--backend-repo "D:/work/order-service" --frontend-repo "D:/work/order-service-web"
python3 scripts/apply_templates.py \
  --role project-delivery --bot-name "订单交付" \
  --project-name "订单中心" \
  --backend-repo "$HOME/work/order-service" \
  --frontend-repo "$HOME/work/order-service-web"
```
没有前端目录的纯后端项目，省略 `--frontend-repo` 即可（会自动写成纯后端占位说明）。

脚本的安全保证：
- 覆盖 `SOUL.md` 前自动备份为 `SOUL.md.bak-<时间戳>`；
- **绝不覆盖**目标已有的 `MEMORY.md`、`locks.md` 和 `routing.yaml`（首次缺文件时才写入空白模板）；
- **绝不修改** Orca 托管的 `AGENTS.md`、`CLAUDE.md`、`bot.json`；
- 可用 `ORCA_BOTS_DIR` 环境变量指向临时测试目录先演练（Windows PowerShell 用 `$env:ORCA_BOTS_DIR="D:/temp/test-bots"`）。

### 第 5 步（可选）：给公共 Bot 设置低成本底座模型与钉钉监听
```bash
# 查看可用模型 ID 后，给常驻 Bot 设置低成本默认模型
orca agent models --agent kimi
orca bot set --bot "质检官" --agent kimi --model "<你的低成本模型ID>"
orca bot set --bot "发布官" --agent kimi --model "<你的低成本模型ID>"
```
- 项目 Bot 需要等某人回复时，直接引用 `~/.agents/skills/dingtalk-watch/SKILL.md` 用 `watch.py add --target-chat <当前ChatID> ...` 挂直达监听。
- 项目 Bot 若需要把消息主动发到钉钉群，默认保持关闭；确有长期固定联调群需要授权发言时，由你在该 Bot 的 `SOUL.md` 里自行补充**你自己群 ID 的授权段落**（本模板刻意不预置任何真实群 ID）。

## 5. 备选：用 Orca 原生通道单独分享 Skill 或文档

如果你只想分享某几个 Skill 或这篇 README，而不发整个仓库：
- **分享 Skills**：在 Orca `Settings → Share Skills` 开启权限后，执行：
  ```bash
  orca skills share --skill multi-agent-mode --skill dingtalk-watch --bundle-name "Orca Bot Multi-Agent Kit"
  ```
  会生成一个非公开链接，对方打开即可查看和安装（前提是对方已在 `~/.agents/skills/` 发现这些 Skill）。
- **分享架构说明文档**：`orca artifacts share README.md` 可发布成 Markdown 在线链接。

## 6. 来源致谢与二次开发说明

把出处讲清楚，既是对原作者的尊重，也方便你按需裁剪：

- **Bot 分层、蓝本与初始化脚本**：来自我自己的多项目后端协作实践总结与去保守化改造，通用化为本包模板。
- **`kimi/agents/` 与 `multi-agent-mode` Skill**：整理自我本机长期使用的子代理角色契约（已适配 Kimi Code、Codex、Claude、OpenCode 等多运行时），`kimi/agents/` 下的文件是其中 Kimi Code 可直接加载的形态，不依赖 Codex 目录。
- **`dingtalk-watch` Skill**：我为监听插件的原子规则接口写的命令行薄封装（`watch.py`），不含上游插件本体代码。
- **钉钉实时监听能力**：来自上游 [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot)（MIT License）及其二开分支，上游插件本体版权归 `wds980312` 所有。本分支增加直达 Chat、规则到期回收、原子热更新与休眠自愈的动机说明，见 [`docs/fork-attribution-section.md`](docs/fork-attribution-section.md)。
- **项目共享记忆插件**：`orca-project-memory` 为独立自研插件（LicenseRef-MITNC-1.0，许可证条款以仓库为准）。

## 7. 许可与免责说明

- 模板与脚本以宽松方式自由修改复用，使用前请自行检查是否符合你所在团队的安全与合规要求。
- `orca-project-memory` 与 `orca-dingtalk-copilot` 各自遵循其仓库内声明的 License（后者为非官方钉钉插件，基于官方 `dws` 能力，不隶属钉钉或 Orca；`watch.py` 默认 `exec` 只读唤醒模式，请谨慎开启自动回群 `auto` 模式）。
