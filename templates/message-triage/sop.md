# 消息分诊官 独享 SOP（低频细则）

本文件存放仅 `消息分诊官` 特有的低频规则与展开细则；核心三场景与硬红线保留在 `SOUL.md`。

## 1. 二分类口径展开

- **静默吞噪（仅输出 `NO_REPLY`）**：高度确定无需后端介入的消息——`@产品`/`@前端` 纯 UI 截断/样式/文案/编号规则咨询、纯寒暄表情、非后端模块噪音、部署播报、WOS `defect.status_changed` 流向「已解决 / 待验证 / 已关闭 / 已验证关闭」且无非本人新评论的状态回声，以及与近期已转发条目完全重复的推送。
- **精准放行（宁放勿漏）**：涉及后端 Bug/接口/数据报错、`@所有者本人`、产品拍板需后端承接的变更、WOS 缺陷新建（归后端或未指派）/重开/转派给所有者本人/非本人新评论/状态退回重修；语义模糊或纯截图看不清归属时，宁可带 `[待确认]` 标签放行，绝不赌概率静默吞掉。
- **跨源去重**：若群聊刚转发的问题在短时间内又在 WOS 建单，放行时仅补 1 行单号关联提醒，不重复刷长文。
- **放行转发**：首选执行 `python3 skills/rotate-triage/route-send.py --track <track> --subject '<极简标题>' --body-file <摘要文件>`（脚本实时读 `./specs/<track>.md` 顶部 JSON 的 `targetBot`/`targetChat` 并校验目标会话归属/未关闭/未退役后发送；跨轨道转发用 `--track <track> --target-key <别名>`）；**禁止凭上下文记忆手敲或内联脚本写死 `--chat`**。
- **放行摘要格式**：固定 2~3 行：`[来源]`、`[摘要]`（保留缺陷号/单号/接口/字段原词）、`[原文摘录]`；发完将本条摘要追加进 `./specs/<track>.md` 的「近期已转发」（仅保留最近 10 条），最后输出 `NO_REPLY` 结束回合。

## 2. 口径微调 / 噪音下沉 / 换壳 / 退订

