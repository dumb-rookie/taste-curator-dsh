# 我选我爱 · taste-curator

每天按**你自己的**口味挑几条值得看的内容，而不是刷平台的「猜你喜欢」——选什么由你定。
**领域全部自定义**：第一次先定 5 个细分领域，之后随时增删、可加筛选条件；每条给一句事实、推荐理由、直达链接。不用打分：点开就算一票，存进信息库算强票。

DSH 与 WorkBuddy 通用：一个 `SKILL.md` + 一个零依赖 Python 脚本，无平台 API。

完整的产品说明见 [docs/product-intro.md](docs/product-intro.md)：它解决什么问题、能做什么、怎么做的。

## 安装

把整个 `taste-curator` 文件夹复制到任一技能根目录：

```
Windows   %USERPROFILE%\.dsh\skills\taste-curator\          （DSH）
Windows   %USERPROFILE%\.workbuddy\skills\taste-curator\    （WorkBuddy）
macOS/Linux  ~/.dsh/skills/  ~/.workbuddy/skills/
```

- WorkBuddy 侧用 frontmatter 里的 `display_name: 我选我爱` 做中文名，根目录 `_icon.png` 做图标（同图也在 `assets/icon.png`，可改 `assets/gen_icon.py` 重新生成）。
- DSH 侧只用 `name` + `description`，多余字段会被忽略——两边可以放同一份文件。
- 新开会话即可用。技能目录只放规则，**档案在 `~/.taste-curator`**，两个平台共用同一份数据。

## 五分钟上手

```bash
# 1) 建档案（空档案；第一次先定 5 个细分领域）
python scripts/curator.py init

# 2) 建 5 个自己的领域；也可以 init --domains "world:国际要闻,social:社会新闻,..." 一次建好
python scripts/curator.py domain add --key world --name 国际要闻 --k 2 --minutes 12
python scripts/curator.py domain add --key social --name 社会新闻
python scripts/curator.py domain add --key pet_hw --name 宠物智能硬件
python scripts/curator.py domain add --key glasses --name AI眼镜
python scripts/curator.py domain add --key piano --name 钢琴曲

# 3) 看自己的领域，之后随时 enable / disable / remove
python scripts/curator.py domain list

# 4) 加筛选条件（比如只要中文、20 分钟以内）
python scripts/curator.py filter add --domain world --text '只要中文；单条不超过 20 分钟'

# 5) 把最舍不得的 20 首歌存成 seeds.txt（每行「艺术家 - 标题」）
python scripts/curator.py ingest --domain piano --file seeds.txt --tags 器乐

# 6) 看今天该推几条、共多少分钟
python scripts/curator.py plan

# 7) 写卡片文案（事实/简介/为什么/留意），标记已推送，验链，再渲染成默认折叠的 digest
python scripts/curator.py card --id <id> --fact "…" --summary "…" --why "…" --look "…"
python scripts/curator.py delivered --ids <id>
python scripts/curator.py linkcheck --ids <id>
python scripts/curator.py digest --date 2026-12-14 --html

# 8) 用行为代替打分：点开记一票，存进信息库算强票（HTML 页面里可点按钮）
python scripts/curator.py open --pick 3
python scripts/curator.py save --pick 3

# 9) 展开第 3 条（默认也记一次打开）；只想看不记就加 --no-record
python scripts/curator.py show --pick 3

# 10) 一周后看打开率；换设备时导出档案
python scripts/curator.py week
python scripts/curator.py export --out backup.json
```

Windows 把 `python` 换成 `py -3`。档案目录可用环境变量 `TASTE_HOME` 改。
然后对这个 skill 说：「今天看什么」。

## 怎么说最有效

不用记命令，说人话：

- 「今天看什么」「每天 8:30 推一次」
- 「把这张歌单截图导进去」「这是我的收藏列表」
- 「只看新闻和播客」「加一个领域：木工」「关掉视频」
- 「新闻只要中文、20 分钟以内」「不推预售产品」
- 「打开第 3 条」「存第 3 条」「这条不对，别再推这类」
- 「这周我看了什么，准吗」「展开第 3 条」

