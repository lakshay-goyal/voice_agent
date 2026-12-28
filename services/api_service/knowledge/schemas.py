"""Request / response shapes for knowledge base articles."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


# 'policy' = an official company rule (searched by search_policies and written into the
# assistant's prompt); 'help' = everything else.
ArticleCategory = Literal["help", "policy"]


class KnowledgeArticleCreate(BaseModel):
    """Validate the title, content and category submitted for a new article."""

    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=200_000)
    category: ArticleCategory = "help"


class KnowledgeArticleCategoryUpdate(BaseModel):
    """Mark an existing article as a policy or as normal help text."""

    category: ArticleCategory


class KnowledgeArticleOut(BaseModel):
    """Return a saved article and any link to its uploaded source file."""

    id: UUID
    title: str
    content: str
    category: ArticleCategory
    storage_key: str | None = None  # set when the article came from an uploaded file
    created_at: datetime


class ReindexResult(BaseModel):
    """Report how many help articles were processed by a reindex request."""

    indexed_articles: int
