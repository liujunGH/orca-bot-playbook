```json
{
  "track": "demo-track-uat",
  "status": "active",
  "targetBot": "my-project-bot",
  "targetChat": "<绑定的目标ChatID>",
  "currentTriageChat": "<当前专有分诊ChatID>",
  "dingtalkGroup": "<钉钉群CID占位>",
  "dingtalkRules": ["demo_track_group"],
  "wosRules": [],
  "createdAt": "<ISO时间戳>",
  "lastRotatedAt": "<ISO时间戳>"
}
```

## 放行 / 吞噪口径（示例轨道）
- 监听源：填写你监听的群或流说明。
- 放行：涉及后端 Bug、接口/数据报错、`@` 所有者本人、需后端承接的业务变更；语义模糊时带 `[待确认]` 放行（宁放勿漏）。
- 吞噪（`NO_REPLY`）：纯 UI 样式/文案咨询、寒暄表情、纯部署成功播报、与近期已转发重复的推送。
- 跨源去重：同一问题已在群聊转发、短时间内又建缺陷单时，只补 1 行单号关联提醒。

## 放行投递方式
- `orca orchestration send --to 'bot:my-project-bot' --chat '<目标ChatID>' --type handoff --subject '<极简标题>' --body '<2~3行摘要>'`
- 摘要固定：`[来源]`、`[摘要]`（保留单号/接口/字段原词）、`[原文摘录]`。

## 近期已转发
<!-- 仅保留最近 10 条摘要 -->

## 已下沉插件屏蔽
<!-- 记录下沉到 watch.py exclude 的多特征正则及时间 -->
