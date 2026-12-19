"""只读取固定站点的公开查询页和用户选中的详情页。"""

import re
import time
from collections import OrderedDict
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from requests import Session
from requests.exceptions import ConnectionError, ProxyError, Timeout

from app.core.config import settings

from ..magnet import parse_size_str

BASE = "https://yhg007.com"
HASH = r"[a-fA-F0-9]{40}"
_SIZE_PAGE = re.compile(r"/search-(?:[a-zA-Z0-9._~-]|%[0-9a-fA-F]{2}){1,1200}-1-1-1\.html")
_PAGE_LIMIT = 3
_BAD_FILE = re.compile(r"\.(?:exe|msi|cmd|bat|js|scr|lnk|apk|iso\.exe|ps1|vbs|com|url|zip|rar|7z)\b", re.I)


class SearchError(Exception):
    """可向用户展示的渠道错误，不记录原始请求。"""


def _cooldown(value: str) -> int:
    """尊重站点要求的等待时间，拒绝与限流至少等待半小时。"""
    try:
        seconds = int(value) if value.isdecimal() else int(parsedate_to_datetime(value).timestamp() - time.time()) + 1
        return max(1800, seconds)
    except (ValueError, TypeError, OverflowError, OSError):
        return 1800


def parse_page(html: bytes | BeautifulSoup) -> list[dict]:
    """只收录影视分类且详情地址可验证的结果。"""
    doc = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, "html.parser")
    rows = doc.select("article.zsky-result-row")
    if not rows and not doc.select_one(".zsky-empty-card"):
        raise SearchError("搜索页结构已变化或需要验证，已暂停本轮搜索")
    items = []
    valid = 0
    for row in rows:
        link = row.select_one("a.zsky-result-link[href]")
        match = link and re.fullmatch(r"/hash/(" + HASH + r")\.html", link["href"])
        label = row.select_one(".yh-category-label")
        if not match or not label:
            continue
        valid += 1
        if label.get_text(strip=True) not in {"影视", "电影", "剧集", "电视剧", "动漫", "动画", "视频", "综艺"}:
            continue
        for tag in link.select(".zsky-result-category"):
            tag.decompose()
        name = " ".join(link.get_text().split())
        if not name or len(name) > 360 or _BAD_FILE.search(name):
            continue
        meta = {}
        for span in row.select(".zsky-result-meta span"):
            key, _, val = span.get_text(strip=True).replace("：", ":").partition(":")
            meta[key.strip()] = val.strip()
        items.append(dict(title=name, resource_ref=match[1], source_url=BASE + link["href"],
                          resource_type="magnet", url="", size=parse_size_str(meta.get("大小")),
                          update_time=meta.get("添加时间", ""), recent=meta.get("最近下载", "")))
    if rows and not valid:
        raise SearchError("暂时无法识别站点返回的条目，请稍后再试")
    return items


