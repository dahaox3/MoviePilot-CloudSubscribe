"""CloudSubscribe 搜索源声明。"""

from ...core.definitions import FieldSpec, GroupSpec, SearchSourceDefinition
from ...core.search import SearchCapability, SearchProvider
from .client import YihuaClient
from .service import YihuaService


class YihuaDefinition(SearchSourceDefinition):
    """通过渠道注册表提供移花宫搜索及详情核验。"""

    id = "yihuagong"
    name = "移花宫"
    icon = "mdi-flower-outline"
    color = "teal"
    order = 85

    @classmethod
    def create_client(cls, config, context=None):
        """创建只访问固定站点的客户端。"""
        return YihuaClient()

    @classmethod
    def create_service(cls, client, config, context=None):
        """实例化检索与匹配服务。"""
        return YihuaService(client)

    @classmethod
    def create_provider(cls, service, client, config, context=None):
        """声明两个能力，搜索结果仍需手动确认。"""
        return SearchProvider(
            key=cls.id, name=cls.name, resource_types=frozenset({"magnet"}),
            services={SearchCapability.RESOURCE_SEARCH: service, SearchCapability.RESOURCE_RESOLVE: service},
        )

    @classmethod
    def get_config_groups(cls, context=None):
        """完整模式的渠道测试入口。"""
        return [GroupSpec(tab=cls.id, title=cls.name, icon=cls.icon, fields=[
            FieldSpec(key="test_yihuagong", label="测试搜索", type="test-source", source=cls.id, cols=12)
        ])]
