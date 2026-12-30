# 钉钉监听独立定制版的「为什么做这个插件」与出处说明

> 背景更新（2026-12-27 起）：本体系最初 Fork 自 `wds980312/orca-dingtalk-copilot`（MIT License），曾向上游提交 PR #2；后因直达唤醒场景差异明确、上游未及时合并，已正式转为**独立定制插件 `dingtalk-copilot-direct`（钉钉个人副驾驶（直达定制版））**，仓库 `liujunGH/orca-dingtalk-copilot`，发行分支 `custom/direct-copilot`，正式发行 tag 用标准 `vX.Y.Z`（首个独立正式版 `v0.2.1`），不上社区插件市场。上游 PR #2 原样保留不强推。MIT 合规要点：仓库 `LICENSE` 继续完整保留原作者 `wds980312` 的版权与许可正文，README 首段注明 Fork 来源与你的改动差异。

## 中文说明段落（放 README 开头）

本插件基于上游 [`wds980312/orca-dingtalk-copilot`](https://github.com/wds980312/orca-dingtalk-copilot)（MIT License，版权归原作者 `wds980312` 所有，完整版权与许可见 `LICENSE`）二次开发。

- **上游定位**：个人消息 AI 回复副驾驶（把钉钉消息交给 Bot 起草，再以你本人名义回复钉钉，带 AI 标识）。
- **本定制版定位**：**0-token 规则前置过滤 + 直达指定 Bot 当前 Chat 唤醒器**，服务多项目并行开发中「等某群/某人回复推进编码联调」的场景，默认 `mode=exec` 只唤醒、不以本人身份自动回群。
- **核心增量**：
  1. `targetChatId` 直达指定 Chat 且发完即收（不建中转新会话、不丢当前上下文、不长时间占用会话锁）；
  2. `expiresAt` / TTL 规则到期自动停用并释放监听范围，原子热更新增删规则不重启其他项目的监听；
  3. 合盖休眠唤醒后自动重建监听、断线 5 分钟后低频探活自愈；
  4. 本地多特征「宁漏勿杀」噪音预过滤（部署播报、固定模板机器人通知等）、`excludePatterns` 规则级排除、`filtered` 查询与 `replay` 误拦补投（多特征 AND + 防宽泛校验）；
  5. 配套 `dingtalk-watch` 命令行 Skill 与「消息分诊官」专有分诊 Chat 高噪过滤工作流。

## 清单元数据与社区目录说明
- 独立插件 `id: "dingtalk-copilot-direct"`，`name: "钉钉个人副驾驶（直达定制版）"`。
- 按所有者当前决定，**不挂 `orca-plugin` GitHub Topic、不注册社区目录**；通过 GitHub Release tag 发行。
- 安装方式区分：`watch.py` 底层走 `plugin dev request`（只支持 dev 加载插件），需命令行管理时必须本地 clone 后 `orca plugin dev load`（插件 key 为 `local.dingtalk-copilot-direct`）；只用面板管理规则可正式安装 Release tag（正式安装 key 不带 `local.` 前缀，脚本会检测并给出提示）。
