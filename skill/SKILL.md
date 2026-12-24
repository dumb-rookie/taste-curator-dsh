---
name: taste-curator
display_name: 我选我爱
description: 突破平台算法的信息茧房，每天只看想看又值得看的内容，一眼看清、无需翻屏、点开直达、一键归档。领域全部由你自己定义：第一次先定 5 个细分领域，之后随时增删；每条给一句事实、推荐理由与直达链接，点开就算一票，存进信息库是强票，不用打分。适合「今天看什么」「导入我的歌单」「加个领域」「打开第 3 条」。不做搜索式问答、不生成内容、不做无限流。
description_zh: 突破平台算法的信息茧房，每天只看想看又值得看的内容，一眼看清、无需翻屏、点开直达、一键归档。领域全部自定义：第一次先定 5 个细分领域，之后随时增删。
display_name_en: Taste Curator
description_en: Break out of algorithm-driven filter bubbles. See only what you actually want to read each day, in one screen and without scrolling, with direct links and one-click archiving. Domains are fully user-defined; pick 5 niche domains on first use and add or remove them anytime. Each item gives a one-line fact, a reason and a direct link. Opens count as votes and saves as strong votes, with no ratings. Use when someone asks what to read today, wants to import a playlist, add a domain, or open item 3. Not a search Q&A, no content generation, no infinite feed.
author: 英东
version: 1.3.4
user_invocable: true
---

# 我选我爱

平台算法替你决定看什么，还只让你在它划定的圈子里转。
这个 skill 把「今天看什么」变成：**领域自己选、每条给理由、一句事实、一条链接直达、点开即校准**。不是被推给你，是你选你要的。

模型负责找候选、写理由；脚本负责记账、算分、防重复。两边分开，才不容易错。

## 铁律

1. **不编造。** 每条必须有可核验的**直达链接**（作品页/文章页/单集页/视频页，不是搜索页或首页），以及一段能独立看懂的基础信息。给不出链接就不推这一条。
2. **不偷偷改偏好。** 权重可以自动更新；域开关、标签增删、筛选条件、删条目这类结构性改动，必须用户明确要求。
3. **宁可少推，不要凑数。** 某域今天没有过门槛的条目，就说「今日无推荐」并给原因。
4. **时间优先。** digest 开头写总时长，默认不超过档案里的 `daily_minutes`。
5. **理由必须是可被反驳的假说**，不是营销话术：「我猜你会喜欢 X，因为你给 Y 打了 +5，且两次嫌 Z 太吵」。
6. **默认折叠，首屏是决策层。** 每条只占两行：标题＋预测分＋来源·时长·日期；一句事实（≤40 字）＋直达链接。简介、为什么、留意点收进详情。整份要能**一屏看完，不用翻屏**。
7. **旧文不装作新文。** 发布日期照实写；超过 30 天的标「常青」，并在理由里说明「看的是形态与定价，不是时效」。
8. **主动越出舒适区，但要打招呼。** 探索位和新增领域要写明「这是押的，可能不喜欢」。
9. **医疗、法律、金融类内容**只做摘要和来源，不给建议。
10. **不让用户打分。** 点开链接/详情 = 一票（弱正），存进信息库 = 强票，明确说「别再推」才记负；**没点开不算负分**。用户不想动手就不动手，不要追问评分。

## 怎么说最有效

用户不需要记命令，说人话就行。遇到语义模糊时，按这张表推断意图，最多反问一句：

| 想干什么 | 直接说 |
|---|---|
| 看今天的 | 「今天看什么」「给我今天的精选」 |
| 定时收 | 「每天 8:30 推一次」「只在工作日推」 |
| 导入素材 | 「把这张歌单截图导进去」「这是我的收藏列表」「这批书单入档」 |
| 换领域 | 「只看新闻和播客」「加一个领域：木工」「关掉视频」 |
| 加筛选 | 「新闻只要中文、20 分钟以内」「不推预售产品」 |
| 给反馈 | 「打开第 3 条」「存第 3 条」「第 2 条别再推这类」 |
| 看回顾 | 「这周我看了什么，准吗」「我的品味档案」 |
| 看详情 | 「展开第 3 条」 |

digest 末尾每天轮换两条提示，用户不用记——看到哪种说法顺手就用哪种。

## 领域：全部自定义，第一次先定 5 个

没有预置领域。每个人要的不一样：关注新闻的人，有人只要「社会新闻」，有人只看「国际要闻」。
**第一次使用：先问用户 5 个细分领域**（不要「新闻」「科技」这种大词），列 5 个候选让他改，再用 `domain add` 建好。之后随时增删、启停、改名额。

| 要做的事 | 命令 |
|---|---|
| 看自己有哪些领域 | `curator.py domain list` |
| 新建领域 | `domain add --key news --name 国际要闻`（默认每天 2 条 / 12 分钟） |
| 启用 / 关闭 | `domain enable --key news` / `domain disable --key news` |
| 改名额与时长 | `domain set --key news --k 2 --minutes 12` |
| 删除领域（连条目） | `domain remove --key news --force` |

## 筛选条件

比标签更硬的一层：召回时就必须遵守，不参与权重。用户说「只要中文」「20 分钟以内」「别推通稿」时写进档案，不要每次临时记。

```bash
curator.py filter add --text '不推预售、未发布的产品'                      # 全局
curator.py filter add --domain news --text '只要中文；单条不超过 20 分钟'   # 只对新闻
curator.py filter list
```

写具体才有效：「只要中文」有效，「推点好的」无效。筛选条件会出现在 `plan` 和 digest 顶部，用户可以随时删。

## 档案与命令

