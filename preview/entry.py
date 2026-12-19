"""网盘订阅助手的候选确认模式。打包时替换完整模式入口，不加载任何自动转存钩子。"""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event as StopEvent, RLock
from types import SimpleNamespace

from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool

from app.chain.subscribe import SubscribeChain, _subscribe_recognize_kwargs, build_subscribe_meta
from app.core.event import Event, eventmanager
from app.core.plugin import PluginManager
from app.core.security import verify_token
from app.db.subscribe_oper import SubscribeOper
from app.log import logger
from app.plugins import _PluginBase
from app.schemas.types import EventType, MediaType

from .core.search import SearchCapability, SearchQuery
from .search.yihuagong.client import SearchError
from .search.yihuagong.definition import YihuaDefinition
from .search.yihuagong.service import assess
from .search.magnet import media_titles
from .search.matching import media_aliases

_KEY = "yihuagong_preview_v1"
_POLICY = "zh-subtitle-size-v1"
_ACTIVE = {"N", "R"}


def _admin(user=Depends(verify_token)):
    if not user.super_user:
        raise HTTPException(403, "仅管理员可操作")
    return user


class SearchRequest(BaseModel):
    """只接受已有订阅 ID，0 用于开源影片检索测试。"""

    sid: int = Field(ge=0)


class Submission(SearchRequest):
    """只能确认服务端为此订阅保存的候选。"""

    ref: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    confirmed: StrictBool


class Options(BaseModel):
    """自动搜索开关，不影响 MP 原来的订阅设置。"""

    auto: StrictBool


def _eligible(sub):
    return bool(sub and sub.state in _ACTIVE and str(sub.name or "").strip()
                and sub.type in (MediaType.MOVIE.value, MediaType.TV.value))


def _identity(sub):
    return [str(getattr(sub, k, "") or "") for k in (
        "id", "name", "year", "type", "season", "tmdbid", "doubanid", "media_source",
        "media_id", "keyword", "resolution", "quality", "effect", "include", "exclude",
        "start_episode", "total_episode", "episode_group", "best_version", "best_version_full",
    )]


def _query(sub):
    meta = build_subscribe_meta(sub)
    chain = SubscribeChain()
    media = chain.recognize_media(meta=meta, mtype=meta.type, **_subscribe_recognize_kwargs(sub),
                                  episode_group=sub.episode_group, cache=True)
    if not media:
        raise SearchError("MP 暂时未识别出这部作品，请核对订阅信息")
    satisfied, missing = chain.resolve_subscribe_missing(subscribe=sub, meta=meta, mediainfo=media)
    if satisfied:
        return None
    targets = set()
    if meta.type == MediaType.TV:
        for season_map in (missing or {}).values():
            for season, data in season_map.items():
                if sub.season is None or int(season) == sub.season:
                    targets.update(data.episodes or [])
    return SearchQuery(mediainfo=media, media_type=meta.type, season=sub.season, subscribe=sub,
                       target_episodes=tuple(sorted(targets)), resource_list_mode=True, keyword=sub.keyword)


