"""Request / response shapes for knowledge base articles."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class KnowledgeArticleCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=200_000)


class KnowledgeArticleOut(BaseModel):
    id: UUID
    title: str
    content: str
    storage_key: str | None = None   # set when the article came from an uploaded file
    created_at: datetime


class ReindexResult(BaseModel):
    indexed_articles: int
