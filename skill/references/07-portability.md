# 在 DSH 和 WorkBuddy 之间通用

这个 skill 只有三样东西：一个 `SKILL.md`、一组 `references/`、一个零依赖的 Python 脚本。**不调用任何平台 API，不注册工具，不依赖钩子**。所以它在两边行为一致，档案也能共用。

## 安装

两个平台都是「技能目录 = 一个含 SKILL.md 的文件夹」，路径不同：

| 平台 | 用户级路径 | 项目级路径 |
|---|---|---|
| DSH | `~/.dsh/skills/taste-curator/` | `<项目>/.dsh/skills/` 或 `<项目>/.agents/skills/` |
| WorkBuddy | `~/.workbuddy/skills/taste-curator/` | 插件包内的 `skills/` |

- Windows 上 `~` 就是 `C:\Users\<你>`。
- 两个目录都放一份同样的内容即可；**档案不在技能目录里**，所以两边看到的是同一份品味数据。
- 放进去后新开会话就会出现在技能目录中（DSH 会自动监听目录变化）。

## 显示名与图标（WorkBuddy 需要，DSH 忽略）

WorkBuddy 的技能列表读 frontmatter 里的 `display_name`，图标读技能根的 `_icon.png`。DSH 只读 `name` 和 `description`，其余字段一律忽略。

已验证的依据：DSH 的 skill-filesystem 用通用 YAML 解析取整个 frontmatter 对象，随后只读它认识的几个键（`name`/`description`/`whenToUse`/`metadata`/`disable-model-invocation`/`user-invocable`）；只有当出现 `disableModelInvocation`、`modelInvocable`、`userInvocable` 这三个**旧驼峰名**时才会报错丢弃。所以下面这些写法在 DSH 里安全：

```yaml
display_name: 每日精选        # WorkBuddy 列表显示名
description_zh: …            # WorkBuddy 中文简介
version: 1.0.0
user_invocable: true         # 驼峰 userInvocable 才会被 DSH 拒绝，下划线安全
```

图标放两处，内容相同：`_icon.png`（WorkBuddy 读）和 `assets/icon.png`（源文件）。改图标跑 `python assets/gen_icon.py`，它会同时写这两处。

DSH 侧没有技能图标这个概念，多出来的文件只是被忽略。

## 能力映射

写提示词时用左列的通用说法，不要用某个平台的工具名：

| 通用能力 | DSH | WorkBuddy |
|---|---|---|
| 子代理 / 并行任务 | `subagent` 等子代理工具 | Task / Agent 类工具 |
| 读图（截图） | 多模态读取图片 | 同 |
| 联网检索 | `web_search` / `web_fetch` | 同类工具 |
| 定时任务 | `schedule_create`（rrule） | 「定时任务」 |
| 读写本地文件 | 文件工具 / shell | 同 |

## 降级矩阵

少哪个能力，就按这列的办法退：

| 缺什么 | 怎么办 |
|---|---|
| 没有子代理 | 串行跑各启用域，格式不变；每个域结束立刻 `add` 落盘 |
| 不能读图 | 让用户把歌单复制成文本；或只导入手打的 10 条 + 标签 |
| 不能联网 | 只从用户给的清单里选，卡片标注「仅基于你提供的素材，未做外部核验」；质量下降要明说 |
| 不能定时 | 用户每天发一句「今日精选」，其余流程不变 |
| 不能写文件 | 直接在对话里输出 digest；把 `--home` 指到可写目录，或改用 `TASTE_HOME` |
| 没有 python | 只能手工作业：让模型直接读 `state.json` 并口头维护。不推荐，权重容易算错 |

## 两边不要混用的东西

- **不要**在 SKILL.md 里写死工具名或参数格式——换平台就废。
- **不要**用平台的会话存储保存档案；用文件，这样才能跨设备、跨产品。
- **不要**依赖 `allowed-tools`、hooks、`context: fork` 这类某一家才有的 frontmatter 字段。本 skill 只声明 `name` 与 `description`，两边都认。
- **不要**把 Python 脚本改成需要 pip 依赖的版本。标准库够用，装依赖是跨平台协作的税。

## 共用一份档案的好处

在 DSH 里建档案、导歌单，在 WorkBuddy 里点开/收藏，反过来也行——因为档案是 `~/.taste-curator/state.json`。

两边同时写会冲突（后写的覆盖先写的），所以：

- 日常只在一个平台操作（打开/收藏），另一个平台只读（生成 digest）。
- 或者用 `TASTE_HOME` 指向一个云同步目录，但**不要**在两个平台同时开着写。

## 验证清单

装完后分别确认四件事：

1. 新会话里能在技能列表看到 `taste-curator`，描述里含「每日策展」。
2. 让它跑 `python <技能目录>/scripts/curator.py status`，能返回档案或提示 `init`。
3. `init` 之后 `status` 四个域都显示「启用」。
4. 让它生成一条 digest，检查是否有时长、理由、链接、打开与存储提示四样。
