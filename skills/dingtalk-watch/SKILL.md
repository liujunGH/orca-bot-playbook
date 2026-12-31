---
name: dingtalk-watch
description: 按需增、查、删本机 Orca 钉钉实时监听规则（基于 Fork 版 local.dingtalk-copilot-direct 插件）。当任意 Bot 需要实时等待某个钉钉群或联系人的回复并直达唤醒当前 Chat，或由群消息分诊官管理公共群/告警群监听时使用；主动发钉钉消息仍走 dingtalk-chat (`dws chat +messages-send`)。
---

# DingTalk Watch（按需实时监听）

通过 `local.dingtalk-copilot-direct` 插件的原子热更新接口管理钉钉实时监听规则：**0-token 前置过滤 + 按范围增量热生效（零重启、不打断其他监听）+ `exec` 直达指定 Chat（0 废 Chat、发完即收）+ 到期自动停用回收**。

> 收发边界：本 Skill 只负责**实时收消息/唤醒**（默认 `mode=exec`，绝不自动往钉钉回消息）；需要**主动发消息/转达口信**时一律走 `dingtalk-chat`（`dws chat +messages-send`）。

## 分工约定

- **直连仅限两类低噪场景（挂前先 `list` 查重防范围重叠）**：① 私聊 / 单聊回复（如同事私聊）；② 与当前批次任务及任何已有分诊轨道完全无关的一次性极短确认（短 `--ttl-hours`，事完立刻 `remove`）。直接调用本 Skill 挂 `exec` + `--target-chat <当前ChatID>` 直达当前 Bot Chat。
- **群消息与同一批任务 → 统一走 `消息分诊官`（以 `targetChatId` 唯一收口防分叉）**：项目群、联调大群、公共告警群等群消息，统一交 `消息分诊官` 降噪（新轨道向 `消息分诊官` 发 `--chat new --type handoff` 注册专有分诊 Chat；1 个项目目标 Chat = 1 个专有分诊 Chat），由分诊官挂规则到其专有 Chat 并只回 2~3 行真问题摘要。**同一批任务临时追加「盯群里某人一句回复」等诉求时，直接给该轨道已有的专有分诊 Chat 发消息微调口径并入原轨道，严禁在目标 Bot 另挂同群直连规则造成「一部分直连 Bot Chat、一部分进分诊官」的路由分裂**（插件每条消息只投递给一个胜出规则，同群重叠规则指向不同 `targetChatId` 会把同一批消息拆进两个 Chat；同群规则若确需属于不同轨道，过滤范围必须互斥不重叠）。
- **配额保护**：新增前先 `list` 一眼；任务结束第一时间 `remove`；不要再自建定时脚本轮询钉钉消息。

## 命令速查

脚本路径：`~/.agents/skills/dingtalk-watch/scripts/watch.py`

### 1. 查看监听规则与连接状态
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py list
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py list --bot '<Bot名>' --target-chat '<chatId>'
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py get --id '<规则ID>'
```
- `list` 支持按 `--bot`、`--target-chat` 过滤（`summary` 按过滤后结果统计）；`get --id` 精确输出单条规则 JSON，不存在退出非 0。

### 2. 新增 / 更新定向直达监听（热生效，不重启插件）
```bash
# 例 1：盯指定群里指定人关于某主题的回复，直达唤醒当前 Chat（默认 48h 过期）
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py add \
  --id 'demo_group_watch' \
  --name '联调群盯梢-示例' \
  --kind group \
  --targets 'cid...' \
  --senders 'openId1,openId2' \
  --match-mode regex \
  --pattern '需求|部署|进度' \
  --bot 'my-project-bot' \
  --target-chat '<当前ChatID>' \
  --ttl-hours 48 \
  --label 'cid...=示例联调群'

# 例 2：盯指定联系人的单聊任意回复，直达当前 Chat
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py add \
  --id 'demo_dm_watch' \
  --name '单聊盯梢-示例' \
  --kind direct \
  --targets 'openId...' \
  --match-mode regex \
  --pattern '.+' \
  --bot 'my-project-bot' \
  --target-chat '<当前ChatID>' \
  --ttl-hours 48 \
  --label 'openId...=对方昵称'
```

- 长期规则可设 `--ttl-hours 0`（不过期），并按需选 `--session-mode continuous` 或 `--target-chat`。
- 禁止修改 `storage.json` 或对插件执行 `disable/enable`（会导致审批失效或中断他人任务）。

### 3. 事完即删（热回收监听范围）
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py remove --id 'demo_group_watch'
```

### 4. 查看最近被本地拦截的消息
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py filtered
```

返回最近最多 50 条被内置默认屏蔽（`blockDeployBroadcast`：部署播报、合并部署成功变体、固定机器人纯成功通知、安全乱码）或规则 `excludePatterns` 拦截的本地记录，含 `reasonCode`（`deploy-broadcast` / `garbled-text` / `exclude-pattern`）、`canReplay` / `replayedAt` 状态；清空可在面板规则页「已本地拦截」区域操作。

### 5. 补投被误拦的消息

默认内置过滤为严格多特征 AND 匹配（宁漏勿杀），不会拦截正常讨论，且含故障词的部署卡片、带缺陷号或未 `@` 你本人 的局部乱码真问题都会放行；若仍误拦，用 `watch.py filtered` 查拦截记录，再执行 `watch.py replay <messageId>`（或 `--all` 补投全部未补投记录）将完整原文补投到对应规则当前目标会话。
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py replay '<messageId>'
```

