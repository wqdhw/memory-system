"""basic-memory 进程内 API 封装。

装配配方照抄 bm313-venv/.../basic_memory/cli/commands/db.py 的 _reindex。
注意：与 MCP 常驻进程共享同一 WAL SQLite，所有写操作依赖 busy_timeout(10s)，
本模块的调用方应为低频后台脚本，不要高频轮询。

统一入口（同步包装）：
    memapi.reindex(project="zcode-memory", sync_files=True, embeddings=True)
    memapi.embed_texts(["...","..."]) -> list[list[float]]
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _default_project() -> str:
    from lib import config as cfg_mod
    return cfg_mod.load().get("basic_memory_project", "zcode-memory")


async def _reindex_impl(project_name: str, sync_files: bool, embeddings: bool):
    from basic_memory import db
    from basic_memory.config import ConfigManager
    from basic_memory.repository import EntityRepository, ProjectRepository
    from basic_memory.repository.search_repository import create_search_repository
    from basic_memory.services.file_service import FileService
    from basic_memory.services.initialization import reconcile_projects_with_config
    from basic_memory.services.search_service import SearchService
    from basic_memory.markdown.markdown_processor import MarkdownProcessor
    from basic_memory.markdown.entity_parser import EntityParser

    app_config = ConfigManager().config
    await reconcile_projects_with_config(app_config)
    try:
        _, session_maker = await db.get_or_create_db(
            db_path=app_config.database_path,
            db_type=db.DatabaseType.FILESYSTEM,
        )
        project_repository = ProjectRepository(session_maker)
        projects = await project_repository.get_active_projects()
        projects = [p for p in projects if p.name == project_name]
        if not projects:
            raise RuntimeError(f"basic-memory 项目不存在: {project_name}")
        proj = projects[0]

        if sync_files:
            # 让 DB 吸收磁盘上的新增/修改文件（含删库行清理）
            from basic_memory.sync.sync_service import get_sync_service
            sync_service = await get_sync_service(proj)
            sync_service.app_config = sync_service.app_config.model_copy(update={
                "ensure_frontmatter_on_sync": False, "disable_permalinks": True})
            await sync_service.sync(Path(proj.path), project_name=proj.name)

        if embeddings:
            entity_repository = EntityRepository(session_maker, project_id=proj.id)
            search_repository = create_search_repository(
                session_maker, project_id=proj.id, app_config=app_config
            )
            project_path = Path(proj.path)
            entity_parser = EntityParser(project_path)
            markdown_processor = MarkdownProcessor(entity_parser, app_config=app_config)
            file_service = FileService(project_path, markdown_processor, app_config=app_config)
            search_service = SearchService(search_repository, entity_repository, file_service)
            stats = await search_service.reindex_vectors()
            return {"embedded": stats.get("embedded"), "errors": stats.get("errors")}
        return None
    finally:
        await db.shutdown_db()


def reindex(project: str | None = None, sync_files: bool = True,
            embeddings: bool = True) -> dict | None:
    """同步写文件到索引库并重建向量。夜间低频调用，别放进循环里。"""
    if sys.version_info < (3, 14):
        # 0.20.x 的数据库迁移会在同一线程内重入事件循环。
        import nest_asyncio
        nest_asyncio.apply()
    return asyncio.run(_reindex_impl(project or _default_project(), sync_files, embeddings))


async def _embed_impl(texts: list[str]) -> list[list[float]]:
    from basic_memory.config import ConfigManager
    from basic_memory.repository.embedding_provider_factory import create_embedding_provider

    app_config = ConfigManager().config
    provider = create_embedding_provider(app_config)
    return await provider.embed_documents(texts)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """本地 fastembed 向量（无网络）。"""
    return asyncio.run(_embed_impl(texts))


def project_path(project: str | None = None) -> Path:
    """项目对应的磁盘目录。"""
    from basic_memory.config import ConfigManager
    return Path(ConfigManager().config.get_project_path(project or _default_project()))