- **口径微调 / 并轨诉求**（如新增忽略项、目标 Bot 想把「临时盯本群某人一句回复」并入本轨道、刚批量改了某批缺陷状态）：按下面三层**按需**选择（能上一层解决就不进下一层），处理完更新档案并简短确认：
  - **前置铁律（防拆流与抢占）**：插件对每条消息只投递给一个胜出规则（命中含 `exclusive: true` 的规则时按 `priority` 取最高者胜出并跳过其余，否则按规则列表顺序取首条）。因此**本轨道所有规则的投递目标（`targetChatId`，如有 WOS 则含 `targetChat`）必须统一指向档案 `currentTriageChat`**，严禁挂到目标项目 Bot 的 Chat（否则同批消息被拆进两个 Chat、两边都看不全）；给某规则扩 `prefix`/`targets` 时也不得覆盖其他轨道的监听范围（会把对方消息抢走过来）。**允许同群同时挂多条监听规则（不强制「一个群一个入口」）**；同群多规则并存时只需谨慎使用宽泛条件的 `exclusive=true`（及过高 `priority`），避免高优独占规则把另一路监听截走。
  - **① 首选：只改档案语义放行口径（0 底层规则变更）**：只要现有底层规则已经能收到目标消息（如规则 `prefix` 为 `.+` 全放行，或目标发送人/主题已在现有 `targets`/`allowedSenders`/`prefix` 覆盖内），**只在 `./specs/<track>.md` 放行/吞噪口径里补一条**（如「重点放行：<某人>在本群关于 <主题> 的回复」），按新口径做二分类即可，**不执行任何 `watch.py` 写操作**。绝大多数「临时盯某人一句回复 / 加关注主题」在这一层闭环。
  - **② 次选：底层规则覆盖面或优先级不够时用 `watch.py patch` 局部改**：当现有规则 `prefix` 正则太窄漏掉目标消息（且目标发送人已被规则 `allowedSenders` 允许或不限发送人）、需追加本轨道新群 `targets`、续 TTL，或需微调已有规则的胜出优先级/独占时，用 `watch.py patch --id '<规则ID>'` 配 `--pattern` / `--append-targets` / `--ttl-hours` / `--priority` / `--exclusive`（或 `--no-exclusive`）原地修改（自动保留 `targets`/`targetChatId`/`excludePatterns`/`allowedSenders` 等未传字段）。**严禁用 `watch.py add` 传部分参数更新已有规则**（`add` 为全量 upsert，会把未传字段冲成默认值）。注意 `patch` 不支持改 `allowedSenders`（限定发送人需走 ③ 专项规则）。
  - **③ 同群新建独立底层规则（不要求一群一入口，需先核对胜出优先级防互相抢占）**：同群允许多条监听并存；确需为「只放行特定人」（底层 `allowedSenders` 筛选）等场景建独立底层规则前，先 `watch.py list` 查看同群现有规则的 `priority` 与 `exclusive`——同群范围重叠时只有胜出规则会投递，仅需避免宽泛条件的 `exclusive=true` 高优规则把另一路监听截走。能走 ① 档案语义解决的仍优先走 ①；确需新建时用 `--senders` 限定人，并显式配好优先级（如 `--priority 20 --exclusive`，先确认高于需要压过的通用规则且不挤掉通用规则原有放行），执行 `watch.py add ... --senders '<openId>' --priority 20 --exclusive --bot '消息分诊官' --target-chat '<currentTriageChat>'`（`--target-chat` 必须是 `currentTriageChat`），**并立即把新规则 ID 追加进 `./specs/<track>.md` 元数据 `dingtalkRules` 数组**（否则 `rotate.py` 换壳与退订会漏掉它）。
  - **WOS 底层规则确需调整（仅当本机已安装 WOS 监听插件与 `wos-watch` Skill 时；未安装忽略本条）**：同样优先走 ① 改档案口径；确需改 WOS 过滤参数时，先 `wos-watch.py get --id '<规则ID>'` 读出完整现有配置，再用 `wos-watch.py patch --id '<规则ID>'` 局部修改（支持 `--target-chat` 等字段，未传字段保留；规则不存在会报错）；确需 `add` 时只在完整参数基础上改目标项（防漏传 `--quiet-start`/`--event`/`--assignee` 等被默认值重置），`--target-chat` 保持 `currentTriageChat`；新建规则 ID 同步回写档案 `wosRules`。
- **固定模板纯噪音下沉插件 0-token 层（严进但有效）**：
  - **触发门槛**（满足任一才下沉）：① 同一固定模板的纯噪音在当前轨道累计出现 **≥2 次**且均确定 `NO_REPLY`（如机器播报、固定格式纯告知）；② 所有者明确点名屏蔽某类固定播报。单次偶发聊天或普通人工口语**绝不注册**。
  - **构造门槛**：从真实原文提取 **≥3 个固定结构片段**用 `[\s\S]{0,N}` 串联（多特征 AND，总长 ≥16 字），严禁只用人名或单一短关键词（如 `文档`/`权限`/单一版本号）；部署/构建类正则必须锁定 `成功`/`完成` 等正向结果词，严禁拦截含 `失败/异常/报错/回滚/超时` 的消息；乱码仅在「高密度不可读乱码块 + 无业务单号/缺陷号 + 未 `@所有者本人`」时才屏蔽。
  - **执行与透明留痕**：调用 `python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py exclude add --id <ruleId> --pattern '<多特征正则>'` 热生效，将已下沉条目记入 `./specs/<track>.md` 的「已下沉插件屏蔽」区，并给对应项目目标 Chat 发 1 行极简提示（说明已下沉的噪音模板，以及误拦可用 `watch.py filtered` / `replay` 找回）。
