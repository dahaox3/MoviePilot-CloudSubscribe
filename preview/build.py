"""在全新的目录组装候选模式，保留完整模式入口与已有前端。"""

import argparse
from pathlib import Path
import shutil

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "plugins.v2/cloudsubscribe"


def build(dest: Path, *, backend_only=False):
    """白名单打包，只复制源码和静态资源。"""
    dest.mkdir(parents=True, exist_ok=False)
    for package in ("core", "search"):
        (dest / package).mkdir()
        (dest / package / "__init__.py").touch()
    for rel in ("core/search.py", "core/definitions.py", "core/delegation.py",
                "search/magnet.py", "search/matching.py"):
        shutil.copyfile(SOURCE / rel, dest / rel)
    folder = dest / "search/yihuagong"
    folder.mkdir()
    for src in (SOURCE / "search/yihuagong").glob("*.py"):
        shutil.copyfile(src, folder / src.name)
    shutil.copyfile(PROJECT / "preview/entry.py", dest / "__init__.py")
    shutil.copyfile(PROJECT / "LICENSE", dest / "LICENSE")
    if not backend_only:
        assets = PROJECT / "frontend/cloudsubscribe/dist/assets"
        if not (assets / "remoteEntry.js").is_file():
            raise RuntimeError("请先构建候选模式前端")
        if "__federation_expose_./" in (assets / "remoteEntry.js").read_text(encoding="utf8"):
            raise RuntimeError("页面模块未打包完整")
        shutil.copytree(assets, dest / "dist/assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dest", type=Path)
    build(parser.parse_args().dest)
