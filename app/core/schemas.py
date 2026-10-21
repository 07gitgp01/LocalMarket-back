"""Briques Pydantic partagées : modèle camelCase et pagination."""

import math
from typing import Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

T = TypeVar("T")


class CamelModel(BaseModel):
    """Le front parle camelCase ; Python reste en snake_case."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class PageParams:
    """Paramètres de pagination communs (?page=1&size=20)."""

    def __init__(
        self,
        page: int = Query(1, ge=1, description="Numéro de page (1-indexé)"),
        size: int = Query(20, ge=1, le=100, description="Taille de page (max 100)"),
    ) -> None:
        self.page = page
        self.size = size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size


class Page(CamelModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    size: int
    pages: int

    @classmethod
    def build(cls, items: list, total: int, params: PageParams) -> "Page[T]":
        return cls(
            items=items,
            total=total,
            page=params.page,
            size=params.size,
            pages=math.ceil(total / params.size) if total else 0,
        )


class Message(CamelModel):
    message: str
