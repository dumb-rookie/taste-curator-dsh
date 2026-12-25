#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""taste-curator — 个人品味策展的档案与隐式反馈引擎（纯标准库，DSH / WorkBuddy 通用）。

模型负责「找候选、写理由」，脚本负责「记账、算分、防重复」。分开做，两边都不容易错。

领域全部自定义：第一次用先定 5 个细分领域，之后随时增删、启停、改名额。

子命令
  init                 创建档案（可选 --domains "key:名称,key:名称"）
  status               档案摘要
  domain list|add|rm|enable|disable|set   管理信息域
  tag add|rm|list|set  兴趣标签与权重
  add                  加入一个候选条目
  ingest               从文本清单批量导入（歌单截图 OCR 结果等）
  plan                 今日计划：名额、时长、探索位、回避标签
  pick                 按权重选品（确定性算分，不负责找内容）
  delivered            标记已推送
  open / save / dismiss   隐式反馈：打开记一票、存入信息库算强票、明确不要才记负
  library              看信息库
  serve                本地网页版（点链接自动记打开，按钮存储）
  linkcheck            在当前网络检查直达链接能不能打开
  week                 近 7 天复盘数据

档案默认在 ~/.taste-curator ，可用环境变量 TASTE_HOME 或全局参数 --home 覆盖。
所有文件 UTF-8；状态写盘为「临时文件 + 原子替换」，并保留上一版 .bak。
"""

import argparse
import datetime as dt
import json
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):          # Windows 控制台默认 GBK，直接 print 中文会炸
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

VERSION = 4

# 隐式反馈：不要求用户打分。
# 点开 = 标题吸引了注意力，算一票，但只是弱票（标题好点开不等于内容好）；
# 存进信息库 = 强票；主动说「别再推」= 负票。没点开不算负分。
SIGNAL_WEIGHT = {
    "open": 0.4,
    "save": 1.0,
    "dismiss": 1.0,
}


LEGACY_SOURCE_DOMAINS = {"news", "forum", "academic", "finance", "design"}


def custom_spec(key, name, k=2, minutes=12, prefix=None, diversity="creator", tag_cap=2,
                enabled=True):
    """自定义领域的默认规格：标签和维度留空，等用户或助手补；默认 2 条 12 分钟。"""
    return {"name": name or key, "prefix": prefix or (key[:3] or "dm"),
            "k": k, "minutes": minutes, "enabled": enabled, "tags": [], "dims": [],
            "diversity": diversity, "tag_cap": tag_cap}

DEFAULT_SETTINGS = {
    "daily_minutes": 60,
    "explore_ratio": 0.15,
    "novelty_level": 1,          # 0 保守 / 1 平衡 / 2 冒险：影响探索位与陌生度加成
    "min_pred": 0.0,
    "duplicate_days": 30,
    "source_cap_per_week": 3,    # 同一来源每周最多几条，防单一媒体占满
    "host_cap_per_day": 2,       # 同一天同一家媒体最多几条（source 型域用）
    "require_url": True,         # 没有直达链接的条目不进推送
    "fact_max": 40,              # 首屏「一句事实」的字数上限：超过就该砍，首屏不是正文
    "filters": [],               # 全局筛选条件（自然语言硬约束，例如「只要中文，排除通稿」）
}
NOVELTY_BONUS = {0: 0.2, 1: 0.5, 2: 0.9}


# ---------------------------------------------------------------- 基础工具

def today() -> dt.date:
    return dt.date.today()


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def home_dir(override=None) -> Path:
    if override:
        return Path(override).expanduser().absolute()
    env = os.environ.get("TASTE_HOME")
    if env:
        return Path(env).expanduser().absolute()
    return Path.home() / ".taste-curator"


def state_path(home: Path) -> Path:
    return home / "state.json"


def load_state(home: Path) -> dict:
    p = state_path(home)
    if not p.exists():
        sys.exit(f"没有找到档案：{p}\n先运行：python scripts/curator.py init")
    try:
        state = json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        sys.exit(f"档案不是合法 JSON：{p}（{e}）。可从 {p}.bak 恢复。")
    before = state.get("version", 1)
    state = migrate(state)
    if state.get("version", 1) != before:
        try:
            save_state(home, state)      # 读完就落盘，避免反复迁移
        except OSError:
            pass
    return state


def save_state(home: Path, state: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    p = state_path(home)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if p.exists():
        try:
            p.replace(p.with_suffix(".json.bak"))
        except OSError:
            pass
    tmp.replace(p)


def dwidth(s: str) -> int:
    """终端显示宽度（中文按 2 格算），用于对齐。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in str(s))


def pad(s: str, width: int) -> str:
    return str(s) + " " * max(0, width - dwidth(s))


def fmt_w(w: float) -> str:
    return f"{w:+.2f}"


def fmt_pred(p: float) -> str:
    return f"{p:+.1f}"


# ---------------------------------------------------------------- 域

def new_domain_state(key: str, spec: dict, enabled=None) -> dict:
    tags = {}
    for tag, parent in spec["tags"]:
        if parent and parent not in tags:
            tags[parent] = {"w": 0.0, "n": 0.0, "last": None, "parent": None}
        tags[tag] = {"w": 0.0, "n": 0.0, "last": None, "parent": parent}
    return {
        "name": spec["name"],
        "prefix": spec["prefix"],
        "enabled": spec.get("enabled", False) if enabled is None else enabled,
        "k": spec["k"],
        "minutes": spec["minutes"],
        "diversity": spec.get("diversity", "creator"),
        "tag_cap": spec.get("tag_cap", 2),
        "filters": [],
        "tags": tags,
        "dims": {d: {"w": 0.0, "n": 0.0, "last": None} for d in spec["dims"]},
    }


def default_state(domains=None) -> dict:
    """domains: [(key, name), ...]；不传就是空档案（第一次用先定 5 个领域）。"""
    d = today().isoformat()
    doms = {}
    for key, name in (domains or []):
        doms[key] = new_domain_state(key, custom_spec(key, name), enabled=True)
    return {
        "version": VERSION,
        "created": d,
        "settings": json.loads(json.dumps(DEFAULT_SETTINGS)),
        "domains": doms,
        "items": [],
        "events": [],
    }


def migrate(state: dict) -> dict:
    """v1（四域写死）→ v2（域可配置）→ v3（多样性与标签上限分域设置）。"""
    if state.get("version", 1) < 2:
        for key, dom in state.get("domains", {}).items():
            dom.setdefault("name", key)
            dom.setdefault("prefix", key[:3] or "dm")
            dom.setdefault("k", state.get("settings", {}).get("default_k", {}).get(key, 2))
            dom.setdefault("minutes", 12)
            dom.setdefault("enabled", True)
        for k, v in DEFAULT_SETTINGS.items():
            state.setdefault("settings", {}).setdefault(k, v)
        state["settings"].pop("default_k", None)
        state["version"] = 2
    if state.get("version", 1) < 3:
        for key, dom in state.get("domains", {}).items():
            legacy_source = key in LEGACY_SOURCE_DOMAINS
            dom.setdefault("diversity", "source" if legacy_source else "creator")
            dom.setdefault("tag_cap", 0 if legacy_source else 2)
            dom.setdefault("filters", [])
        state["version"] = 3
    if state.get("version", 1) < 4:                 # 打分 → 隐式反馈（打开/收藏/不感兴趣）
        for it in state.get("items", []):
            it.setdefault("opens", 0)
            it.setdefault("opened_on", None)
            it.setdefault("saved_on", None)
            it.setdefault("dismissed_on", None)
        state["version"] = VERSION
    state.setdefault("settings", {}).setdefault("filters", [])
    for it in state.get("items", []):
        it.setdefault("minutes", 0)
        it.setdefault("published", "")
        for f in ("fact", "summary", "why", "look"):
            it.setdefault(f, "")
    return state


def resolve_domain(state: dict, key: str) -> dict:
    doms = state.get("domains", {})
    if key in doms:
        return doms[key]
    sys.exit(f"没有这个域：{key}\n现有：{', '.join(doms)}\n新增：curator.py domain add --key <标识> --name <显示名>")


def enabled_domains(state: dict) -> list:
    return [k for k, d in state["domains"].items() if d.get("enabled")]


def ensure_tag(dom: dict, name: str, parent=None) -> dict:
    tags = dom["tags"]
    if parent and parent not in tags:
        tags[parent] = {"w": 0.0, "n": 0.0, "last": None, "parent": None}
    if name not in tags:
        tags[name] = {"w": 0.0, "n": 0.0, "last": None, "parent": parent}
    return tags[name]


def avoid_tags(dom: dict) -> list:
    """硬回避：负权重且证据足够。门槛不能太低，否则一次差评就永久封杀一个标签。"""
    return sorted(
        [t for t, e in dom["tags"].items() if e.get("w", 0.0) <= -0.5 and e.get("n", 0.0) >= 2.0],
        key=lambda t: dom["tags"][t]["w"],
    )


# ---------------------------------------------------------------- 权重

