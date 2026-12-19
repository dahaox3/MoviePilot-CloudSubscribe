"""影片身份、季集和偏好筛选。"""

import re
import regex
import unicodedata
from collections import Counter
from typing import Optional

from app.schemas.types import MediaType

from ...core.search import SearchQuery
from ..magnet import media_titles
from ..matching import extract_season, media_aliases, resource_title_matches, unique_texts
from .client import YihuaClient

_SEASON = re.compile(r"(?i)(?<![a-z])s(?:eason)?[ ._-]*(\d{1,3})(?!\d)")
_EPISODE = re.compile(r"(?i)(?<![a-z])(?:ep?|第)[ ._-]*(\d{1,4})(?!\d)(?:[ ._]*[-~至][ ._]*(?:ep?)?(\d{1,4})(?!\d))?(?:集|话)?")
_PACK = re.compile(r"全\s*\d*\s*[集话季]|合集|完结|\bcomplete\b", re.I)
_RES = re.compile(r"(?i)(?<!\d)(2160p?|1080[pi]?|720p?|480p?|4k|8k)(?!\d)")
_RISK = re.compile(r"预告片|花絮|电影解说|枪版|偷拍|trailer|soundtrack|(?<![a-z])(?:sample|hdcam|camrip|xxx)(?![a-z])", re.I)
_SUB_NORMALIZE = str.maketrans("簡體雙語內掛軟無帶僅組嵌", "简体双语内挂软无带仅组嵌")
_NO_ZH = re.compile(
    r"(?:无|没有|不(?:带|含|配)|缺少|未(?:带|含|配)|暂无)(?:任何)?(?:[简繁体中文英日韩双语特效]{0,10})(?:字|字幕|中)"
    r"|(?:字幕|中字)(?:[:：]?无|另下|需另|自行下载)|仅(?:英|日|韩)(?:文)?字"
    r"|(?<![a-z])(?:no[ ._-]*(?:zh|chinese|chs|cht)?[ ._-]*subs?|unsubbed|subless)(?![a-z])", re.I)
_ZH_CAPTION = re.compile(
    r"(?:中(?:文)?|[简繁](?:体)?(?:中(?:文)?)?|简繁(?:体)?)(?:英|日|韩|法|粤)?"
    r"(?:双语|双|多语|双语特效|特效|内封|内嵌|内置|外挂|硬|软|官方|机翻|精校){0,3}字(?:幕)?(?!幕?组)"
    r"|(?:内嵌|内封|外挂|内置|字幕[:：]?)(?:简体中文|繁体中文|中英|简繁|简中|繁中|中文)(?!配音|音轨|版)"
    r"|(?<![a-z])(?:chs|cht|chinese|zh(?:[-_](?:cn|tw|hans|hant))?)[ ._-]*(?:subs?(?:titles?)?|srt|ass|ssa|vtt)(?![a-z])"
    r"|(?<![a-z])(?:subs?(?:titles?)?)[ .:_-]*(?:chs|cht|chinese|zh(?:[-_](?:cn|tw|hans|hant))?)(?![a-z])", re.I)


def subtitle_marker(text: str) -> str:
    """只承认明确的中文字幕标注，音轨和标题使用的语言不能证明有字幕。"""
    normalized = unicodedata.normalize("NFKC", text).translate(_SUB_NORMALIZE)
    compact = re.sub(r"[\s._·/|&+、-]+", "", normalized)
    if _NO_ZH.search(compact) or _NO_ZH.search(normalized):
        return ""
    match = _ZH_CAPTION.search(normalized) or _ZH_CAPTION.search(compact)
    return match[0] if match else ""


def episodes(text: str) -> set[int]:
    """识别单集与有边界的连集，避免把季号当成集号。"""
    result = set()
    text = re.sub(r"第[一二三四五六七八九十百零〇两0-9]+季", " ", text)
    for match in _EPISODE.finditer(text):
        if match[0].startswith("第") and not match[0].endswith(("集", "话")):
            continue
        start = int(match[1])
        end = int(match[2] or start)
        if 0 <= end - start < 500:
            result.update(range(start, end + 1))
    return result


def _pref(sub, field, text):
    pattern = getattr(sub, field, None)
    if not pattern:
        return None
    try:
        # 与 MP 订阅卡片的正则字段兼容，限制单条规则执行时间。
        return bool(regex.search(str(pattern), text, regex.I, timeout=0.04))
    except (TimeoutError, ValueError, TypeError, regex.error):
        return None