class CloudSubscribe(_PluginBase):
    """移花宫候选确认模式，保留原始 CloudSubscribe 私有配置。"""

    plugin_name = "网盘订阅助手 · 移花宫"
    plugin_desc = "自动查找订阅缺集，核对后手动提交到 115。"
    plugin_icon = "https://raw.githubusercontent.com/odomu/MoviePilot-Plugins/main/icons/cloud.png"
    plugin_version = "1.7.14.2"
    plugin_author = "odomu / dahaox3"
    author_url = "https://github.com/dahaox3/MoviePilot-CloudSubscribe"
    plugin_config_prefix = "cloudsubscribe_"
    plugin_order = 21
    auth_level = 1

    def init_plugin(self, config: dict = None):
        """独立保存预览状态，不读写旧模式的设置。"""
        self.stop_service()
        self._lock = RLock()
        self._stopped = StopEvent()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yhg")
        self._busy = set()
        self._data = self.get_data(_KEY) or {"auto": True, "results": {}, "orders": {}}
        # 升级后旧候选不可展示或提交，保留开关及全部防重复记录。
        self._data["results"] = {k: r for k, r in self._data["results"].items() if r.get("policy") == _POLICY}
        client = YihuaDefinition.create_client({})
        service = YihuaDefinition.create_service(client, {})
        self._provider = YihuaDefinition.create_provider(service, client, {})

    def stop_service(self):
        """停止接收搜索，等待正在读取的页面退出。"""
        if hasattr(self, "_pool"):
            self._stopped.set()
            self._pool.shutdown(wait=True, cancel_futures=True)

    def get_state(self):
        """手动检查始终可用，自动搜索由界面开关控制。"""
        return True

    @staticmethod
    def get_render_mode():
        """加载本模式的移动端适配界面。"""
        return "vue", "dist/assets"

    def get_form(self):
        """配置和详情界面共用同一搜索页。"""
        return None, {}

    def get_page(self):
        """由 Vue 提供页面内容。"""
        return None

    def get_sidebar_nav(self):
        """在订阅分组中显示独立页面。"""
        return [{"nav_key": "main", "title": "移花宫", "icon": "mdi-flower-outline",
                 "section": "subscribe", "permission": "admin", "order": 30}]

    def get_api(self):
        """所有接口要求 MP 登录和管理员身份。"""
        return [{"path": "/yhg/" + path, "methods": [method], "endpoint": endpoint, "auth": "bear"}
                for path, method, endpoint in (
                    ("board", "GET", self.board), ("search", "POST", self.search),
                    ("options", "POST", self.options), ("submit", "POST", self.submit))]

    def get_service(self):
        """低频复查仍有效的订阅。"""
        return [{"id": "CloudSubscribe_Yihua", "name": "移花宫 · 订阅补搜",
                 "trigger": CronTrigger(hour="0,6,12,18", minute=25, timezone="Asia/Shanghai"),
                 "func": self.refresh, "kwargs": {}}]

    @eventmanager.register([EventType.SubscribeAdded, EventType.SubscribeModified])
    def on_subscribe(self, event: Event):
        """订阅变动只入队，避免阻塞 MP 事件线程。"""
        data = event.event_data or {}
        sid = data.get("subscribe_id") if isinstance(data, dict) else getattr(data, "subscribe_id", None)
        if sid and self._data["auto"]:
            self._enqueue(int(sid), automatic=True)

    def _subs(self):
        return {s.id: s for s in SubscribeOper().list() if _eligible(s)}

    def refresh(self):
        """过滤暂停、已删除和已完成订阅，清理旧候选。"""
        active = self._subs()
        with self._lock:
            current = self._data["results"]
            self._data["results"] = {k: v for k, v in current.items() if int(k) in active}
            if len(self._data["results"]) != len(current):
                self._save()
        if self._data["auto"]:
            for sid in active:
                self._enqueue(sid, automatic=True)

    def _save(self):
        self.save_data(_KEY, self._data)

    def _enqueue(self, sid, automatic=False):
        with self._lock:
            if sid in self._busy or self._stopped.is_set():
                return False
            self._busy.add(sid)
            self._pool.submit(self._worker, sid, automatic)
            return True

    def _worker(self, sid, automatic):
        record = {"policy": _POLICY, "items": [], "filtered": {}, "message": "", "at": int(time.time())}
        try:
            if automatic and (self._stopped.wait(2) or not self._data["auto"]):
                return
            if sid:
                sub = SubscribeOper().get(sid)
                if not _eligible(sub):
                    return
                record["identity"] = _identity(sub)
                query = _query(sub)
            else:
                demo = SimpleNamespace(title="Big Buck Bunny", year="2008")
                query = SearchQuery(mediainfo=demo, media_type=MediaType.MOVIE, resource_list_mode=True)
            if not query:
                record["message"] = "MP 已满足当前订阅，无需补搜"
            else:
                record["missing"] = list(query.target_episodes)
                service = self._provider.require(SearchCapability.RESOURCE_SEARCH)
                items, filtered = service.collect(query)
                message = "" if items else "暂未找到明确标注中文字幕的匹配版本"
                if not sid and not items:
                    message = "搜索连接正常，测试片暂无明确标注中文字幕的匹配版本"
                record.update(items=items, filtered=filtered, message=message)
        except SearchError as exc:
            record.update(message=str(exc), failed=True)
        except Exception as exc:
            logger.warning(f"移花宫检索失败，订阅 {sid}，类型 {type(exc).__name__}")
            record.update(message="媒体信息或搜索服务暂时不可用，请稍后重试", failed=True)
        finally:
            with self._lock:
                self._busy.discard(sid)
                if not self._stopped.is_set() and (not automatic or self._data["auto"]):
                    if sid and "identity" in record:
                        current = SubscribeOper().get(sid)
                        if not _eligible(current) or record["identity"] != _identity(current):
                            if _eligible(current) and self._data["auto"]:
                                self._enqueue(sid, True)
                            return
                    if not sid or "identity" in record or record.get("failed"):
                        self._data["results"][str(sid)] = record
                        self._save()

    def board(self, user=Depends(_admin)):
        """仅显示当前订阅和已核实的候选，隐藏全部凭据。"""
        active = self._subs()
        with self._lock:
            rows = []
            for sid in [*active, 0]:
                sub = active.get(sid)
                record = self._data["results"].get(str(sid), {})
                if sub and record.get("identity") != _identity(sub):
                    record = {}
                public = {k: v for k, v in record.items() if k not in {"identity", "items"}}
                items = [dict(item, order=self._data["orders"].get(item["resource_ref"].lower(), ""))
                         for item in record.get("items", [])]
                rows.append(dict(public, id=sid, name=sub.name if sub else "Big Buck Bunny",
                                 year=sub.year if sub else 2008, season=sub.season if sub else None,
                                 busy=sid in self._busy, items=items))
            return {"success": True, "auto": self._data["auto"], "rows": rows}

    def search(self, payload: SearchRequest, user=Depends(_admin)):
        """手动补搜已有订阅或执行内置样例。"""
        if payload.sid and payload.sid not in self._subs():
            raise HTTPException(409, "订阅已暂停或结束")
        return {"success": True, "queued": self._enqueue(payload.sid)}

    def options(self, payload: Options, user=Depends(_admin)):
        """设置自动搜索，关闭后仍可手动补搜。"""
        with self._lock:
            self._data["auto"] = payload.auto
            self._save()
        return {"success": True}

    def submit(self, payload: Submission, user=Depends(_admin)):
        """仅允许手动确认后的单一候选进入已配置的 115 助手。"""
        sid, key = payload.sid, payload.ref.lower()
        if not sid or not payload.confirmed:
            raise HTTPException(400, "请先确认有效订阅的候选")
        with self._lock:
            row = self._data["results"].get(str(sid), {})
            item = next((i for i in row.get("items", []) if i["resource_ref"].lower() == key), None)
            if not item or time.time() - row["at"] > 86400 or sid in self._busy:
                raise HTTPException(409, "候选已过期或正在更新，请重新搜索")
            if key in self._data["orders"]:
                raise HTTPException(409, "此项已提交或待核对，请在 115 查看")
        sub = SubscribeOper().get(sid)
        if not _eligible(sub) or row["identity"] != _identity(sub):
            raise HTTPException(409, "订阅状态已变，请刷新")
        helper = PluginManager().running_plugins.get("P115StrmHelper")
        if not helper or not helper.get_state():
            raise HTTPException(409, "请先启用 115 网盘 STRM 助手")
        from app.plugins.p115strmhelper.schemas.offline import AddOfflineTaskPayload
        query = _query(sub)
        if not query or not assess(item, query, media_titles(query.mediainfo) +
                                   media_aliases(query.mediainfo) + [sub.name])[0]:
            raise HTTPException(409, "已入库或缺集已变化，请重新搜索")
        try:
            url = self._provider.resolve(resource_id=item["resource_ref"])["url"]
        except SearchError as exc:
            raise HTTPException(409, str(exc)) from exc
        with self._lock:
            current = SubscribeOper().get(sid)
            if (self._stopped.is_set() or not _eligible(current) or _identity(current) != row["identity"]
                    or self._data["results"].get(str(sid)) is not row or key in self._data["orders"]):
                raise HTTPException(409, "订阅或提交状态已更新，请刷新")
            self._data["orders"][key] = "待核对"
            self._save()
        try:
            result = helper.api.add_offline_task_api(AddOfflineTaskPayload(links=[url]))
        except Exception as exc:
            raise HTTPException(502, "未收到明确回执，请在 115 中核对") from exc
        with self._lock:
            if result.code != 0:
                self._data["orders"].pop(key, None)
                self._save()
                raise HTTPException(409, "115 未接受任务，请检查离线目录和网盘状态")
            self._data["orders"][key] = "已提交"
            self._save()
        return {"success": True}