def decay(entry: dict, factor_base: float = 0.85, every_days: int = 30) -> None:
    """长期没有新证据的标签，置信度（n）衰减，让它重新变得可被推翻。"""
    last = entry.get("last")
    n = float(entry.get("n", 0.0))
    if not last or n <= 0:
        return
    try:
        gap = (today() - dt.date.fromisoformat(last)).days
    except ValueError:
        return
    if gap >= every_days:
        entry["n"] = round(n * (factor_base ** (gap // every_days)), 4)


PRIOR_N = 1.0   # 先验证据量：新标签从 0 起步时，第一票不会直接打到 ±1


def update_weight(entry: dict, obs: float, strength: float) -> tuple:
    """带先验的滑动均值：证据越多，单个新信号越难把它推翻。返回 (旧w, 新w)。"""
    decay(entry)
    n_old = float(entry.get("n", 0.0))
    w_old = float(entry.get("w", 0.0))
    eff = n_old + PRIOR_N
    n_new = n_old + strength
    w_new = (w_old * eff + obs * strength) / (eff + strength)
    entry.update({"w": round(w_new, 4), "n": round(n_new, 3), "last": today().isoformat()})
    return w_old, w_new


# ---------------------------------------------------------------- 预测模型

def leaf_tags(dom: dict, tags) -> list:
    """最具体的标签（没有子标签的那些）。多样性按它算，否则「智能硬件」这种大类会一票卡死所有条目。"""
    parents = {e.get("parent") for e in dom["tags"].values() if e.get("parent")}
    leaves = [t for t in tags if t not in parents]
    return leaves or list(tags)


def score_item(item: dict, dom: dict) -> dict:
    """pred = 预测分（-1..1），只用「我相信自己知道的东西」；
    rank = 排序分，额外叠加陌生度奖励与回避惩罚。两者分开，探索才不会污染校准。"""
    bonus = NOVELTY_BONUS.get(int(item.get("_novelty_level", 1)), 0.5)
    tags = [t for t in item.get("tags", []) if t in dom["tags"]]
    if not tags:
        return {"pred": 0.0, "rank": bonus, "match": 0.0, "dimfit": 0.0, "novelty": 1.0,
                "penalty": 0.0, "drivers": [], "unfamiliar": True}

    ws = [(dom["tags"][t]["w"], dom["tags"][t]["n"]) for t in tags]
    match = sum(w for w, _ in ws) / len(ws)

    num = den = 0.0
    for dim, val in (item.get("dims") or {}).items():
        e = dom["dims"].get(dim)
        if not e or not e.get("w"):
            continue
        num += e["w"] * (2 * float(val) - 1)   # 维度值 0..1 映射到 -1..1
        den += abs(e["w"])
    dimfit = num / den if den else 0.0

    unfamiliar = all(n < 1.5 for _, n in ws)
    novelty = 1.0 if unfamiliar else 0.0
    penalty = 0.6 if any(w <= -0.5 and n >= 2.0 for w, n in ws) else 0.0

    pred = clamp(0.65 * match + 0.35 * dimfit, -1.0, 1.0)
    rank = clamp(pred + bonus * novelty - 0.8 * penalty, -1.0, 1.0)
    drives = leaf_tags(dom, tags)
    drivers = sorted(drives, key=lambda t: -dom["tags"][t]["w"])
    return {"pred": round(pred, 4), "rank": round(rank, 4), "match": round(match, 3),
            "dimfit": round(dimfit, 3), "novelty": novelty, "penalty": penalty,
            "drivers": drivers, "unfamiliar": unfamiliar}


def pred5(scored: dict) -> float:
    return round(scored["pred"] * 5, 1)


def recompute(state: dict, item: dict) -> dict:
    dom = state["domains"][item["domain"]]
    item["_novelty_level"] = state["settings"].get("novelty_level", 1)
    s = score_item(item, dom)
    item.pop("_novelty_level", None)
    item["pred"] = pred5(s)
    return s


# ---------------------------------------------------------------- 条目

def new_id(state: dict, domain: str) -> str:
    d = today().isoformat()
    stem = f"{state['domains'][domain]['prefix']}-{d}"
    n = sum(1 for it in state["items"] if it["id"].startswith(stem)) + 1
    while any(it["id"] == f"{stem}-{n}" for it in state["items"]):
        n += 1
    return f"{stem}-{n}"


def find_item(state: dict, ident: str) -> dict:
    for it in state["items"]:
        if it["id"] == ident:
            return it
    hits = [it for it in state["items"] if ident.lower() in it["title"].lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        sys.exit("标题匹配到多条，请用完整 id：\n" + "\n".join(f"  {it['id']}  {it['title']}" for it in hits))
    sys.exit(f"没有这个条目：{ident}")


def add_item(state: dict, domain: str, title: str, creator="", tags=None, dims=None,
             url="", note="", provenance="agent_search", explore=False, minutes=0,
             published="") -> dict:
    dom = resolve_domain(state, domain)
    clean = []
    for t in (tags or []):
        t = (t or "").strip()
        if t and t not in clean:
            clean.append(t)
    tags = clean
    for t in tags:
        ensure_tag(dom, t)
    item = {
        "id": new_id(state, domain),
        "domain": domain,
        "title": title.strip(),
        "creator": (creator or "").strip(),
        "tags": tags,
        "dims": {k: clamp(float(v), 0.0, 1.0) for k, v in (dims or {}).items()},
        "url": (url or "").strip(),
        "published": (published or "").strip(),
        "note": (note or "").strip(),
        "fact": "",
        "summary": "",
        "why": "",
        "look": "",
        "minutes": int(minutes or 0),
        "provenance": provenance,
        "explore": bool(explore),
        "added": today().isoformat(),
        "pred": 0.0,
        "status": "candidate",
        "delivered_on": None,
        "rating": None,
        "opens": 0,
        "opened_on": None,
        "saved_on": None,
        "dismissed_on": None,
        "signal": None,
        "reason": None,
        "pred_at_delivery": None,
    }
    state["items"].append(item)
    recompute(state, item)
    return item


# ---------------------------------------------------------------- 命令：init

def _parse_domain_arg(text):
    """接受 "key:名称,key:名称" 或 "key=名称"；名称可省，默认同 key。"""
    pairs = []
    for item in (text or "").split(","):
        item = item.strip()
        if not item:
            continue
        parts = re.split(r"[:：=]", item, maxsplit=1)
        key = parts[0].strip().lower()
        name = parts[1].strip() if len(parts) > 1 and parts[1].strip() else key
        if not KEY_RE.match(key):
            sys.exit(f"域标识只能用英文字母、数字、下划线、连字符：{key}")
        pairs.append((key, name))
    keys = [k for k, _ in pairs]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        sys.exit(f"域标识重复：{', '.join(dup)}")
    return pairs


def cmd_init(args) -> None:
    home = home_dir(args.home)
    p = state_path(home)
    if p.exists() and not args.force:
        sys.exit(f"档案已存在：{p}\n要重建请加 --force（旧档案会留 .bak）")
    requested = _parse_domain_arg(args.domains)
    state = default_state(requested)
    save_state(home, state)
    (home / "outbox").mkdir(parents=True, exist_ok=True)
    (home / "reports").mkdir(parents=True, exist_ok=True)
    print(f"已创建档案：{p}")
    on = enabled_domains(state)
    if on:
        labels = ", ".join("{}({})".format(k, state["domains"][k]["name"]) for k in on)
        print(f"启用的域：{labels}")
        print("然后直接对助手说：今天看什么。")
    else:
        print()
        print("还没有领域。第一次使用请先定 5 个细分领域，例如：")
        print("  python scripts/curator.py domain add --key news --name 国际要闻 --k 2 --minutes 12")
        print("  python scripts/curator.py domain add --key social --name 社会新闻")
        print("  python scripts/curator.py domain add --key pet_hw --name 宠物智能硬件")
        print("领域要写细，不要写「新闻」「科技」这种大词——你关注的是哪一类，就建哪一类。")
        print("之后随时可以 domain add / remove / enable / disable。")
    print(f"每日预算 {state['settings']['daily_minutes']} 分钟，探索比例 {int(state['settings']['explore_ratio']*100)}%。")


# ---------------------------------------------------------------- 命令：status

def domain_row(state: dict, key: str) -> dict:
    dom = state["domains"][key]
    st = state["settings"]
    rated = [i for i in state["items"] if i["domain"] == key and i.get("opened_on")]
    top = sorted(dom["tags"].items(), key=lambda kv: -kv[1]["w"])
    return {
        "key": key, "name": dom["name"], "enabled": dom["enabled"], "prefix": dom["prefix"],
        "k": dom["k"], "minutes": dom["minutes"],
        "tags": [{"tag": t, "w": e["w"], "n": e["n"]} for t, e in top if e["n"] > 0][:8],
        "avoid": avoid_tags(dom),
        "candidates": sum(1 for i in state["items"] if i["domain"] == key and i["status"] == "candidate"),
        "opened_total": len(rated),
        "saved_total": sum(1 for i in state["items"] if i["domain"] == key and i.get("saved_on")),
        "no_url": sum(1 for i in state["items"] if i["domain"] == key and i["status"] == "candidate" and not i.get("url")),
        "filters": list(dom.get("filters") or []),
        "explore_slots": max(1, round(dom["k"] * st["explore_ratio"])) if dom["enabled"] and dom["k"] else 0,
        "min_pred": st["min_pred"],
    }


def cmd_status(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    st = state["settings"]
    items = state["items"]
    rated = [i for i in items if i.get("opened_on")]
    keys = [args.domain] if getattr(args, "domain", None) else list(state["domains"])
    for k in keys:
        resolve_domain(state, k)

    if args.json:
        days_json = sorted({i["delivered_on"] for i in items if i.get("delivered_on")})
        payload = {
            "home": str(home), "created": state.get("created"),
            "settings": st,
            "last_delivery": days_json[-1] if days_json else None,
            "counts": {"items": len(items), "opened": len(rated),
                       "saved": sum(1 for i in items if i.get("saved_on")),
                       "delivered": sum(1 for i in items if i.get("delivered_on")),
                       "candidates": sum(1 for i in items if i.get("status") == "candidate")},
            "domains": {k: domain_row(state, k) for k in keys if k in state["domains"]},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"档案  {state_path(home)}")
    days = sorted({i["delivered_on"] for i in items if i.get("delivered_on")})
    last = None
    if days:
        last_d = dt.date.fromisoformat(days[-1])
        gap = (today() - last_d).days
        last = f"{days[-1]}（{gap} 天前）" if gap > 0 else "今天"
    print(f"创建  {state.get('created')}    条目 {len(items)}（打开 {len(rated)}，存 {sum(1 for i in items if i.get('saved_on'))}）"
          + (f"    上次推送 {last}" if last else "    还没推送过")
          + f"    预算 {st['daily_minutes']} 分钟/天    探索 {int(st['explore_ratio']*100)}%"
          f"   陌生度 {['保守','平衡','冒险'][clamp(int(st.get('novelty_level', 1)), 0, 2)]}")
    print()
    print(pad("域", 12) + pad("名称", 12) + pad("状态", 6) + pad("名额", 5) + pad("分钟", 5) + "偏好 / 回避")
    if not state["domains"]:
        print()
        print("还没有领域。第一次使用先定 5 个细分领域，比如：")
        print("  curator.py domain add --key news --name 国际要闻 --k 2 --minutes 12")
        print("  curator.py domain add --key social --name 社会新闻")
        print("  curator.py domain add --key pet_hw --name 宠物智能硬件")
        print("之后随时可以 domain remove / enable / disable。")
    for key in keys:
        if key not in state["domains"]:
            continue
        r = domain_row(state, key)
        if not r["enabled"] and not getattr(args, "all", False):
            continue
        top = " · ".join(f"{t['tag']} {fmt_w(t['w'])}" for t in r["tags"][:4]) or "（还没有反馈数据）"
        if r["avoid"]:
            top += "  回避: " + " · ".join(r["avoid"][:3])
        print(pad(key, 12) + pad(r["name"], 12) + pad("启用" if r["enabled"] else "关闭", 6)
              + pad(r["k"], 5) + pad(r["minutes"], 5) + top)
    off = [k for k, d in state["domains"].items() if not d["enabled"]]
    if off and not getattr(args, "all", False):
        print(f"\n未启用：{', '.join(off)}")
        print("打开：curator.py domain enable --key podcast　新增：curator.py domain add --key <名字> --name <显示名>")
    if rated:
        print()
        last = sorted(rated, key=lambda i: i.get("opened_on") or "", reverse=True)[:3]
        print("最近打开：")
        for it in last:
            mark = " · 已存信息库" if it.get("saved_on") else ""
            print(f"  {it['title'][:30]}{mark}")


# ---------------------------------------------------------------- 命令：domain

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")


def cmd_domain(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    doms = state["domains"]
    a = args.daction

    if a == "list":
        if not doms:
            print("还没有领域。第一次使用先定 5 个细分领域，例如：")
            print("  domain add --key news --name 国际要闻 --k 2 --minutes 12")
            print("  domain add --key social --name 社会新闻")
            print("之后随时 domain add / remove / enable / disable。")
            return
        print(pad("域", 12) + pad("名称", 14) + pad("状态", 6) + pad("前缀", 6) + pad("名额", 5) + "分钟/天")
        for key, dom in doms.items():
            print(pad(key, 12) + pad(dom["name"], 14) + pad("启用" if dom["enabled"] else "关闭", 6)
                  + pad(dom["prefix"], 6) + pad(dom["k"], 5) + str(dom["minutes"]))
        print(f"\n共 {len(doms)} 个领域，{len([k for k in doms if doms[k]['enabled']])} 个已启用。")
        print("增：domain add --key news --name 国际要闻　删：domain remove --key news　启停：domain enable/disable --key news")
        return

    if a in ("enable", "disable", "remove", "set"):
        if not args.key:
            sys.exit("需要 --key")
        if args.key not in doms:
            sys.exit(f"没有这个域：{args.key}（先用 domain add）")
        dom = doms[args.key]
        if a == "enable":
            dom["enabled"] = True
            print(f"已启用 {args.key}（{dom['name']}）：每天 {dom['k']} 条 / {dom['minutes']} 分钟")
        elif a == "disable":
            dom["enabled"] = False
            print(f"已关闭 {args.key}（{dom['name']}）。它的标签和权重都保留，随时可以再开。")
        elif a == "set":
            if args.name:
                dom["name"] = args.name
            if args.k is not None:
                dom["k"] = max(0, args.k)
            if args.minutes is not None:
                dom["minutes"] = max(0, args.minutes)
            if args.prefix:
                dom["prefix"] = args.prefix
            print(f"已更新 {args.key}：名称 {dom['name']} / {dom['k']} 条 / {dom['minutes']} 分钟")
        else:
            n_items = [i for i in state["items"] if i["domain"] == args.key]
            if n_items and not args.force:
                sys.exit(f"{args.key} 下还有 {len(n_items)} 条条目，确认删除请加 --force")
            state["items"] = [i for i in state["items"] if i["domain"] != args.key]
            del doms[args.key]
            print(f"已删除域 {args.key}（连同 {len(n_items)} 条条目）")
        save_state(home, state)
        return

    if a == "add":
        key = (args.key or "").strip().lower()
        if not key:
            sys.exit("需要 --key（域标识，小写英文，如 news、international；显示名用 --name）")
        if key in doms:
            sys.exit(f"域已存在：{key}。用 domain enable/set 调整。")
        if not KEY_RE.match(key):
            sys.exit("域标识只能用小写字母、数字、下划线或连字符（如 news、pet_hw），显示名用 --name 传中文。")
        if not args.name:
            sys.exit("领域需要 --name（显示名），例如 --key news --name 国际要闻")
        spec = custom_spec(key, args.name, k=args.k or 2, minutes=args.minutes or 12,
                           prefix=args.prefix or key[:3])
        state["domains"][key] = new_domain_state(key, spec, enabled=True)
        print(f"已添加并启用 {key}（{state['domains'][key]['name']}）：每天 {state['domains'][key]['k']} 条 / {state['domains'][key]['minutes']} 分钟")
        print(f"先给它加 3–5 个标签：curator.py tag add --domain {key} --tag <标签>")
        save_state(home, state)
        return


# ---------------------------------------------------------------- 命令：tag

def cmd_tag(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    dom = resolve_domain(state, args.domain)

    if args.action == "list":
        rows = sorted(dom["tags"].items(), key=lambda kv: -kv[1]["w"])
        print(f"{args.domain}（{dom['name']}）标签 {len(rows)} 个")
        for t, e in rows[: args.top]:
            parent = f"  ← {e['parent']}" if e.get("parent") else ""
            print(f"  {fmt_w(e['w'])}  n={e['n']:<4}  {t}{parent}")
        if avoid_tags(dom):
            print("  回避：" + " · ".join(avoid_tags(dom)))
        return

    if not args.tag:
        sys.exit("需要 --tag")

    if args.action == "add":
        existed = args.tag in dom["tags"]
        e = ensure_tag(dom, args.tag, args.parent)
        if args.weight is not None:
            e["w"] = clamp(args.weight, -1.0, 1.0)
            e["n"] = max(e.get("n", 0.0), 1.0)
            e["last"] = today().isoformat()
        save_state(home, state)
        print(("标签已存在，未改动权重：" if existed and args.weight is None else "已加入标签：")
              + f"{args.domain}/{args.tag}" + (f"  父标签 {args.parent}" if args.parent else ""))
        return

    if args.action == "rm":
        if args.tag not in dom["tags"]:
            sys.exit(f"没有这个标签：{args.tag}")
        children = [t for t, e in dom["tags"].items() if e.get("parent") == args.tag]
        if children and not args.force:
            sys.exit(f"{args.tag} 下还有子标签：{', '.join(children)}；确认要删请加 --force")
        del dom["tags"][args.tag]
        for c in children:
            dom["tags"][c]["parent"] = None
        save_state(home, state)
        print(f"已删除标签：{args.domain}/{args.tag}")
        return

    if args.action == "set":
        if args.weight is None:
            sys.exit("set 需要 --weight（-1..1）")
        e = ensure_tag(dom, args.tag, args.parent)
        e.update({"w": clamp(args.weight, -1.0, 1.0), "n": max(e.get("n", 0.0), 1.0),
                  "last": today().isoformat()})
        save_state(home, state)
        print(f"已设定 {args.domain}/{args.tag} 权重 {fmt_w(e['w'])}")
        return


# ---------------------------------------------------------------- 命令：add / ingest

def parse_dims(spec_list) -> dict:
    out = {}
    for spec in spec_list or []:
        for part in spec.split(","):
            if not part.strip():
                continue
            if "=" not in part:
                sys.exit(f"维度格式应为 name=0..1：{part}")
            k, v = part.split("=", 1)
            out[k.strip()] = clamp(float(v), 0.0, 1.0)
    return out


def parse_feedback(spec_list) -> dict:
    """评分时的维度反馈，范围 -1..1：energy=-1 表示「太吵」，energy=0.6 表示「再吵一点也行」。"""
    out = {}
    for spec in spec_list or []:
        for part in spec.split(","):
            if not part.strip():
                continue
            if "=" not in part:
                sys.exit(f"维度反馈格式应为 name=-1..1：{part}")
            k, v = part.split("=", 1)
            out[k.strip()] = clamp(float(v), -1.0, 1.0)
    return out


def cmd_add(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    tags = [t for t in (args.tags or "").split(",") if t.strip()]
    item = add_item(state, args.domain, args.title, args.creator or "", tags,
                    parse_dims(args.dims), args.url or "", args.note or "",
                    args.provenance, args.explore, args.minutes or 0, args.published or "")
    save_state(home, state)
    s = score_item(item, state["domains"][args.domain])
    print(f"已加入 {item['id']}  预测 {fmt_pred(item['pred'])}  {item['title']}")
    print(f"  标签 {' · '.join(tags) or '（无，建议至少 1 个，否则无法学习）'}")
    print(f"  分项 匹配 {s['match']:+.2f}  维度 {s['dimfit']:+.2f}  陌生 {s['novelty']:.0f}  惩罚 -{s['penalty']:.1f}")
    if not item["url"]:
        print("  提醒：没有直达链接，pick 时会被跳过（settings.require_url）。推送前必须补链接。")


def cmd_ingest(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    resolve_domain(state, args.domain)
    path = Path(args.file)
    if not path.exists():
        sys.exit(f"文件不存在：{path}")
    default_tags = [t.strip() for t in (args.tags or "").split(",") if t.strip()]
    added, skipped = [], 0
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = re.sub(r"^\s*(?:[-*·]|\d{1,2}[.、)）])\s+", "", raw.strip()).strip()
        if not line or line.startswith("#"):
            continue
        tags = list(default_tags)
        if "|" in line:
            line, extra = line.split("|", 1)
            tags += [t.strip() for t in extra.replace("，", ",").split(",") if t.strip()]
        if args.format == "title-first":
            title, _, creator = line.partition(" - ")
        else:
            creator, _, title = line.partition(" - ")
            if not title:
                title, creator = creator, ""
        title, creator = title.strip(), creator.strip()
        if not title:
            skipped += 1
            continue
        if any((i["title"] == title and i["domain"] == args.domain) for i in state["items"]):
            skipped += 1
            continue
        item = add_item(state, args.domain, title, creator, tags, {}, args.url or "",
                        "", args.provenance, False, args.minutes or 0, args.published or "")
        added.append(item)
    save_state(home, state)
    print(f"导入 {len(added)} 条，跳过 {skipped} 条（空行或重复）→ {args.domain}")
    for it in added[:8]:
        print(f"  {it['id']}  {fmt_pred(it['pred'])}  {it['creator'] + ' - ' if it['creator'] else ''}{it['title'][:40]}")
    if len(added) > 8:
        print(f"  …… 另有 {len(added) - 8} 条")
    untagged = sum(1 for it in added if not it["tags"])
    if added and untagged == len(added):
        print("提醒：这批条目一条标签都没有，点开也学不到东西。用 `add` 补标签，或重新 ingest 时加 --tags。")
    elif untagged:
        print(f"提醒：其中 {untagged} 条没有标签，反馈时会被忽略。")
    if not args.url:
        print("提醒：没有直达链接的条目不会进推送；可先导入，再用 add 逐条补 url。")


# ---------------------------------------------------------------- 命令：plan / pick

def cmd_plan(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    st = state["settings"]
    keys = enabled_domains(state)
    plans = [domain_row(state, k) for k in keys]
    total = sum(p["minutes"] for p in plans)
    if args.json:
        print(json.dumps({"date": today().isoformat(), "daily_minutes": st["daily_minutes"],
                          "planned_minutes": total, "novelty_level": st.get("novelty_level", 1),
                          "filters": st.get("filters") or [], "plans": plans},
                         ensure_ascii=False, indent=2))
        return
    print(f"今日计划 {today().isoformat()}    预算 {st['daily_minutes']} 分钟    各域名额合计 {total} 分钟"
          f"    探索 {int(st['explore_ratio']*100)}%")
    if st.get("filters"):
        print("全局筛选：" + " · ".join(st["filters"]))
    print()
    for p in plans:
        top = " · ".join(f"{t['tag']} {fmt_w(t['w'])}" for t in p["tags"]) or "（无反馈数据，按首周冷启动流程走）"
        print(f"{pad(p['key'], 11)}{p['name']}：取 {p['k']} 条 / {p['minutes']} 分钟（探索 {p['explore_slots']}）  候选 {p['candidates']}"
              f"  无链接 {p['no_url']}  已打开 {p['opened_total']}")
        print(f"{'':11}偏好 {top}")
        if p["avoid"]:
            print(f"{'':11}回避 {' · '.join(p['avoid'])}")
        if p.get("filters"):
            print(f"{'':11}筛选 {' · '.join(p['filters'])}")
    if not plans:
        print("还没有启用的领域。第一次使用先定 5 个细分领域（比如国际要闻、社会新闻、宠物智能硬件），")
        print("用：curator.py domain add --key news --name 国际要闻 --k 2 --minutes 12")
        return
    if total > st["daily_minutes"]:
        print(f"\n注意：名额合计 {total} 分钟，超过当日预算 {st['daily_minutes']}。先砍分钟数大的域，"
              f"或调小：curator.py domain set --key <域标识> --minutes 10")
    print("\n提示：候选不足时先召回（add/ingest），不要靠降门槛凑数。")


def pick_domain(state: dict, domain: str, k: int, include_delivered=False, min_pred=None) -> dict:
    st = state["settings"]
    dom = state["domains"][domain]
    min_pred = st["min_pred"] if min_pred is None else min_pred
    avoid = set(avoid_tags(dom))
    dup_days = st.get("duplicate_days", 30)
    require_url = st.get("require_url", True)

    pool, no_url = [], 0
    for it in state["items"]:
        if it["domain"] != domain:
            continue
        if it["status"] in ("rated", "delivered") and not include_delivered:
            continue
        if it.get("delivered_on") and not include_delivered:
            try:
                if (today() - dt.date.fromisoformat(it["delivered_on"])).days < dup_days:
                    continue
            except ValueError:
                pass
        if avoid & set(it.get("tags", [])):
            continue
        if require_url and not it.get("url"):
            no_url += 1
            continue
        s = recompute(state, it)
        if it["pred"] < (min_pred - (1.5 if s["unfamiliar"] else 0.0)):
            continue
        pool.append((it, s))

    pool.sort(key=lambda x: (-x[1]["rank"], x[0]["added"]))
    chosen = []
    used_creator, used_host, used_tag = set(), {}, {}
    divers = dom.get("diversity", "creator")
    tag_cap = int(dom.get("tag_cap", 2) or 0)        # 0 = 不限制（新闻这类当天可能全围绕一个主题）
    host_cap = int(st.get("host_cap_per_day", 2) or 0)
    explore_quota = max(1, round(k * st["explore_ratio"])) if k > 0 else 0
    explicit_explore = [x for x in pool if x[0].get("explore")]
    if not explicit_explore and not any(not s["unfamiliar"] for _, s in pool):
        explore_quota = 0                            # 还没有基线时，「探索」等于随机，先别开

    def primary(s):
        return s["drivers"][0] if s["drivers"] else None

    def host_of(item):
        url = item.get("url") or ""
        return re.sub(r"^https?://", "", url).split("/")[0].lower()

    def take(item, s, slot):
        chosen.append({"item": item, "score": s, "slot": slot})
        if item.get("creator"):
            used_creator.add(item["creator"])
        if divers == "source":
            h = host_of(item)
            used_host[h] = used_host.get(h, 0) + 1
        t = primary(s)
        if t:
            used_tag[t] = used_tag.get(t, 0) + 1
        pool.remove((item, s))

    def takeable(item, s):
        if divers == "creator" and item.get("creator") and item["creator"] in used_creator:
            return False
        if divers == "source" and host_cap:
            if used_host.get(host_of(item), 0) >= host_cap:
                return False
        t = primary(s)
        if tag_cap and t and used_tag.get(t, 0) >= tag_cap:
            return False
        return True

    # 探索位：先放显式标记的，再放陌生标签的，避免被高分挤掉
    explore_order = explicit_explore + [x for x in pool
                                        if not x[0].get("explore") and x[1]["unfamiliar"]]
    for item, s in explore_order:
        if len([c for c in chosen if c["slot"] == "explore"]) >= explore_quota:
            break
        if len(chosen) >= k:
            break
        if (item, s) in pool and takeable(item, s):
            take(item, s, "explore")

    for item, s in list(pool):                       # 再按分数填常规位
        if len(chosen) >= k:
            break
        if takeable(item, s):
            take(item, s, "exploit")

    chosen.sort(key=lambda c: -c["score"]["rank"])
    return {"domain": domain, "k": k, "picked": chosen,
            "shortfall": max(0, k - len(chosen)), "avoid": sorted(avoid), "skipped_no_url": no_url,
            "explore_slots_filled": sum(1 for c in chosen if c["slot"] == "explore"),
            "explore_slots_planned": explore_quota}


def cmd_pick(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    resolve_domain(state, args.domain)
    result = pick_domain(state, args.domain, args.k, args.include_delivered, args.min_pred)
    save_state(home, state)   # recompute 会更新 pred，写回便于交付记录
    picked = result["picked"]
    if args.json:
        print(json.dumps({
            "domain": result["domain"], "k": result["k"], "shortfall": result["shortfall"],
            "avoid": result["avoid"], "skipped_no_url": result["skipped_no_url"],
            "picks": [{
                "id": c["item"]["id"], "slot": c["slot"], "title": c["item"]["title"],
                "creator": c["item"]["creator"], "tags": c["item"]["tags"],
                "url": c["item"]["url"], "note": c["item"]["note"],
                "minutes": c["item"]["minutes"],
                "pred": c["item"]["pred"], "rank": c["score"]["rank"], "match": c["score"]["match"],
                "dimfit": c["score"]["dimfit"], "novelty": c["score"]["novelty"],
                "drivers": c["score"]["drivers"],
            } for c in picked],
        }, ensure_ascii=False, indent=2))
        return
    print(f"{args.domain}  选 {len(picked)}/{args.k} 条"
          + (f"（缺 {result['shortfall']} 条，别凑数）" if result["shortfall"] else ""))
    for i, c in enumerate(picked, 1):
        it = c["item"]
        print(f"{i}. [{c['slot']}] {fmt_pred(it['pred'])}  {it['title']}  {('— ' + it['creator']) if it['creator'] else ''}")
        print(f"   {it['id']}  标签 {' · '.join(it['tags']) or '-'}")
        print(f"   直达 {it['url']}")
    if result["skipped_no_url"]:
        print(f"提示：{result['skipped_no_url']} 条候选没有直达链接，已跳过（需逐条补 url）。")
    if result["shortfall"]:
        print("提示：候选不足。要么先召回新条目，要么直接告诉用户今天这几条就够了。")
    if result["explore_slots_filled"] < result["explore_slots_planned"]:
        print("提示：探索位没填满——候选里没有陌生标签的条目。想要探索，就去推一个档案里权重接近 0 的标签。")


# ---------------------------------------------------------------- 命令：delivered / rate

def cmd_delivered(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    explores = set(x.strip() for x in (args.explore or "").split(",") if x.strip())
    for ident in ids:
        it = find_item(state, ident)
        it["status"] = "delivered"
        it["delivered_on"] = args.date or today().isoformat()
        it["slot"] = "explore" if (ident in explores or it.get("explore")) else "exploit"
        recompute(state, it)
        it["pred_at_delivery"] = it["pred"]
    save_state(home, state)
    print(f"已标记推送 {len(ids)} 条（{args.date or today().isoformat()}）")
    print("用户点开哪条，就记哪条：open --pick N（或直接说「打开第 2 条」）")


def _resolve_item(args, state):
    if getattr(args, "pick", None):
        item, _ = item_by_pick(state, args.pick, getattr(args, "date", None) or latest_delivery_date(state))
        return item
    if getattr(args, "id", None):
        return find_item(state, args.id)
    sys.exit("需要 --pick N 或 --id")


def _feedback(state, item, kind, reason="", dims=None):
    """隐式信号更新权重：open 弱正、save 强正、dismiss 负。返回标签变化列表。"""
    dom = state["domains"][item["domain"]]
    obs = 1.0 if kind in ("open", "save") else -1.0
    strength = SIGNAL_WEIGHT[kind]
    changes = []
    for t in item.get("tags", []):
        if t not in dom["tags"]:
            ensure_tag(dom, t)
        w0, w1 = update_weight(dom["tags"][t], obs, strength)
        changes.append((t, w0, w1))
    for dim, delta in (dims or {}).items():
        e = dom["dims"].setdefault(dim, {"w": 0.0, "n": 0.0, "last": None})
        w0, w1 = update_weight(e, clamp(float(delta), -1.0, 1.0), strength)
        changes.append((dim, w0, w1))
    state.setdefault("events", []).append({
        "at": today().isoformat(), "item": item["id"], "domain": item["domain"],
        "kind": kind, "reason": reason or "", "tags": item.get("tags", []),
    })
    return changes


def cmd_open(args) -> None:
    """打开过：记一票。第一次打开才更新权重，重复打开只计数。"""
    home = home_dir(args.home)
    state = load_state(home)
    item = _resolve_item(args, state)
    first = item.get("opens", 0) == 0
    item["opens"] = item.get("opens", 0) + 1
    changes = []
    if first:
        item["opened_on"] = today().isoformat()
        changes = _feedback(state, item, "open")
        if item.get("status") == "candidate":
            item["status"] = "delivered"
    save_state(home, state)
    if first:
        print(f"已记下打开：{item['title']}")
        if changes:
            print("  标签更新：" + "  ".join(f"{t} {fmt_w(a)}→{fmt_w(b)}" for t, a, b in changes[:6]))
    else:
        print(f"这条之前打开过（第 {item['opens']} 次）：{item['title']}")
    print()
    print("\n".join(detail_block(1, item, state["domains"][item["domain"]])).rstrip())


def _write_library(home: Path, item: dict) -> Path:
    lib = home / "library"
    lib.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[\\/:*?\"<>|]", "_", item["title"])[:40]
    path = lib / f"{today().isoformat()}-{item['id']}-{safe}.md"
    lines = [f"# {item['title']}", ""]
    meta = [item.get("creator") or "", item.get("published") or "", " / ".join(item.get("tags", []))]
    lines += ["> " + " · ".join(x for x in meta if x), f"> 存入 {today().isoformat()}", ""]
    for label, key in (("事实", "fact"), ("简介", "summary"), ("为什么推给你", "why"), ("看的时候留意", "look")):
        if item.get(key):
            lines += [f"**{label}**：{item[key]}", ""]
    lines += [f"**直达**：{item['url']}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    index = lib / "index.md"
    head = "# 我选我爱 · 信息库\n\n" if not index.exists() else ""
    with index.open("a", encoding="utf-8") as f:
        f.write(head + f"- {today().isoformat()} · [{item['title']}]({path.name})\n")
    return path


def cmd_save(args) -> None:
    """把这条存进信息库：写一个 markdown 文件，并算作一次强正信号。"""
    home = home_dir(args.home)
    state = load_state(home)
    item = _resolve_item(args, state)
    if item.get("saved_on"):
        print(f"已经存过了：{item['title']}")
        return
    if item.get("opened_on") is None:
        item["opened_on"] = today().isoformat()
        item["opens"] = max(1, item.get("opens", 0))
        _feedback(state, item, "open")
    item["saved_on"] = today().isoformat()
    changes = _feedback(state, item, "save")
    path = _write_library(home, item)
    save_state(home, state)
    print(f"已存入信息库：{path}")
    if changes:
        print("  标签更新：" + "  ".join(f"{t} {fmt_w(a)}→{fmt_w(b)}" for t, a, b in changes[:6]))


def cmd_dismiss(args) -> None:
    """明确说「别再推这类」时才记负分；没点开不算负分。"""
    home = home_dir(args.home)
    state = load_state(home)
    item = _resolve_item(args, state)
    item["dismissed_on"] = today().isoformat()
    item["status"] = "dismissed"
    dims = parse_feedback(args.dim)
    changes = _feedback(state, item, "dismiss", args.reason or "", dims)
    save_state(home, state)
    print(f"已记下不感兴趣：{item['title']}")
    if changes:
        print("  标签更新：" + "  ".join(f"{t} {fmt_w(a)}→{fmt_w(b)}" for t, a, b in changes[:6]))
    if args.reason:
        print(f"  原因：{args.reason}")


def cmd_library(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    saved = [i for i in state["items"] if i.get("saved_on")]
    saved.sort(key=lambda i: i["saved_on"], reverse=True)
    if args.json:
        print(json.dumps([{"id": i["id"], "title": i["title"], "url": i["url"],
                           "saved_on": i["saved_on"], "domain": i["domain"], "tags": i.get("tags", [])}
                          for i in saved], ensure_ascii=False, indent=2))
        return
    print(f"信息库：{home / 'library'}（{len(saved)} 条）")
    for it in saved:
        print(f"  {it['saved_on']}  {it['title'][:40]}  {it['url']}")


def cmd_serve(args) -> None:
    """本地网页版：给静态 HTML 的按钮做后端，也可以直接浏览。仅本机访问。"""
    import html
    import http.server
    import urllib.parse
    import webbrowser

    home = home_dir(args.home)
    state = load_state(home)
    date = args.date or latest_delivery_date(state)
    if not ordered_delivered(state, date):
        sys.exit(f"{date} 没有已推送的条目")

    def page():
        st = load_state(home)
        groups = digest_items(st, date)
        n = sum(len(items) for _, _, items in groups)
        title = digest_title(date, n)
        e = html.escape
        h = ['<!doctype html><html lang="zh"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             f'<title>{e(title)}</title><style>',
             'body{max-width:46rem;margin:2rem auto;padding:0 1rem;font:16px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}',
             'li{margin:.6rem 0;list-style:none} .meta{opacity:.6;font-size:.85rem}',
             'a.open{font-weight:600} .btn{font-size:.85rem;padding:.15rem .5rem;border:1px solid #8886;border-radius:.4rem;text-decoration:none;margin-left:.5rem}',
             f'</style><h1>{e(title)}</h1>']
        for _, dom, items in groups:
            h.append(f"<h2>{e(dom['name'])}</h2><ul>")
            for it in items:
                q = urllib.parse.quote(it["id"])
                mins = f"{it.get('minutes') or 0} 分钟"
                meta = " · ".join(x for x in (it.get("creator", "") or "", mins) if x)
                btn = ('<span class="btn">已存入信息库</span>' if it.get("saved_on")
                       else f'<a class="btn" href="/save?id={q}">存到信息库</a>')
                h.append(
                    f'<li><a class="open" href="/open?id={q}">{e(it["title"])}</a>'
                    f'<div class="meta">{e(meta)}</div>'
                    f'<div>{e(it.get("fact", "") or "")} {btn}</div>'
                    f'<details ontoggle="if(this.open)fetch(\'/seen?id={q}\')">'
                    f'<summary class="btn">详情</summary>'
                    f'<p><b>简介</b>　{e(it.get("summary", "") or "")}</p>'
                    f'<p><b>为什么推给你</b>　{e(it.get("why", "") or "")}</p>'
                    f'<p><b>看的时候留意</b>　{e(it.get("look", "") or "")}</p>'
                    f'<p><a href="{e(it["url"])}" target="_blank" rel="noreferrer">▶ 直达全文</a></p>'
                    f'</details></div></li>')
            h.append("</ul>")
        h.append("</html>")
        return "".join(h).encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Cache-Control", "no-store")

        def _json(self, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _text(self, text):
            body = text.encode("utf-8")
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/ping":
                self._text(f"taste-curator:{home}")
                return
            if parsed.path == "/" or parsed.path == "":
                body = page()
                self.send_response(200)
                self._cors()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path in ("/open", "/save", "/seen") and qs.get("id"):
                st = load_state(home)
                try:
                    it = find_item(st, qs["id"][0])
                except SystemExit:
                    self.send_error(404)
                    return
                if parsed.path == "/seen":
                    if it.get("opens", 0) == 0:
                        it["opened_on"] = today().isoformat()
                        it["opens"] = 1
                        _feedback(st, it, "open")
                        save_state(home, st)
                    self.send_response(204)
                    self._cors()
                    self.end_headers()
                    return
                if parsed.path == "/save":
                    if not it.get("saved_on"):
                        if it.get("opened_on") is None:
                            it["opened_on"] = today().isoformat()
                            it["opens"] = max(1, it.get("opens", 0))
                            _feedback(st, it, "open")
                        it["saved_on"] = today().isoformat()
                        _feedback(st, it, "save")
                        _write_library(home, it)
                        save_state(home, st)
                    if qs.get("format") == ["json"]:
                        self._json({"ok": True})
                        return
                    if qs.get("quiet"):
                        body = b"<!doctype html><title>saved</title>"
                        self.send_response(200)
                        self._cors()
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(303)
                    self._cors()
                    self.send_header("Location", "/")
                    self.end_headers()
                    return
                # /open
                if it.get("opens", 0) == 0:
                    it["opened_on"] = today().isoformat()
                    it["opens"] = 1
                    _feedback(st, it, "open")
                    save_state(home, st)
                elif it.get("status") == "candidate":
                    save_state(home, st)
                if qs.get("format") == ["json"]:
                    self._json({"ok": True})
                    return
                self.send_response(302)
                self._cors()
                self.send_header("Location", it["url"])
                self.end_headers()
                return
            self.send_error(404)

    port = args.port or 8765
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"已启动：{url}（Ctrl+C 停止）")
    if args.browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")




def link_status(url: str, timeout: float = 6.0):
    """从当前网络 GET 一小段，判断链接能否打开。返回 (ok, 说明)。"""
    if not url:
        return False, "无链接"
    req = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    req.add_header("Range", "bytes=0-1023")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ok = 200 <= resp.status < 400
            return ok, f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None) or e
        msg = "超时" if isinstance(reason, socket.timeout) else str(reason)
        return False, f"打不开：{msg[:120]}"
    except Exception as e:
        return False, f"打不开：{type(e).__name__} {str(e)[:100]}".strip()


def cmd_linkcheck(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    if getattr(args, "ids", None):
        items = [find_item(state, x.strip()) for x in args.ids.split(",") if x.strip()]
    else:
        date = args.date or today().isoformat()
        items = ordered_delivered(state, date)
    if not items:
        sys.exit("没有可检查的条目。用 --ids 指定，或先 delivered 某天的条目。")
    fails = []
    print(f"检查 {len(items)} 条直达链接（超时 {getattr(args, 'timeout', 6):g} 秒；在当前网络实测）")
    for it in items:
        ok, detail = link_status(it.get("url") or "", getattr(args, "timeout", 6))
        print(f"{'OK  ' if ok else 'FAIL'}  {it['id']}  {detail}  {it.get('url') or '（无链接）'}")
        if not ok:
            fails.append(it["id"])
    print(f"结果：{len(items) - len(fails)}/{len(items)} 可用")
    if fails:
        print("不可用：" + "、".join(fails))
        print("处理：换一个用户当前网络能直接打开的来源；找不到就少推这一条。")


# ---------------------------------------------------------------- 命令：week

def cmd_week(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    end = dt.date.fromisoformat(args.date) if args.date else today()
    start = end - dt.timedelta(days=6)
    evs = [e for e in state.get("events", [])
           if start.isoformat() <= e["at"] <= end.isoformat()
           and e.get("kind") in ("open", "save", "dismiss")]
    delivered = [i for i in state["items"]
                 if i.get("delivered_on") and start.isoformat() <= i["delivered_on"] <= end.isoformat()]

    opened_ids = {e["item"] for e in evs if e["kind"] == "open"}
    saved_ids = {e["item"] for e in evs if e["kind"] == "save"}
    dismissed_ids = {e["item"] for e in evs if e["kind"] == "dismiss"}
    by_tag = {}
    for i in delivered:
        for t in i.get("tags", []):
            b = by_tag.setdefault(t, {"delivered": 0, "opened": 0, "saved": 0})
            b["delivered"] += 1
    for e in evs:
        if e["kind"] not in ("open", "save"):
            continue
        for t in e.get("tags", []):
            if t not in by_tag:
                by_tag[t] = {"delivered": 0, "opened": 0, "saved": 0}
            by_tag[t]["opened" if e["kind"] == "open" else "saved"] += 1
    for b in by_tag.values():
        b["open_rate"] = round(b["opened"] / b["delivered"], 2) if b["delivered"] else None
    sources = {}
    for i in delivered:
        url = i.get("url") or ""
        host = re.sub(r"^https?://", "", url).split("/")[0]
        if host:
            sources[host] = sources.get(host, 0) + 1

    n = len(delivered)
    payload = {
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "delivered": n,
        "opened": len(opened_ids),
        "saved": len(saved_ids),
        "dismissed": len(dismissed_ids),
        "open_rate": round(len(opened_ids) / n, 2) if n else None,
        "save_rate": round(len(saved_ids) / n, 2) if n else None,
        "by_tag": by_tag,
        "source_concentration": sorted(sources.items(), key=lambda kv: -kv[1])[:5],
        "saved_items": [{"id": i["id"], "title": i["title"], "saved_on": i.get("saved_on")}
                        for i in delivered if i["id"] in saved_ids],
        "dismissed_items": [{"id": i["id"], "title": i["title"], "reason": i.get("reason", "")}
                            for i in delivered if i["id"] in dismissed_ids],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"复盘 {start.isoformat()} ~ {end.isoformat()}")
    print(f"  推送 {payload['delivered']} 条，打开 {payload['opened']} 条（打开率 {payload['open_rate'] or '-'}）"
          f"，存入信息库 {payload['saved']} 条（{payload['save_rate'] or '-'}）"
          f"，明确不感兴趣 {payload['dismissed']} 条")
    if payload["by_tag"]:
        rows = sorted(payload["by_tag"].items(), key=lambda kv: -(kv[1]["open_rate"] or 0))
        print("  标签打开率：" + " · ".join(
            f"{t} {(v['open_rate'] or 0):.0%}({v['opened']}/{v['delivered']})" for t, v in rows[:8]))
    if payload["source_concentration"]:
        print("  来源集中度：" + " · ".join(f"{h}×{n}" for h, n in payload["source_concentration"])
              + "（单一来源超过 3 条就该换渠道，防止被一家媒体塑造观点）")
    if payload["saved_items"]:
        print("  你存下来的：")
        for x in payload["saved_items"][:5]:
            print(f"    {x['title'][:32]}")
    if payload["dismissed_items"]:
        print("  你明确说不要的：")
        for x in payload["dismissed_items"][:5]:
            print(f"    {x['title'][:32]}  {'· ' + x['reason'] if x['reason'] else ''}")
    print("  下一步：让复盘 Agent 根据打开率/收藏给出「标签增/降权提案」，等用户确认后再改。")


# ---------------------------------------------------------------- 命令：filter

def domain_filters(state: dict, key: str) -> list:
    dom = state["domains"].get(key) or {}
    return list(state["settings"].get("filters") or []) + list(dom.get("filters") or [])


def cmd_filter(args) -> None:
    """筛选条件是自然语言硬约束：召回时就必须遵守，不参与权重。"""
    home = home_dir(args.home)
    state = load_state(home)
    a = args.action
    if a == "list":
        glob = state["settings"].get("filters") or []
        print("全局筛选（对所有域生效）")
        for i, t in enumerate(glob, 1):
            print(f"  {i}. {t}")
        if not glob:
            print("  （空）")
        print("分域筛选")
        any_dom = False
        for key, dom in state["domains"].items():
            fs = dom.get("filters") or []
            if fs:
                any_dom = True
                print(f"  {key}（{dom['name']}）")
                for i, t in enumerate(fs, 1):
                    print(f"    {i}. {t}")
        if not any_dom:
            print("  （空）")
        print("\n加一条：curator.py filter add --domain news --text \"只要中文，排除通稿\"")
        return

    target = None
    if args.domain:
        dom = resolve_domain(state, args.domain)
        target = dom.setdefault("filters", [])
    else:
        target = state["settings"].setdefault("filters", [])

    if a == "add":
        if not args.text:
            sys.exit("需要 --text，例如 --text \"只要中文，单条不超过 20 分钟\"")
        target.append(args.text.strip())
        save_state(home, state)
        scope = args.domain or "全局"
        print(f"已加筛选（{scope}）：{args.text.strip()}")
        print("提醒：这是召回阶段的硬约束，不参与权重。")
        return

    if a == "rm":
        if not args.index:
            sys.exit("需要 --index（从 1 开始，先 filter list 看序号）")
        if not (1 <= args.index <= len(target)):
            sys.exit(f"序号超出范围：1..{len(target)}")
        removed = target.pop(args.index - 1)
        save_state(home, state)
        print(f"已删除筛选：{removed}")
        return


# ---------------------------------------------------------------- 命令：card / digest

DOMAIN_EMOJI = {
    "music": "🎧", "literature": "📖", "news": "📰", "video": "🎬", "podcast": "🎙",
    "film": "🎥", "games": "🎮", "art": "🖼", "academic": "📄", "design": "🎨",
    "finance": "📈", "course": "🎓", "comic": "📚", "forum": "💬",
}


def cmd_card(args) -> None:
    """给已选中的条目写卡片文案：事实 / 为什么 / 看的时候留意 / 简介。"""
    home = home_dir(args.home)
    state = load_state(home)
    spec = {}
    if args.from_file:
        p = Path(args.from_file)
        if not p.exists():
            sys.exit(f"文件不存在：{p}")
        spec = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(spec, dict):
            sys.exit('文件内容应为 {"条目id": {"fact": "...", "summary": "...", "why": "...", "look": "..."}}')
    elif args.id:
        spec = {args.id: {"fact": args.fact, "summary": args.summary,
                          "why": args.why, "look": args.look,
                          "published": args.published}}
    else:
        sys.exit("需要 --id 或 --from-file")

    missing = []
    for ident, fields in spec.items():
        it = find_item(state, ident)
        for f in ("fact", "summary", "why", "look"):
            v = (fields or {}).get(f)
            if v:
                it[f] = str(v).strip()
        pub = (fields or {}).get("published")
        if pub:
            it["published"] = str(pub).strip()
        lack = [f for f in ("fact", "summary", "why", "look") if not it.get(f)]
        if lack:
            missing.append((it["id"], lack))
    save_state(home, state)
    print(f"已写入 {len(spec)} 条卡片文案")
    limit = int(state["settings"].get("fact_max", 40))
    for ident, lack in missing:
        print(f"  {ident} 还缺：{', '.join(lack)}（详情页会留空）")
    long_facts = []
    for ident in spec:
        it = find_item(state, ident)
        f = it.get("fact") or ""
        if len(f) > limit:
            long_facts.append((it["id"], len(f), f))
    if long_facts:
        print(f"提醒：一句事实上限 {limit} 字，下面几条超了，首屏会显得挤：")
        for i, n, f in long_facts:
            print(f"  {i}  {n} 字：{f[:60]}")
        print("  砍法：只留「谁做了什么 + 一个关键数字」，人名/型号挪到简介里。")


# 触发语：用户学会怎么说，比功能写得多好更重要。digest 末尾每天轮换两条。
TRIGGER_HINTS = [
    "今天看什么", "给我今天的精选", "每天 8 点推一次",
    "把这张歌单截图导进去", "加一个领域：木工", "新闻只要中文、20 分钟以内",
    "打开第 3 条", "这条不对，别再推这类", "存第 2 条", "这周我看了什么，准吗",
    "换个领域看看", "只看这一条，展开", "把播客也加进来",
]


def hint_line(date: str) -> str:
    d = dt.date.fromisoformat(date)
    start = (d.toordinal() * 2) % len(TRIGGER_HINTS)
    picks = [TRIGGER_HINTS[start], TRIGGER_HINTS[(start + 1) % len(TRIGGER_HINTS)]]
    return "下次这样说更快：" + "，或".join(f"「{p}」" for p in picks)


def filter_line(state: dict, groups: list) -> list:
    glob = list(state["settings"].get("filters") or [])
    dom_f = []
    for _, dom, _ in groups:
        for f in dom.get("filters") or []:
            if f not in dom_f:
                dom_f.append(f)
    parts = glob + [f for f in dom_f if f not in glob]
    return [f"> 筛选：{' · '.join(parts)}"] if parts else []


def digest_title(date: str, n: int) -> str:
    """推送结果的名字：既做页面标题，也做输出文件名。"""
    d = dt.date.fromisoformat(date)
    return f"我选我爱 · 定制推送{n}条 · {d.month}月{d.day}日 周{'一二三四五六日'[d.weekday()]}"


def digest_items(state: dict, date: str) -> list:
    """按域的启用顺序分组，组内常规位在前（按预测分降序）、探索位在后。"""
    groups = []
    for key, dom in state["domains"].items():
        items = [i for i in state["items"] if i["domain"] == key and i.get("delivered_on") == date]
        if not items:
            continue
        items.sort(key=lambda i: (1 if i.get("slot") == "explore" else 0, -i.get("pred", 0)))
        groups.append((key, dom, items))
    return groups


def _chips(it: dict, dom: dict, merge_time: bool = False) -> list:
    chips = []
    src = it.get("creator") or ""
    pub = it.get("published") or ""
    if pub:
        try:
            age = (today() - dt.date.fromisoformat(pub)).days
            mark = "常青" if age > 30 else ""
        except ValueError:
            mark = ""
        pub = pub[5:] if len(pub) >= 10 else pub
        src = f"{src} · {pub}" + (f" · {mark}" if mark else "") if src else f"{pub}" + (f" · {mark}" if mark else "")
    mins = f"{it['minutes']} 分钟" if it.get("minutes") else ""
    if merge_time:
        meta = " · ".join(x for x in (src, mins) if x)
        if meta:
            chips.append(f"`{meta}`")
    else:
        if mins:
            chips.append(f"`{mins}`")
        if src:
            chips.append(f"`{src}`")
    return chips


def latest_delivery_date(state: dict) -> str:
    days = [i["delivered_on"] for i in state["items"] if i.get("delivered_on")]
    return max(days) if days else today().isoformat()


def ordered_delivered(state: dict, date: str) -> list:
    """当天已推送的条目，按 digest 里的编号顺序排列（1 起）。"""
    out = []
    for _, _, items in digest_items(state, date):
        out.extend(items)
    return out


def item_by_pick(state: dict, n: int, date: str):
    """「第 N 条」→ 条目。来自 digest 的编号，服务端确定，不靠模型记忆。"""
    items = ordered_delivered(state, date)
    if n < 1 or n > len(items):
        sys.exit(f"{date} 只有 {len(items)} 条，没有第 {n} 条")
    return items[n - 1], items


def detail_block(idx: int, it: dict, dom: dict) -> list:
    out = [f"### {idx}. {it['title']}", ""]
    meta = [x.strip("`") for x in _chips(it, dom)]
    out.append("> " + " · ".join(meta + [" / ".join(it.get("tags", []))]).strip(" ·"))
    out.append("")
    if it.get("fact"):
        out += [f"**事实**：{it['fact']}", ""]
    if it.get("summary"):
        out += [f"**简介**：{it['summary']}", ""]
    if it.get("why"):
        out += [f"**为什么推给你**：{it['why']}", ""]
    if it.get("look"):
        out += [f"**看的时候留意**：{it['look']}", ""]
    out += [f"**直达**：[{it['url']}]({it['url']})", "", "---", ""]
    return out


def render_compact(date: str, groups: list, note: str, extra=None, hint: str = "") -> str:
    n = sum(len(items) for _, _, items in groups)
    out = [f"# {digest_title(date, n)}", ""]
    if note:
        out += [f"> {note}"]
    out += list(extra or [])
    out += [""]
    idx = 0
    for key, dom, items in groups:
        emoji = DOMAIN_EMOJI.get(key, "")
        out.append(f"## {emoji} {dom['name']} · {len(items)} 条")
        out.append("")
        for it in items:
            idx += 1
            out.append(f"{idx}. **{it['title']}**　" + "　".join(_chips(it, dom, merge_time=True)))
            fact = it.get("fact") or ""
            out.append(f"   {fact}　[▶ 直达]({it['url']})")
    if hint:
        out += ["", "---", f"> {hint}"]
    return "\n".join(out).rstrip() + "\n"


def render_detail(date: str, groups: list, note: str, extra=None) -> str:
    n = sum(len(items) for _, _, items in groups)
    out = [f"# {digest_title(date, n)} · 详情", ""]
    if note:
        out += [f"> {note}"]
    out += list(extra or [])
    out += [""]
    idx = 0
    for key, dom, items in groups:
        out.append(f"## {DOMAIN_EMOJI.get(key, '')} {dom['name']}")
        out.append("")
        for it in items:
            idx += 1
            out += detail_block(idx, it, dom)
    return "\n".join(out).rstrip() + "\n"


def render_html(date: str, groups: list, note: str, extra=None,
                base_url: str = "http://127.0.0.1:8765") -> str:
    import html as _html
    n = sum(len(items) for _, _, items in groups)
    e = _html.escape
    api = base_url.rstrip("/")
    title = digest_title(date, n)
    head = """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{color-scheme:light dark}
body{max-width:46rem;margin:2rem auto;padding:0 1rem;font:16px/1.65 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
h1{font-size:1.35rem;margin:.2rem 0 .6rem}
h2{font-size:1.05rem;margin:2rem 0 .6rem;opacity:.75}
.note{opacity:.7;font-size:.9rem;border-left:3px solid #8884;padding-left:.7rem;margin:.5rem 0 1rem}
details{border-top:1px solid #8883;padding:.7rem 0}
summary{cursor:pointer;list-style:none;display:block}
summary::-webkit-details-marker{display:none}
summary .t{font-weight:600;display:block}
.chips{margin:.15rem 0 .1rem}
.chip{font-size:.78rem;opacity:.65;border:1px solid #8885;border-radius:.5rem;padding:.05rem .35rem;margin-left:.35rem;white-space:nowrap}
.fact{opacity:.8;font-size:.92rem;margin:.35rem 0}
.actions{display:flex;align-items:center;gap:.6rem;flex-wrap:wrap;margin:.3rem 0}
a.go{font-size:.88rem}
.btn{font-size:.82rem;padding:.12rem .5rem;border:1px solid #8886;border-radius:.4rem;text-decoration:none;color:inherit;background:transparent;font:inherit}
.btn.saved{opacity:.55;border-color:#8884}
.body p{margin:.5rem 0}
.body b{opacity:.75;font-weight:600}
</style>
<script>
const TASTE_API = "__API__";
function tasteSeen(id) {
  var img = new Image();
  img.src = TASTE_API + "/seen?id=" + encodeURIComponent(id);
}
async function tasteSave(event, btn, id) {
  event.preventDefault();
  event.stopPropagation();
  if (btn.dataset.busy) return;
  btn.dataset.busy = "1";
  btn.textContent = "存入中…";
  try {
    const r = await fetch(TASTE_API + "/save?id=" + encodeURIComponent(id) + "&format=json");
    if (!r.ok) throw new Error("http");
    const j = await r.json();
    if (!j.ok) throw new Error("save");
    btn.textContent = "已存入信息库";
    btn.classList.add("saved");
    btn.style.pointerEvents = "none";
  } catch (err) {
    try {
      await fetch(TASTE_API + "/save?id=" + encodeURIComponent(id), {mode: "no-cors"});
      btn.textContent = "已存入信息库";
      btn.classList.add("saved");
      btn.style.pointerEvents = "none";
    } catch (err2) {
      btn.dataset.busy = "";
      btn.textContent = "保存失败，请重试";
    }
  }
}
</script>
<h1>__TITLE__</h1>""".replace("__TITLE__", e(title)).replace("__API__", api)
    parts = [head]
    if note:
        parts.append(f'<div class="note">{e(note)}</div>')
    for line in (extra or []):
        parts.append(f'<div class="note">{e(line.lstrip("> ").strip())}</div>')
    for key, dom, items in groups:
        parts.append(f"<h2>{e(DOMAIN_EMOJI.get(key, ''))} {e(dom['name'])} · {len(items)} 条</h2>")
        for it in items:
            eid = e(it["id"])
            chips = "".join(f'<span class="chip">{e(c.strip("`"))}</span>' for c in _chips(it, dom))
            body = []
            if it.get("summary"):
                body.append(f"<p><b>简介</b>　{e(it['summary'])}</p>")
            if it.get("why"):
                body.append(f"<p><b>为什么推给你</b>　{e(it['why'])}</p>")
            if it.get("look"):
                body.append(f"<p><b>看的时候留意</b>　{e(it['look'])}</p>")
            if it.get("url"):
                url = e(it["url"])
                body.append(f'<p><a class="go" href="{url}" target="_blank" rel="noreferrer" '
                            f'onclick="tasteSeen(\'{eid}\')">▶ 直达全文 ↗</a></p>')
            fact = f'<div class="fact">{e(it.get("fact", ""))}</div>' if it.get("fact") else ""
            if it.get("saved_on"):
                save = '<span class="btn saved">已存入信息库</span>'
            else:
                save = (f'<a class="btn" href="{api}/save?id={eid}&amp;quiet=1" target="saveframe" '
                        f'onclick="tasteSave(event, this, \'{eid}\')">存到信息库</a>')
            if it.get("url"):
                go = (f'<a class="go" href="{e(it["url"])}" target="_blank" rel="noreferrer" '
                      f'onclick="event.stopPropagation(); tasteSeen(\'{eid}\')">▶ 直达全文 ↗</a>')
            else:
                go = ""
            parts.append(
                f'<details ontoggle="if(this.open){{tasteSeen(\'{eid}\')}}"><summary>'
                f'<div class="t">{e(it["title"])}</div>'
                f'<div class="chips">{chips}</div>'
                f'{fact}'
                f'<div class="actions">{go}{save}</div>'
                '</summary>'
                f'<div class="body">{"".join(body)}</div>'
                '</details>')
    parts.append('<iframe name="saveframe" style="display:none" title="保存"></iframe>')
    parts.append("</html>")
    return "\n".join(parts)


def _local_service_alive(port: int, home: Path) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=0.6) as r:
            return r.read(128).decode("utf-8", "ignore").strip() == f"taste-curator:{home}"
    except Exception:
        return False


def _port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def ensure_local_service(home: Path, port: int, date: str):
    """确保本地收藏服务在跑，返回可用端口；失败返回 None。"""
    if _local_service_alive(port, home):
        return port
    chosen = port if _port_free(port) else None
    if chosen is None:
        for p in range(port + 1, port + 40):
            if _local_service_alive(p, home):
                return p
            if _port_free(p):
                chosen = p
                break
    if chosen is None:
        return None
    cmd = [sys.executable, str(Path(__file__).resolve()), "--home", str(home),
           "serve", "--port", str(chosen), "--date", date]
    try:
        kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, close_fds=True)
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
    except OSError:
        return None
    for _ in range(40):
        time.sleep(0.1)
        if _local_service_alive(chosen, home):
            return chosen
    return None


def cmd_digest(args) -> None:
    """把当天已推送的条目渲染成默认折叠的 digest（紧凑 md + 详情 md + 可选 html）。"""
    home = home_dir(args.home)
    state = load_state(home)
    date = args.date or today().isoformat()
    groups = digest_items(state, date)
    if not groups:
        sys.exit(f"{date} 没有已推送的条目。先 pick + delivered，或用 --date 指定日期。")
    n = sum(len(items) for _, _, items in groups)
    stem = digest_title(date, n)
    note = args.note or ""
    extra = filter_line(state, groups)
    hint = "" if args.no_hint else hint_line(date)
    port = args.port
    if args.html and not args.no_service:
        chosen = ensure_local_service(home, args.port, date)
        if chosen:
            port = chosen
        else:
            print("提醒（仅给模型看）：本地收藏服务没有启动，HTML 里的「存到信息库」按钮可能不可用。",
                  file=sys.stderr)
    base = f"http://127.0.0.1:{port}"
    outdir = Path(args.outdir) if args.outdir else home / "outbox"
    outdir.mkdir(parents=True, exist_ok=True)
    compact = render_compact(date, groups, note, extra, hint)
    detail = render_detail(date, groups, note, extra)
    (outdir / f"{stem}.md").write_text(compact, encoding="utf-8")
    (outdir / f"{stem}-detail.md").write_text(detail, encoding="utf-8")
    made = [str(outdir / f"{stem}.md"), str(outdir / f"{stem}-detail.md")]
    if args.html:
        (outdir / f"{stem}.html").write_text(render_html(date, groups, note, extra, base), encoding="utf-8")
        made.append(str(outdir / f"{stem}.html"))
    print(compact)
    print("---")
    print("已写入：")
    for m in made:
        print(f"  {m}")
    limit = int(state["settings"].get("fact_max", 40))
    over = [(i["id"], len(i.get("fact") or "")) for _, _, items in groups for i in items
            if len(i.get("fact") or "") > limit]
    if over:
        print(f"提醒（仅给模型看）：{len(over)} 条「一句事实」超过 {limit} 字——"
              + "、".join(f"{i}({n})" for i, n in over), file=sys.stderr)


def cmd_show(args) -> None:
    """展开第 N 条（或按 id）：直接输出这一条的详情块。"""
    home = home_dir(args.home)
    state = load_state(home)
    date = args.date or latest_delivery_date(state)
    if args.pick:
        item, items = item_by_pick(state, args.pick, date)
        idx = items.index(item) + 1
    elif args.id:
        item = find_item(state, args.id)
        idx = 1
    else:
        sys.exit("需要 --pick N 或 --id")
    dom = state["domains"][item["domain"]]
    if not getattr(args, "no_record", False) and item.get("opens", 0) == 0:
        item["opens"] = 1
        item["opened_on"] = today().isoformat()
        _feedback(state, item, "open")
        save_state(home, state)
    print("\n".join(detail_block(idx, item, dom)).rstrip())


def cmd_export(args) -> None:
    home = home_dir(args.home)
    state = load_state(home)
    out = Path(args.out) if args.out else home / f"taste-curator-backup-{today().isoformat()}.json"
    out.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出：{out}")
    print(f"  条目 {len(state['items'])}，信号 {len(state.get('events', []))} 条，域 {len(state['domains'])} 个")
    print("换设备：在另一台机器跑 curator.py import --file <这个文件>")


def cmd_import(args) -> None:
    home = home_dir(args.home)
    src = Path(args.file)
    if not src.exists():
        sys.exit(f"文件不存在：{src}")
    try:
        data = json.loads(src.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        sys.exit(f"不是合法 JSON：{e}")
    if not isinstance(data, dict) or "domains" not in data or "items" not in data:
        sys.exit("这不像一份 taste-curator 档案（缺 domains / items）")
    if state_path(home).exists() and not args.force:
        sys.exit(f"已有档案：{state_path(home)}\n覆盖会先备份为 .bak，确认请加 --force")
    state = migrate(data)
    save_state(home, state)
    print(f"已导入：{len(state['items'])} 条条目、{len(state.get('events', []))} 条信号 → {state_path(home)}")
    print("打开：curator.py status")


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="curator.py", description="个人品味策展档案与隐式反馈引擎")
    p.add_argument("--home", help="档案目录（默认 $TASTE_HOME 或 ~/.taste-curator）")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="创建档案")
    s.add_argument("--force", action="store_true")
    s.add_argument("--domains", help="建档案时顺手建领域，格式 key:名称,key:名称；不填就是空档案，第一次用先定 5 个细分领域")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("status", help="档案摘要")
    s.add_argument("--domain")
    s.add_argument("--all", action="store_true", help="连关闭的域一起显示")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("domain", help="管理信息域")
    d = s.add_subparsers(dest="daction", required=True)
    q = d.add_parser("list", help="列出自己的领域与当前状态")
    q.set_defaults(func=cmd_domain)
    q = d.add_parser("add", help="新增域（内置或自定义）")
    q.add_argument("--key", required=True, help="域标识，如 podcast 或 木工")
    q.add_argument("--name", help="显示名（自定义域必填）")
    q.add_argument("--prefix", help="条目 id 前缀，2-3 字母")
    q.add_argument("--k", type=int, help="每天条数")
    q.add_argument("--minutes", type=int, help="每天分钟数")
    q.set_defaults(func=cmd_domain)
    for act in ("enable", "disable", "remove", "set"):
        q = d.add_parser(act)
        q.add_argument("--key", required=True)
        q.add_argument("--name")
        q.add_argument("--prefix")
        q.add_argument("--k", type=int)
        q.add_argument("--minutes", type=int)
        q.add_argument("--force", action="store_true")
        q.set_defaults(func=cmd_domain)

    s = sub.add_parser("tag", help="管理兴趣标签")
    s.add_argument("action", choices=["add", "rm", "list", "set"])
    s.add_argument("--domain", required=True)
    s.add_argument("--tag")
    s.add_argument("--parent")
    s.add_argument("--weight", type=float)
    s.add_argument("--top", type=int, default=20)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_tag)

    s = sub.add_parser("add", help="加入一个候选条目")
    s.add_argument("--domain", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--creator")
    s.add_argument("--tags", help="逗号分隔")
    s.add_argument("--dims", action="append", help="name=0..1，可多次")
    s.add_argument("--url", help="直达链接（强烈建议，没有它不会进推送）")
    s.add_argument("--note")
    s.add_argument("--minutes", type=int, help="预计消费分钟数")
    s.add_argument("--published", help="原文发布日期 YYYY-MM-DD（旧文会标「常青」）")
    s.add_argument("--provenance", default="agent_search",
                   choices=["agent_search", "screenshot", "user_list", "platform", "other"])
    s.add_argument("--explore", action="store_true")
    s.set_defaults(func=cmd_add)

    s = sub.add_parser("ingest", help="从文本清单导入")
    s.add_argument("--domain", required=True)
    s.add_argument("--file", required=True)
    s.add_argument("--tags", help="所有条目共用的标签，逗号分隔")
    s.add_argument("--url", help="共用链接（一般不用）")
    s.add_argument("--minutes", type=int, help="每条预计分钟数")
    s.add_argument("--published", help="原文发布日期 YYYY-MM-DD")
    s.add_argument("--format", default="artist-first", choices=["artist-first", "title-first"])
    s.add_argument("--provenance", default="screenshot",
                   choices=["agent_search", "screenshot", "user_list", "platform", "other"])
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("plan", help="今日计划")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("pick", help="按分数选品")
    s.add_argument("--domain", required=True)
    s.add_argument("--k", type=int, default=5)
    s.add_argument("--min-pred", type=float)
    s.add_argument("--include-delivered", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_pick)

    s = sub.add_parser("delivered", help="标记已推送")
    s.add_argument("--ids", required=True, help="逗号分隔")
    s.add_argument("--explore", help="其中属于探索位的 id，逗号分隔")
    s.add_argument("--date")
    s.set_defaults(func=cmd_delivered)

    s = sub.add_parser("card", help="给选中条目写卡片文案（事实/简介/为什么/留意）")
    s.add_argument("--id")
    s.add_argument("--fact")
    s.add_argument("--summary")
    s.add_argument("--why")
    s.add_argument("--look")
    s.add_argument("--published")
    s.add_argument("--from-file", dest="from_file", help='JSON：{"条目id": {"fact": "...", ...}}')
    s.set_defaults(func=cmd_card)

    s = sub.add_parser("digest", help="渲染当日 digest（默认折叠：紧凑版 + 详情版）")
    s.add_argument("--date")
    s.add_argument("--note", help="顶部一句说明")
    s.add_argument("--outdir")
    s.add_argument("--html", action="store_true", help="另存一个可折叠、带「存到信息库」按钮的 html")
    s.add_argument("--no-hint", action="store_true", help="不附触发语提示")
    s.add_argument("--port", type=int, default=8765, help="本地收藏服务的端口（html 按钮用）")
    s.add_argument("--no-service", action="store_true",
                   help="不自动拉起本地收藏服务（测试/离线预览；按钮将不可用）")
    s.set_defaults(func=cmd_digest)

    s = sub.add_parser("linkcheck", help="在当前网络检查直达链接是否可打开")
    s.add_argument("--ids", help="要检查的条目 id，逗号分隔；不填则检查某天已推送条目")
    s.add_argument("--date", help="配合不填 --ids，检查哪一天")
    s.add_argument("--timeout", type=float, default=6.0, help="单条超时秒数")
    s.set_defaults(func=cmd_linkcheck)

    s = sub.add_parser("filter", help="设置筛选条件（自然语言硬约束）")
    s.add_argument("action", choices=["add", "rm", "list"])
    s.add_argument("--domain", help="不填则对所有域生效")
    s.add_argument("--text")
    s.add_argument("--index", type=int, help="rm 时用，从 1 开始")
    s.set_defaults(func=cmd_filter)

    for kind, help_text, fn in (
        ("open", "打开过（点开详情/链接）：记一票，第一次打开更新权重", cmd_open),
        ("save", "存到信息库：写 markdown + 强正信号", cmd_save),
        ("dismiss", "明确不感兴趣：记负分，以后少推这类", cmd_dismiss),
    ):
        s = sub.add_parser(kind, help=help_text)
        s.add_argument("--id")
        s.add_argument("--pick", type=int, help="当天 digest 里的第 N 条")
        s.add_argument("--date", help="配合 --pick，指定哪天的 digest")
        if kind == "dismiss":
            s.add_argument("--reason")
            s.add_argument("--dim", action="append", help="维度反馈，如 energy=-1")
        s.set_defaults(func=fn)

    s = sub.add_parser("library", help="看信息库里都存了什么")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_library)

    s = sub.add_parser("serve", help="本地网页版：点链接自动记打开，按钮存信息库")
    s.add_argument("--date")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--browser", action="store_true")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("week", help="近 7 天复盘数据")
    s.add_argument("--date")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_week)

    s = sub.add_parser("show", help="展开第 N 条的详情（对应「展开第 2 条」，默认也记一次打开）")
    s.add_argument("--pick", type=int)
    s.add_argument("--id")
    s.add_argument("--date")
    s.add_argument("--no-record", action="store_true", help="只看，不记打开")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("export", help="导出档案（备份 / 换设备）")
    s.add_argument("--out")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("import", help="导入档案")
    s.add_argument("--file", required=True)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_import)

    return p


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