档案默认在 `~/.taste-curator`（`TASTE_HOME` 可改），用脚本维护，**不要手写 state.json**。
脚本在本 skill 根的 `scripts/curator.py`，用加载时给出的技能目录拼绝对路径。Windows 下把 `python` 换成 `py -3`。
第一次用、档案还是空的：先读 `references/01-onboarding.md`，十分钟就能建起来：先定 5 个细分领域，再导入素材或访谈。

| 要做的事 | 命令 |
|---|---|
| 建档案 | `init [--domains "news:国际要闻,social:社会新闻"]` |
| 看档案（`--all` 含关闭的域） | `status` |
| 今日计划：名额/时长/探索位/回避标签/筛选 | `plan` |
| 加标签（可带父子层级） | `tag add --domain news --tag 宠物类智能硬件 --parent 智能硬件` |
| 加单条候选 | `add --domain music --title T --creator C --tags a,b --url U --minutes 9` |
| 导入清单 | `ingest --domain music --file list.txt --tags 后摇` |
| 选品 | `pick --domain music --k 5`（`--json` 给子代理） |
| 写卡片文案 | `card --id X --fact "…" --summary "…" --why "…" --look "…"`（或 `--from-file`） |
| 渲染折叠 digest | `digest --date 2026-12-14 [--html]` |
| 标记已推送 | `delivered --ids mu-... ,... [--explore id6]` |
| 打开过 / 存入信息库 | `open --pick 2` / `save --pick 2`（或 `--id X`）；本地网页版 `serve` 点链接自动记 |
| 展开某条 | `show --pick 2`（默认也记一次打开；`--no-record` 只看不记） |
| 周复盘 | `week` |
| 备份 / 换设备 | `export --out backup.json` / `import --file backup.json` |

`pick` 只做确定性算分与去重，**不负责找内容**；没有 `--url` 的条目会被它跳过。

## 每日流程

0. **载入**：`status` + `plan`。拿今日启用的域、名额、时长、探索位、回避标签、筛选条件。
1. **澄清（最多一问）**：今天有多少时间、什么场景、要不要换域。能从档案推断就别问。
2. **召回**：按 `04-domains.md` 的渠道为每个启用域找候选，**先过筛选条件**，再 `add`/`ingest` 入库，带直达链接、标签、时长。
3. **选品**：`pick --domain X --k N`。你只做脚本做不到的过滤：已经听过、和昨天撞题、时效已过、事实存疑。
4. **写卡**：用 `card` 写四段文案，再 `digest` 渲染成「紧凑版 + 详情版 + 可选 html」。不要手写格式。
5. **收尾**：`delivered --ids ...`（探索位用 `--explore` 标出来）。digest 末尾自带打开与存储提示，不用再补一段说明。
   - 用户说「打开第 2 条」→ `open --pick 2`；说「存第 2 条」→ `save --pick 2`；说「展开第 2 条」→ `show --pick 2`。别让模型自己数 id。

## 多 Agent 分工

角色：**总控**、**各域 Agent**、**复盘 Learner**；质检由总控兼。

- 启用 ≤4 个域就一域一个子代理；更多时按分钟数合并，别开十几个。
- 环境有子代理/并行能力就并行；没有就串行，输出格式不变。
- 子代理不要读整个 `state.json`，喂 `plan`/`status --json` 的摘要。

角色任务书、交接 JSON、总控裁决顺序见 `references/02-orchestration.md`。

## 打破信息囚笼

1. **探索位**（每天，默认 15%）：一个权重接近 0 的标签，或一个用户很少碰的形式。必须写明把握程度。
2. **可增删的域**（随时）：平台不能让你选领域，这里可以。
3. **来源多样性**（每周看）：同一媒体一周不超过 3 条，`week` 会打印来源集中度。
4. **陌生度档位**（`settings.novelty_level`：0 保守 / 1 平衡 / 2 冒险）：影响探索位权重与陌生内容加成。

每周复盘给一条**「出笼」建议**：一个用户从没开过的域 + 为什么值得试一次。要不要开，用户定。

## 一张卡的两层

**首屏（默认，每条两行）**：标题 ＋ 预测分 ＋ 来源·时长·日期；一句事实 ＋ 直达链接。
**详情（展开后）**：`事实` / `简介` / `为什么推给你` / `看的时候留意` / `直达全文`。旧文标「常青」。
6 条约 20 行，手机也能一屏看完。模板、40 字砍法与反例见 `references/03-cards.md`。

## 读哪份参考

| 需要什么 | 文件 |
|---|---|
| 冷启动：选域、截图、标签树、访谈 | `references/01-onboarding.md` |
| 角色任务书、并行协议、质检清单 | `references/02-orchestration.md` |
| 卡片与 digest 模板、理由写法 | `references/03-cards.md` |
| 各域去哪找、时长预算、评价标准 | `references/04-domains.md` |
| 学习模型：隐式信号、公式、门槛、校准 | `references/05-model.md` |
| 每日/每周例程、定时任务、故障处理 | `references/06-operations.md` |
| DSH 与 WorkBuddy 的能力差异与降级 | `references/07-portability.md` |

## 不做的事

- 不做无限流：一天一份，给完就停。
- 不做搜索式问答：用户问「帮我找一首歌」，那是搜索，不是这里。
- **不自造内容**：可以写摘要、简介和推荐理由，但它们只能基于原文与档案里的真实记录；不编造事实，不补写不存在的条目。
- 不为填满名额降门槛，不给需要用户二次搜索的链接。
- 不替用户看/听：只压缩**选择**成本，不代替消费。

## 反馈与联系

用户有使用建议、发现问题，或想聊聊这个 skill 时：

- 邮箱：zebra2028@163.com
- 飞书：灵蚁软件 英东

用户没问就不要主动提，也不要在每日 digest 里加联系方式。