## 领域：第一次先定 5 个，全部自定义

没有预置清单。**领域要写细**：不要「新闻」，要「社会新闻」「国际要闻」；不要「科技」，要「AI眼镜」「宠物智能硬件」。
第一次打开先给 5 个细分领域，之后随时增删；每个领域默认每天 2 条 / 12 分钟，五个正好 60 分钟。

## 按钮怎么工作

`digest --html` 会自动在本机 `127.0.0.1:8765` 拉起一个只本机可见的收藏服务；HTML 里每条事实旁的「存到信息库」按钮、点标题展开和点直达链接，都会在后台通知它，不用你再开一个网页。页面本身不显示这些记录逻辑；机制说明只写在这里（和 `docs/product-intro.md`）。

## 为什么不是「更大的推荐模型」

平台的推荐不是不聪明，是**目标不同**：它优化停留时长，你优化「这 40 分钟值不值」。更麻烦的是它替你决定了「你能看到哪些领域」——这就是信息囚笼的入口。

这里的做法很朴素：

- **领域可增删**：平台不让你选的那一层，这里就是一张表。
- **筛选条件**：只要中文、20 分钟以内、排除通稿——写成硬约束，每次都遵守。
- **默认折叠**：每条两行——第一行「标题 + 来源·日期·时长」，第二行「一句事实（≤40 字）+ 直达链接」；简介与理由收进详情，6 条一屏看完。HTML 页面里每条还带「存到信息库」按钮。
- **每个标签一个权重**：你能看见它**为什么**推，也能一句话推翻。
- **不用打分**：点开 = 一票、存进信息库 = 强票，明确说「别再推」才扣分；**没点开不算负分**。
- **信息库存起来**：存下来的条目会写成 markdown，放进 `~/.taste-curator/library/`。
- **每天名额固定**，推完就停——没有无限流可以刷。
- **探索位**（默认 15%）是故意保留的，并提前告诉你「这条我只有六成把握」。
- **直达链接**：点开就是内容，不用再搜一次。
- **旧文标「常青」**：7 月的报道如果形态比时效重要，会明说「看的是形态和定价」。

脚本负责记账和算分，模型负责找内容和写理由。数字不经过模型的手，所以校准才有意义。

## 目录

```
SKILL.md                  主文件：铁律、怎么说最有效、领域与筛选、流程
references/
  01-onboarding.md        冷启动：定 5 个领域、截图导入、标签树、访谈
  02-orchestration.md     角色分工、交接 JSON、总控裁决、质检
  03-cards.md             两层卡片、40 字砍法、理由好坏对照、链接规范
  04-domains.md           自定义领域的任务书写法（召回、标准、坑）
  05-model.md             权重公式、信号强度、门槛、校准、可调参数
  06-operations.md        每日/每周例程、定时任务、故障处理
  07-portability.md       DSH / WorkBuddy 差异、显示名与图标
scripts/curator.py        档案与隐式反馈引擎（标准库，3.8+）
docs/product-intro.md          产品说明：能做什么、怎么做
assets/                   图标（gen_icon.py 重新生成）
examples/                 格式示例
```

## 反馈与联系

- 邮箱：zebra2028@163.com
- 飞书：灵蚁软件 英东

有使用建议、发现 bug、或者想要一个新领域，欢迎直接说。

## 常见问题

**Q：一定要联网吗？**
不用。没网就只从你给的清单里选，卡片会标注「未做外部核验」；但仍必须有直达链接。

**Q：能只关注一个领域吗？**
能。只建那一个领域，或关掉其他领域，直接 `pick --domain <域标识>`。

**Q：域名能否中文？**
域标识用英文（`--key woodwork`），显示名随意（`--name 木工`）。

**Q：需要我打分吗？**
不需要。点开就算一票，存进信息库算强票；明确说「别再推」才算负分，没点开不扣分。

**Q：会不会越来越窄？**
每 7 天一个「出笼」建议（开一个新域）、每天 15% 探索位、30 天权重衰减、来源集中度监控，四道阀门一起挡回声室。
