# 给钉钉监听 Fork 仓库用的「为什么做这个分支」段落（草稿）

> 用法：把下面中文段落贴到 Fork 仓库 `README.zh-CN.md` 开头（标题下方），英文段落贴到 `README.md` 开头；保持根目录 `LICENSE` 完整保留原作者 `wds980312` 版权与 MIT 许可正文不动。若上架社区目录，同时建议把 `orca-plugin.json` 里的 `name`/`description` 改成能体现 Fork 定位的名称（见文末建议）。

---

## 中文段落（贴 `README.zh-CN.md`）

> ### 为什么有这个分支（上游致谢与差异说明）
>
> 本仓库 Fork 自 [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot)（MIT License，版权归原作者 `wds980312` 所有，完整许可与版权见 `LICENSE`）。上游把「钉钉个人消息 → Orca Bot 起草/自动回复 → 以本人身份发回钉钉（带 AI 标识）」做得很完整。
>
> 我做这个分支不是因为上游不好用，而是我在用 Orca 多项目 Bot 协作开发时，遇到一个**不同形态**的刚需：
> 1. **我要的是「唤醒正在干活的 Bot」，不是「替我回钉钉消息」**：联调时项目 Bot 经常需要等某个群或某同事的一句回复才能继续改代码/验证。我希望命中关键词后直接把消息原文注入该 Bot **当前正在用的那个 Chat**（`targetChatId`）让它接着干活，而不是新建一个孤立的新会话（上下文丢失），更不是让 AI 以我本人的名义去回群（有误发风险）。
> 2. **临时盯梢必须自动过期**：等一个联调回复通常只值几小时，等完就作废。所以我给规则加了 `expiresAt` 和 `--ttl-hours`，到期自动停用并释放监听范围，避免规则越攒越多、监听进程一直挂着。
> 3. **改规则不能重启插件、打断别的监听**：多项目并行时，A 项目加一条盯梢不应该把 B 项目正在进行的监听踢下线。因此补了原子热更新接口（`bridge.upsertRule` / `bridge.removeRule`）和对应的 `dingtalk-watch` 命令行脚本，外部可以热插拔规则而不手改存储文件。
> 4. **合盖休眠后监听要能自己恢复**：Mac 合盖带出门再打开是常态，补了唤醒后的重连与低频探活自愈。
>
> 因此本分支的默认安全边界也收窄为 **`mode=exec` 只唤醒、不自动回群**（主动发消息交回给各 Bot 经我明确授权后调官方 `dws` 执行并回读回执）。
> 若上游后续合入了直达会话与到期规则等能力，我会优先回归上游版本；也欢迎上游按 PR 吸收这些改动。

---

## 英文段落（贴 `README.md`）

> ### Why This Fork Exists (Upstream Credit & Differences)
>
> Forked from [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot) (MIT License, copyright `wds980312`; see `LICENSE`). The upstream project is a full-featured personal copilot that turns DingTalk IM messages into Orca Bot drafts and replies back to DingTalk under your own name with an AI badge.
>
> I built this branch for a different job in my multi-project Orca Bot workflow — **waking an in-flight coding Bot, not replying to DingTalk on my behalf**:
> - **Direct delivery to an existing chat (`targetChatId`, `mode=exec`)**: during integration work, a project Bot often just needs one teammate's reply to unblock its next step. Matching messages are delivered straight into that Bot's current Chat so it resumes with full context, instead of spawning isolated topic chats or auto-replying to the group.
> - **Self-expiring rules (`expiresAt` / TTL)**: temporary watches should die on their own once a joint-debugging question is answered, releasing listener scopes instead of accumulating stale rules.
> - **Atomic rule hot-update handlers (`bridge.upsertRule` / `bridge.removeRule`)**: adding or removing one project's watch must not restart the plugin or drop another project's live listeners, paired with a small CLI wrapper (`dingtalk-watch` / `watch.py`).
> - **Reconnect & liveness self-healing after macOS sleep/wake.**
>
> By default this branch narrows the safety boundary to **wake-only, never auto-reply to groups**. If upstream adopts direct-chat delivery and expiring rules, I plan to converge back to upstream.

---

## 配套清单元数据建议（避免与上游混同，降低“像搬运”的观感）

如果要作为独立社区插件上架（走独立非 Fork 仓库路线），`orca-plugin.json` 建议同步改这几项：

```json
{
  "id": "dingtalk-direct-watch",
  "name": "钉钉直达监听（Fork 增强版）",
  "version": "0.1.0",
  "description": "基于 wds980312/orca-dingtalk-copilot (MIT) 二次开发：专注 0-token 规则过滤、直达指定 Bot Chat 唤醒、到期自动回收与原子热更新。",
  "publisher": "liujunGH",
  "author": {
    "name": "liujunGH",
    "url": "https://github.com/liujunGH"
  },
  "repository": "https://github.com/liujunGH/<你的独立仓库名>"
}
```

- 仓库 `description` 与 README 顶部**首句**就写明 `Fork of wds980312/orca-dingtalk-copilot (MIT)`，让别人在目录列表里一眼看到出处和差异，反而是加分项（原创定位 + 清晰出处），不会显得像抄袭。
- 截图和 `cover`：如果沿用上游截图，建议在截图说明里注明界面布局继承自上游；更好是后续换成体现「直达 Chat / TTL 规则字段」的界面截图。