class YihuaClient:
    """限速、短时缓存并在站点繁忙时停止请求。"""

    def __init__(self):
        self._lock = Lock()
        self._cache = OrderedDict()
        self._next = self._blocked = 0.0

    def _pace(self):
        now = time.monotonic()
        if now < self._blocked:
            raise SearchError("站点暂时不可用，正在等待下次重试")
        time.sleep(max(self._next - now, 0))
        self._next = time.monotonic() + 1.6

    def _open(self, session: Session, path: str, **kwargs):
        self._pace()
        method = session.post if "data" in kwargs else session.get
        return method(BASE + path, timeout=10, allow_redirects=False, verify=True, stream=True, **kwargs)

    def _search_form(self, session: Session, keyword: str) -> list[dict]:
        """原站筛选表单的 category=1 是影视，order=1 是文件大小。"""
        fields = {"q": keyword, "category": "1", "order": "1", "size_range": "all", "time_range": "all"}
        with self._open(session, "/search-filter", params=fields, headers={"Referer": BASE + "/"}) as res:
            if res.status_code not in (301, 302, 303):
                return parse_page(self._read(res))
            location = urlsplit(urljoin(BASE + "/", res.headers.get("Location", "")))
            if (location.scheme != "https" or location.netloc != urlsplit(BASE).netloc
                    or location.query or location.fragment or not _SIZE_PAGE.fullmatch(location.path)):
                raise SearchError("站点返回了非搜索页，已停止本次请求")
        path, referer, hits = location.path, BASE + "/", []
        for page in range(1, _PAGE_LIMIT + 1):
            with self._open(session, path, headers={"Referer": referer}) as res:
                doc = BeautifulSoup(self._read(res), "html.parser")
            hits.extend(parse_page(doc))
            # 只翻本站同一关键词和排序的相邻下一页，不跟随任意链接。
            next_path = location.path.removesuffix("1.html") + str(page + 1) + ".html"
            nxt = next((a for a in doc.select("a[href]") if a.get_text(strip=True) == "下一页"), None)
            if not nxt:
                break
            dest = urlsplit(urljoin(BASE + "/", nxt["href"]))
            if (dest.scheme != "https" or dest.netloc != location.netloc or dest.path != next_path
                    or dest.fragment or parse_qs(dest.query) != {"pager_direction": ["next"], "time_range": ["all"]}):
                break
            referer, path = BASE + path, next_path + "?pager_direction=next&time_range=all"
        return hits

    def _get(self, path: str, *, keyword: str = "") -> bytes | list[dict]:
        try:
            # 只沿用宿主的网络代理。匿名表单会话在本次查询后关闭，不读取 netrc 或已有登录态。
            with Session() as session:
                session.trust_env = False
                session.proxies.update(settings.PROXY or {})
                session.headers.update({"Accept": "text/html", "User-Agent": "MoviePilot-Yihua/1.0"})
                with self._open(session, "/") as response:
                    self._read(response)
                if keyword:
                    return self._search_form(session, keyword)
                with self._open(session, path, headers={"Referer": BASE + "/"}) as response:
                    return self._read(response)
        except SearchError:
            self._blocked = max(self._blocked, time.monotonic() + 60)
            raise
        except (ConnectionError, Timeout) as exc:
            self._blocked = time.monotonic() + 60
            error = "MP 代理连接失败" if isinstance(exc, ProxyError) else "移花宫连接失败或超时"
            raise SearchError(error + "，请稍后重试") from exc
        except Exception as exc:
            self._blocked = time.monotonic() + 60
            raise SearchError("暂时无法读取移花宫页面") from exc

    def _read(self, response) -> bytes:
        if response.status_code in {403, 429}:
            wait = _cooldown(response.headers.get("Retry-After", ""))
            self._blocked = time.monotonic() + wait
            reason = "站点拒绝访问或要求验证" if response.status_code == 403 else "站点限流"
            raise SearchError(f"{reason}，已暂停 {(wait + 59) // 60} 分钟")
        if response.status_code != 200:
            raise SearchError(f"移花宫暂时不可用（HTTP {response.status_code}）")
        data = bytearray()
        for block in response.iter_content(65536):
            data.extend(block)
            if len(data) > 2_000_000:
                raise SearchError("站点返回的页面异常，已停止读取")
        return bytes(data)

    def search(self, keyword: str) -> list[dict]:
        """使用站点公开的搜索结果页，避免将用户配置发往第三方。"""
        key = " ".join(keyword.lower().split())[:100]
        if not key:
            return []
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            hits = self._get("/search-filter", keyword=key)
            self._cache[key] = (time.monotonic() + 180, hits)
            self._cache.move_to_end(key)
            if len(self._cache) > 96:
                self._cache.popitem(last=False)
            return hits

    def resolve(self, ref: str) -> str:
        """在用户确认后核对详情页实际提供的同一资源，不接受外部 URL。"""
        if not re.fullmatch(HASH, ref):
            raise SearchError("候选标识无效")
        with self._lock:
            doc = BeautifulSoup(self._get(f"/hash/{ref}.html"), "html.parser")
        for tag in doc.select("a.zsky-resource-download[href]"):
            url = tag["href"]
            if re.fullmatch(r"magnet:\?xt=urn:btih:" + ref, url, re.I):
                return url
        raise SearchError("详情页没有可核实的公开链接，未提交")
