---
name: dingtalk-watch
description: 按需增、查、删本机 Orca 钉钉实时监听规则（基于 Fork 版 local.dingtalk-personal-copilot 插件）。当任意 Bot 需要实时等待某个钉钉群或联系人的回复并直达唤醒当前 Chat，或由群消息分诊官管理公共群/告警群监听时使用；主动发钉钉消息仍走 dingtalk-chat (`dws chat +messages-send`)。
---

# DingTalk Watch（按需实时监听）

通过 `local.dingtalk-personal-copilot` 插件的原子热更新接口管理钉钉实时监听规则：**0-token 前置过滤 + 按范围增量热生效（零重启、不打断其他监听）+ `exec` 直达指定 Chat（0 废 Chat、发完即收）+ 到期自动停用回收**。

> 收发边界：本 Skill 只负责**实时收消息/唤醒**（默认 `mode=exec`，绝不自动往钉钉回消息）；需要**主动发消息/转达口信**时一律走 `dingtalk-chat`（`dws chat +messages-send`）。

## 分工约定

- **定向盯梢与专属群监听**：各 Bot（`my-project-bot`/`日常助手`）直接调用本 Skill 挂一条 `exec` + `--target-chat <当前ChatID>` 的实时监听（默认 48 小时自动过期，事完立刻 `remove`），命中直接唤醒当前 Chat，不建中转废 Chat。
- **配额保护**：全局共享最多 20 条规则 / 20 个监听范围。新增前先 `list` 一眼；任务结束第一时间 `remove`；不要再自建定时脚本轮询钉钉消息。

## 命令速查

脚本路径：`~/.agents/skills/dingtalk-watch/scripts/watch.py`

### 1. 查看所有监听规则与连接状态
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py list
```

> 插件定位与加载方式：`watch.py` 会通过 `orca plugin list` 自动识别插件 key（默认优先选 dev 实例），也可用 `--plugin-key` 或环境变量 `DINGTALK_COPILOT_PLUGIN_KEY` 指定。由于脚本底层走 `orca plugin dev request`，要求插件以 `orca plugin dev load` 开发目录方式加载（插件官方推荐方式）；若是 `plugin install` 正式安装的实例，脚本会给出提示，此时可直接在插件面板管理规则。

### 2. 新增 / 更新定向直达监听（热生效，不重启插件）
```bash
# 例 1：盯指定群里指定人关于某主题的回复，直达唤醒当前 Chat（默认 48h 过期）
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py add \
  --id 'demo_group_watch' \
  --name '导出联调盯梢-联调群' \
  --kind group \
  --targets 'cid...' \
  --senders 'openId1,openId2' \
  --match-mode regex \
  --pattern 'YTD|出货|部署' \
  --bot 'my-project-bot' \
  --target-chat '<当前ChatID>' \
  --ttl-hours 48 \
  --label 'cid...=APS联调沟通群'

# 例 2：盯指定联系人的单聊任意回复，直达当前 Chat
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py add \
  --id 'demo_dm_watch' \
  --name '导出联调盯梢-单聊' \
  --kind direct \
  --targets 'openId...' \
  --match-mode regex \
  --pattern '.+' \
  --bot 'my-project-bot' \
  --target-chat '<当前ChatID>' \
  --ttl-hours 48 \
  --label 'openId...=对方姓名'
```

- 长期规则可设 `--ttl-hours 0`（不过期），并按需选 `--session-mode continuous` 或 `--target-chat`。
- 禁止修改 `storage.json` 或对插件执行 `disable/enable`（会导致审批失效或中断他人任务）。

### 3. 事完即删（热回收监听范围）
```bash
python3 ~/.agents/skills/dingtalk-watch/scripts/watch.py remove --id 'demo_group_watch'
```
