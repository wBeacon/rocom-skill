#!/usr/bin/env python3
"""Query the Roco Kingdom World (洛克王国：世界) B站Wiki via MediaWiki API.

Usage:
    python3 wiki_query.py search <keyword> [--limit N]
    python3 wiki_query.py spirit <name>
    python3 wiki_query.py skill <name>
    python3 wiki_query.py item <name>
    python3 wiki_query.py category <name> [--limit N]
    python3 wiki_query.py page <title>

All output is JSON to stdout.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://wiki.biligame.com/rocom/api.php"
DEFAULT_LIMIT = 20
REQUEST_TIMEOUT = 15


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def api_get(params: dict) -> dict:
    params.setdefault("format", "json")
    url = f"{API_BASE}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "rocom-skill/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return {"error": {"code": e.code, "info": str(e)}}
    except urllib.error.URLError as e:
        return {"error": {"code": "network", "info": str(e.reason)}}


# ---------------------------------------------------------------------------
# Template parser – turns  {{模板名|k=v|k2=v2}} into a dict
# ---------------------------------------------------------------------------

def parse_template(wikitext: str, template_name: str | None = None) -> dict | None:
    """Extract the first matching template from wikitext into a dict.

    Handles nested braces (e.g. links inside values) by brace-depth counting.
    """
    start_marker = "{{" + template_name if template_name else "{{"
    idx = wikitext.find(start_marker)
    if idx == -1:
        return None

    depth = 0
    begin = idx
    end = -1
    i = idx
    while i < len(wikitext):
        if wikitext[i:i + 2] == "{{":
            depth += 1
            i += 2
        elif wikitext[i:i + 2] == "}}":
            depth -= 1
            if depth == 0:
                end = i + 2
                break
            i += 2
        else:
            i += 1

    if end == -1:
        return None

    inner = wikitext[begin + 2:end - 2]

    parts = _split_template_params(inner)
    if not parts:
        return None

    result = {"_template": parts[0].strip()}
    for part in parts[1:]:
        if "=" in part:
            k, v = part.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def _split_template_params(text: str) -> list[str]:
    """Split template params by '|', respecting nested {{ }} and [[ ]]."""
    parts: list[str] = []
    buf: list[str] = []
    depth_brace = 0
    depth_bracket = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if text[i:i + 2] == "{{":
            depth_brace += 1
            buf.append("{{")
            i += 2
            continue
        if text[i:i + 2] == "}}":
            depth_brace -= 1
            buf.append("}}")
            i += 2
            continue
        if text[i:i + 2] == "[[":
            depth_bracket += 1
            buf.append("[[")
            i += 2
            continue
        if text[i:i + 2] == "]]":
            depth_bracket -= 1
            buf.append("]]")
            i += 2
            continue
        if ch == "|" and depth_brace == 0 and depth_bracket == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf))
    return parts


def extract_plain_text(wikitext: str) -> str:
    """Rough wikitext-to-plaintext conversion for readable summaries."""
    text = wikitext
    text = re.sub(r"\{\{颜色\|[^|]*\|([^}]*)\}\}", r"\1", text)
    text = re.sub(r"\{\{#CSS:[^}]*\}\}", "", text, flags=re.DOTALL)
    text = re.sub(r"\{\{[^}]*\}\}", "", text)
    text = re.sub(r"\[\[文件:[^\]]*\]\]", "", text)
    text = re.sub(r"\[\[[^|\]]*\|([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"'''([^']*)'''", r"\1", text)
    text = re.sub(r"''([^']*)''", r"\1", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<div[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</div>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"==+\s*", "## ", text)
    text = re.sub(r"\s*==+", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_search(keyword: str, limit: int = DEFAULT_LIMIT) -> dict:
    data = api_get({
        "action": "query",
        "list": "search",
        "srsearch": keyword,
        "srlimit": limit,
    })
    if "error" in data:
        return data
    results = []
    for item in data.get("query", {}).get("search", []):
        results.append({
            "title": item["title"],
            "pageid": item["pageid"],
            "snippet": re.sub(r"<[^>]+>", "", item.get("snippet", "")),
        })
    return {"query": keyword, "count": len(results), "results": results}


def cmd_spirit(name: str) -> dict:
    data = api_get({"action": "parse", "page": name, "prop": "wikitext"})
    if "error" in data:
        suggestions = _search_suggestions(name, "精灵")
        return {"error": f"未找到精灵「{name}」", "suggestions": suggestions}

    wikitext = data["parse"]["wikitext"]["*"]
    tpl = parse_template(wikitext, "精灵信息")
    if not tpl:
        suggestions = _search_suggestions(name, "精灵")
        return {"error": f"页面「{name}」不是精灵页面", "suggestions": suggestions}

    stats = {}
    for key in ("生命", "物攻", "魔攻", "物防", "魔防", "速度"):
        val = tpl.get(key, "")
        stats[key] = int(val) if val.isdigit() else val

    skills_raw = tpl.get("技能", "")
    skills = [s.strip() for s in skills_raw.split(",") if s.strip()]

    bloodline_raw = tpl.get("血脉技能", "")
    bloodline = [s.strip() for s in bloodline_raw.split(",") if s.strip()]

    stones_raw = tpl.get("可学技能石", "")
    stones = [s.strip() for s in stones_raw.split(",") if s.strip()]

    locations_raw = tpl.get("分布地区", "")
    locations = [s.strip() for s in locations_raw.replace("/", ",").split(",") if s.strip()]

    return {
        "name": tpl.get("精灵名称", name),
        "form": tpl.get("精灵形态", ""),
        "stage": tpl.get("精灵阶段", ""),
        "type": tpl.get("精灵类型", ""),
        "primary_attr": tpl.get("主属性", ""),
        "secondary_attr": tpl.get("2属性", ""),
        "trait": tpl.get("特性", ""),
        "trait_desc": tpl.get("特性描述", ""),
        "stats": stats,
        "stats_total": sum(v for v in stats.values() if isinstance(v, int)),
        "skills": skills,
        "skill_unlock_levels": tpl.get("技能解锁等级", ""),
        "bloodline_skills": bloodline,
        "learnable_stones": stones,
        "locations": locations,
        "description": tpl.get("精灵描述", ""),
        "atlas_tasks": tpl.get("图鉴课题", ""),
        "has_shiny": tpl.get("是否有异色", ""),
        "evolution_condition": tpl.get("进化条件", ""),
        "size": tpl.get("体型", ""),
        "weight": tpl.get("重量", ""),
    }


def cmd_skill(name: str) -> dict:
    data = api_get({"action": "parse", "page": name, "prop": "wikitext"})
    if "error" in data:
        suggestions = _search_suggestions(name, "技能")
        return {"error": f"未找到技能「{name}」", "suggestions": suggestions}

    wikitext = data["parse"]["wikitext"]["*"]
    tpl = parse_template(wikitext, "技能信息")
    if not tpl:
        suggestions = _search_suggestions(name, "技能")
        return {"error": f"页面「{name}」不是技能页面", "suggestions": suggestions}

    power_raw = tpl.get("威力", "0")
    cost_raw = tpl.get("耗能", "0")

    return {
        "name": tpl.get("技能名称", name),
        "attribute": tpl.get("属性", ""),
        "category": tpl.get("技能类别", ""),
        "cost": int(cost_raw) if cost_raw.isdigit() else cost_raw,
        "power": int(power_raw) if power_raw.isdigit() else power_raw,
        "effect": tpl.get("效果", ""),
        "description": tpl.get("描述", ""),
        "version": tpl.get("技能版本", ""),
    }


def cmd_item(name: str) -> dict:
    data = api_get({"action": "parse", "page": name, "prop": "wikitext"})
    if "error" in data:
        suggestions = _search_suggestions(name, "道具")
        return {"error": f"未找到道具「{name}」", "suggestions": suggestions}

    wikitext = data["parse"]["wikitext"]["*"]
    tpl = parse_template(wikitext, "物品信息")
    if not tpl:
        suggestions = _search_suggestions(name, "道具")
        return {"error": f"页面「{name}」不是道具页面", "suggestions": suggestions}

    return {
        "name": tpl.get("物品名称", name),
        "rarity": tpl.get("稀有度", ""),
        "main_category": tpl.get("主分类", ""),
        "sub_category": tpl.get("次分类", ""),
        "usage": tpl.get("用途", ""),
        "description": tpl.get("描述", ""),
        "source": tpl.get("来源", ""),
        "version": tpl.get("道具版本", ""),
    }


def cmd_category(name: str, limit: int = DEFAULT_LIMIT) -> dict:
    data = api_get({
        "action": "query",
        "list": "categorymembers",
        "cmtitle": f"Category:{name}",
        "cmlimit": limit,
    })
    if "error" in data:
        return data
    members = data.get("query", {}).get("categorymembers", [])
    has_more = "continue" in data
    return {
        "category": name,
        "count": len(members),
        "has_more": has_more,
        "members": [{"title": m["title"], "pageid": m["pageid"]} for m in members],
    }


def cmd_page(title: str) -> dict:
    data = api_get({"action": "parse", "page": title, "prop": "wikitext"})
    if "error" in data:
        return {"error": f"未找到页面「{title}」"}

    wikitext = data["parse"]["wikitext"]["*"]
    tpl = parse_template(wikitext)
    plain = extract_plain_text(wikitext)

    result: dict = {"title": data["parse"]["title"], "pageid": data["parse"]["pageid"]}
    if tpl:
        result["template"] = tpl
    if plain:
        result["content"] = plain[:3000]
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _search_suggestions(keyword: str, context: str = "") -> list[str]:
    query = f"{keyword} {context}".strip()
    data = api_get({
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": 5,
    })
    results = data.get("query", {}).get("search", [])
    return [r["title"] for r in results]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="洛克王国世界 Wiki 查询工具")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_search = subparsers.add_parser("search", help="搜索 Wiki 页面")
    p_search.add_argument("keyword", help="搜索关键词")
    p_search.add_argument("--limit", type=int, default=DEFAULT_LIMIT)

    p_spirit = subparsers.add_parser("spirit", help="查询精灵信息")
    p_spirit.add_argument("name", help="精灵名称")

    p_skill = subparsers.add_parser("skill", help="查询技能信息")
    p_skill.add_argument("name", help="技能名称")

    p_item = subparsers.add_parser("item", help="查询道具信息")
    p_item.add_argument("name", help="道具名称")

    p_cat = subparsers.add_parser("category", help="列出分类下的页面")
    p_cat.add_argument("name", help="分类名称")
    p_cat.add_argument("--limit", type=int, default=DEFAULT_LIMIT)

    p_page = subparsers.add_parser("page", help="获取页面内容")
    p_page.add_argument("title", help="页面标题")

    args = parser.parse_args()

    if args.command == "search":
        result = cmd_search(args.keyword, args.limit)
    elif args.command == "spirit":
        result = cmd_spirit(args.name)
    elif args.command == "skill":
        result = cmd_skill(args.name)
    elif args.command == "item":
        result = cmd_item(args.name)
    elif args.command == "category":
        result = cmd_category(args.name, args.limit)
    elif args.command == "page":
        result = cmd_page(args.title)
    else:
        parser.print_help()
        sys.exit(1)

    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