### 6. Agent 自助补注册排除项（发现新固定模板噪音时）

- 当 Agent 在实际使用中发现某种固定模板机器播报/重复通知频繁命中规则且确认是无用噪音时，可自助注册排除项。
- 严禁用 1~2 个短关键词或纯人名拦截；必须从真实噪音原文挑 3~5 个固定结构特征（卡片头 + 固定标题结构 + 2~3 个固定字段名）组合成多特征正则（全部 AND 同时满足），例如：
  `消息\s*id[\s\S]{0,80}【[^】]+】\s*TEST 部署完成[\s\S]{0,200}\*\*项目\*\*[\s\S]{0,200}完成时间`
- 正则至少 16 个字符且至少包含两段具体字面特征或 `[\s\S]`/`.*`/`.+` 等串联分隔符（插件基础校验 ≥12 字）；`watch.py exclude add` 默认会拒绝单一短词、纯人名或明显过宽正则并提示构造示例，确需人工覆盖可显式加 `--force`；拿不准是否误伤时宁不拦。
- 用 `watch.py exclude add <ruleId> '<pattern>'`（也支持 `--id <ruleId> --pattern '<pattern>'`）注册、`watch.py exclude remove <ruleId> '<pattern>'` 撤销；只改该规则 `excludePatterns`，不动其他字段。


## 跨平台与插件定位补充（Playbook 通用版）
- `watch.py` 会自动通过 `orca plugin list` 查找 `dingtalk-copilot-direct` 插件 key（优先选 dev 实例），也可用 `--plugin-key <key>`（放子命令前后均可）或环境变量 `DINGTALK_COPILOT_PLUGIN_KEY` 指定。
- 底层走 `orca plugin dev request`，因此命令行管理要求插件以 `orca plugin dev load` 开发目录方式加载；若是正式 `plugin install` 实例，脚本会提示改用面板管理或改用 dev load，不会抛底层报错。
- 脚本已加 Windows 隐藏窗口参数（`CREATE_NO_WINDOW` + 隐藏 `STARTUPINFO`）与 `.cmd`/`.bat` 兼容，避免后台调用 `orca` 弹黑色 cmd 窗口；TTL 过期时间按本机时区计算。


### 7. 局部安全更新已有规则（`patch`，按需局部改通用字段）
> `add` 是**全量字段 upsert**（未传的 `--targets`、`--pattern` 等会按默认值覆盖原值！）。只想给已有规则改目标 Chat、改触发正则、追加监听目标、启停或续 TTL 时，用 `patch`——先 `list` 读原规则，只改你显式传入的字段，原 `kind`/`targets`/`targetChatId`/`excludePatterns`/`allowedSenders`/`priority`/`exclusive` 全部保留。注意边界：
> ① `patch` 支持 `--target-chat`（换目标 Chat）、`--bot`、`--name`、`--enable` / `--disable`、`--expires-at <ISO>` 或 `--ttl-hours <n>`（`--ttl-hours 0` 表示改为永久、清空到期时间）、`--dry-run`；`add` 与 `patch` 均支持 `--priority <整数>` 与 `--exclusive` / `--no-exclusive`（`add` 默认 `priority=0`、`exclusive=false`，`patch` 不传则保留原值）；仅 `allowedSenders`（限定发送人）仍需用 `add --senders` 或在面板设置（`patch` 不改 `allowedSenders`）；
> ② **投递前置校验**：`add` 与 `patch` 写入前都会本地调用 `orca bot chats --bot <effectiveBot> --all --json` 校验目标 Chat 属于规则 `bot` 名下且未关闭（不匹配/已关闭直接报错退出非 0）；规则 `bot` 与目标 Chat 所属 Bot 必须一致（例如 `消息分诊官` 名下的规则只能投 `消息分诊官` 的 Chat，不能投项目 Bot 的 Chat）。应急时才用 `--skip-chat-check`；
> ③ 插件**每条消息只投递给唯一胜出规则**（命中含 `exclusive: true` 的规则时按 `priority` 取最高者并跳过其余，否则按规则列表顺序取首条）。扩 `prefix`/`targets` 时不要吞并其他轨道的监听范围（否则会把对方消息抢走过来）；若确需在同群建「特定人专项规则」，用 `add --senders ... --priority 20 --exclusive` 显式配好优先级（先 `list` 核对现有规则 `priority`，既防被通用规则抢占，也防误抢通用规则原有放行）；
> ④ 分诊官处理「临时盯群里某人一句回复」时，优先改轨道档案 `./specs/<track>.md` 的语义放行口径（0 规则变更），`patch` 只用于确需扩底层规则覆盖面或换壳重绑目标 Chat 的场景：

```bash
# 换目标 Chat（换壳重绑；写入前自动校验 bot↔Chat 归属，可先 --dry-run）
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py patch   --id 'demo_group_watch'   --target-chat '<新ChatID>'

# 合并新主题正则（建议用括号分组并原正则保留，如 '(原正则)|(新主题1|新主题2)'）
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py patch   --id 'demo_group_watch'   --pattern '(原主题正则)|(新主题关键词)'

# 只给已有规则追加一个监听目标，不清空原 targets
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py patch   --id 'demo_group_watch'   --append-targets 'cid新群...'

# 调整已有规则的胜出优先级与独占开关（也可加 --no-exclusive 关闭独占）
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py patch   --id 'demo_group_watch'   --priority 20   --exclusive
```
