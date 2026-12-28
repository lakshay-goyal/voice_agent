"""
Tenant-scoped endpoints for knowledge base articles.

The tenant comes from the API key (require_tenant), never from the body, so a
tenant can only add to and read its own knowledge base.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status

from services.api_service.dependencies import TenantContext, get_database, require_tenant, require_writer
from services.api_service.knowledge import service as knowledge_service
from services.api_service.knowledge.schemas import (
    ArticleCategory,
    KnowledgeArticleCategoryUpdate,
    KnowledgeArticleCreate,
    KnowledgeArticleOut,
    ReindexResult,
)
from services.api_service.knowledge.service import (
    MAX_UPLOAD_BYTES,
    ArticleNotFoundError,
    KnowledgeService,
    KnowledgeUploadError,
)
from shared.database.connection import Database
from shared.embeddings import create_embedding_provider

router = APIRouter(prefix="/api/knowledge-articles", tags=["knowledge"])


def get_knowledge_service(request: Request) -> KnowledgeService:
    settings = request.app.state.settings
    return KnowledgeService(request.app.state.database, settings, create_embedding_provider(settings))


@router.post("", response_model=KnowledgeArticleOut, status_code=201)
async def create_article(
    body: KnowledgeArticleCreate,
    tenant: TenantContext = Depends(require_writer),
    service: KnowledgeService = Depends(get_knowledge_service),
):
    row = await service.create_article(tenant.tenant_id, body.title, body.content, body.category)
    return dict(row)


@router.post("/upload", response_model=KnowledgeArticleOut, status_code=201)
async def upload_article(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    category: ArticleCategory = Form(default="help"),
    tenant: TenantContext = Depends(require_writer),
    service: KnowledgeService = Depends(get_knowledge_service),
):
    # Read one byte more than allowed, so we can tell "too big" without reading everything.
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        row = await service.upload_document(
            tenant.tenant_id, file.filename or "document.txt", file.content_type, data, title, category
        )
    except KnowledgeUploadError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error))
    return dict(row)


@router.post("/reindex", response_model=ReindexResult)
async def reindex_articles(
    tenant: TenantContext = Depends(require_writer),
    service: KnowledgeService = Depends(get_knowledge_service),
):
    """Embed articles that have no chunks yet, or chunks made by another embedding model."""
    indexed = await service.reindex_articles_needing_embeddings(tenant.tenant_id)
    return {"indexed_articles": indexed}


@router.patch("/{article_id}", response_model=KnowledgeArticleOut)
async def change_article_category(
    article_id: UUID,
    body: KnowledgeArticleCategoryUpdate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    """Turn a help article into a policy, or back (articles saved before categories existed are 'help')."""
    try:
        return await knowledge_service.change_category(database, tenant.tenant_id, article_id, body.category)
    except ArticleNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


@router.get("", response_model=list[KnowledgeArticleOut])
async def list_articles(
    limit: int = Query(default=100, ge=1, le=500),
    category: ArticleCategory | None = Query(default=None),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await knowledge_service.list_articles(database, tenant.tenant_id, limit, category)