def assess(row: dict, query: SearchQuery, titles: list[str]) -> tuple[Optional[dict], str]:
    """冲突项剔除，信息不足的结果单列为待核对。"""
    title = unicodedata.normalize("NFKC", row["title"]).replace("_", " ")
    if _RISK.search(title):
        return None, "预告或非正片"
    seasons = {int(n) for n in _SEASON.findall(title)}
    season = extract_season(title)
    if season is not None:
        seasons.add(season)
    ids = episodes(title)
    normalized = re.sub(r"(?i)(?=第.{1,5}[季集话]|s\d{1,3}(?:e\d|\b)|ep?\d{1,4}\b)", " ", title)
    if not resource_title_matches(normalized, titles):
        return None, "片名不符"
    reasons, warnings = ["片名匹配"], []
    sub = query.subscribe
    year = str(getattr(query.mediainfo, "year", "") or "")[:4]
    years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d|[pi])", title, re.I))
    # 片名本身可能是年份，例如 1917 或 2012。
    years -= {t for t in titles if t.isdigit() and t != year}
    tv = query.media_type == MediaType.TV
    if tv:
        if seasons and query.season is not None and seasons != {int(query.season)}:
            return None, "季号不符"
        if not seasons:
            warnings.append("季号未标明")
        else:
            reasons.append(f"第 {min(seasons)} 季")
        wanted = set(query.target_episodes)
        if ids and wanted and not wanted.intersection(ids):
            return None, "没有缺集"
        if ids:
            reasons.append("含 " + "、".join(f"E{e:02d}" for e in sorted(ids & wanted or ids)[:6]))
        elif _PACK.search(title):
            warnings.append("合集，需核实集数")
        else:
            warnings.append("集数未标明")
        if wanted and (not ids or ids - wanted):
            warnings.append("可能含已有集数")
    else:
        if seasons or ids:
            return None, "类型不符"
        if years and year and year not in years:
            return None, "年份不符"
        if year and year in years:
            reasons.append(f"{year} 年")
        else:
            warnings.append("年份待核对")
    if _pref(sub, "exclude", title) or _pref(sub, "include", title) is False:
        return None, "订阅规则排除"
    caption = subtitle_marker(row["title"])
    if not caption:
        return None, "未明确标注中文字幕"
    res = _RES.search(title)
    resolution = res[0].upper().replace("P", "p") if res else ""
    video = title.replace("4K", "4K 2160p").replace("2160p", "2160p 4K")
    bonus = 0
    for key, label in (("resolution", "分辨率"), ("quality", "质量"), ("effect", "特效")):
        if not getattr(sub, key, None):
            continue
        if _pref(sub, key, video):
            reasons.append(label + "符合偏好")
            bonus += 12
        else:
            warnings.append(label + "需核对")
    points = 40 + bonus + (10 if not warnings else 0) + min(len(ids & set(query.target_episodes)), 8)
    return dict(row, score=points, resolution=resolution, subtitle=caption, reasons=reasons, review=warnings,
                pending_resolution=True, provider_data={"resource_id": row["resource_ref"]}), ""


class YihuaService:
    """只查移花宫，查询与离线提交彼此独立。"""

    def __init__(self, client: YihuaClient):
        self.client = client

    def collect(self, query: SearchQuery):
        """返回候选及过滤汇总，优先使用主标题和原名。"""
        sub = query.subscribe
        titles = unique_texts([getattr(sub, "name", ""), *media_titles(query.mediainfo),
                               *media_aliases(query.mediainfo)])
        titles = [s for s in titles if 1 <= len(s) <= 120][:20]
        if not titles:
            return [], {}
        terms = unique_texts([query.keyword, *titles])
        terms = [s for s in terms if s.strip()][:2]
        seen, selected, rejects = set(), [], Counter()
        for term in terms:
            for row in self.client.search(term):
                key = row["resource_ref"].lower()
                if key in seen:
                    continue
                seen.add(key)
                item, reason = assess(row, query, titles)
                if item:
                    selected.append(item)
                else:
                    rejects[reason] += 1
        # 两个片名的候选统一比较，先按字节数排好再截断，只有同大小才比较偏好。
        selected.sort(key=lambda item: (item["size"], item["score"], item["recent"]), reverse=True)
        return selected[:min(20, query.result_limit or 12)], dict(rejects)

    def search(self, query: SearchQuery) -> list[dict]:
        """返回尚未解析的磁力候选供 CloudSubscribe 展示。"""
        return self.collect(query)[0]

    def resolve(self, **kwargs) -> dict:
        """核实当前可用的公开链接。"""
        ref = str(kwargs.get("resource_id") or "")
        return {"resource_type": "magnet", "url": self.client.resolve(ref), "resource_ref": ref}