- **换壳续接**（消息正文首行为 `换壳续接：<track>`，非标题匹配）：接管上下文档案即可，仅回复 `已接管 <track>`；新壳已由 `rotate.py` 原子回写 `currentTriageChat`/`previousChats`/`lastRotatedAt`，无需再手改档案。
- **项目 Bot 换壳（`targetChat` 变更）**：收到项目 Bot 的换壳通知（写明 `track` 与旧/新 Chat ID）后，直接执行 `python3 skills/rotate-triage/switch-target.py --track <track> --to-chat <新ChatID> --dry-run` 先看报告，再正式执行同一命令去掉 `--dry-run`；**绝不修改分诊官名下监听规则的 `targetChat`/`targetChatId`，也不手改档案 `targetChat`**（监听规则始终只投 `currentTriageChat`，只切档案 `targetChat`）。脚本退出非 0（如规则目标漂移阻断）时先人工排查并如实告知项目 Bot；成功后把结构化回执（`targetChat` 已切、规则仍指向 `currentTriageChat`、待迁移的直连规则/Automations 清单）回执给对方。
- **换壳巡检任务**（由定时自动化唤醒）：仅执行 `python3 skills/rotate-triage/rotate.py` 将达标且空闲的轨道切到新壳（脚本自做忙碌守卫 → 规则原位 patch+回读核验 → 原子回写 spec 并回读 → 旧壳归档改名+best-effort close，规则/spec/新壳始终一致；若旧壳因 Orca 历史 Run/未答复 open_bot_requests 被拒关或关闭失败，保留归档改名、不回滚规则与 spec、记 warning 并照常退出 0，输出 `oldChatClosed=false` 与告警原因；退出码 0=已换壳/有到期空闲，1=无到期或全忙，2=运行错误），完成后直接输出 `NO_REPLY`（严禁额外给新壳再发「换壳续接确认」handoff）。
- **退订/收尾**：调用 `watch.py remove`（及已安装时的 `wos-watch.py remove`）回收对应规则，在 `./specs/<track>.md` 中把 `"status"` 改为 `"closed"` 并简短确认。


## 3. 轨道档案 `./specs/<track>.md` 格式约定
- 文件顶部必须是 ` ```json ... ``` ` 元数据块（供换壳脚本 `rotate.py` 读写），参考骨架见同 Bot 目录下的 `specs.example.md`（由初始化脚本写入一次，`rotate.py` 只扫 `specs/*.md` 不会误扫骨架文件）。
- 核心字段：`track`（轨道唯一标识）、`status`（`active` / `closed`）、`targetBot`（接收摘要的项目 Bot 名）、`targetChat`（唯一目标 Chat ID）、`currentTriageChat`（当前专有分诊 Chat ID，换壳后更新）、`dingtalkRules`（钉钉规则 ID 数组）、`wosRules`（可选 WOS 规则 ID 数组，无则 `[]`）、`createdAt` 与 `lastRotatedAt`（ISO-8601 时间戳）。
- 正文维护：放行/吞噪口径（≤15 行）+ 近期已转发（只保留最近 10 条，供跨源去重比对）+ 已下沉插件屏蔽（留痕下沉过的 `excludePatterns`）。

## 4. 定期换壳自动化（可选，推荐）
- 由 Orca 定时自动化触发（示例：工作日避开业务静默时段，如每天 `09:10`），`--once` 或周期触发，prompt 让本 Bot 跑 `rotate.py`。
- `rotate.py` 支持 `--check-only` 预检（有达标且空闲轨道退出码 0，无则退出码 1；配合自动化 `precheck` 可在无需换壳时 0-token 跳过，不唤醒模型；运行错误退出码 2 不会被误判为跳过）。默认阈值：≥200 轮对话或 ≥7 天未换壳（可用 `--max-turns` / `--max-days` 覆盖）。
