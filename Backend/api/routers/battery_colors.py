"""«Батареї → Кольори»: the battery colour groups and a card's colour («Ж-8»).

Under the director's namespace and behind the constructor's own rights, word
for word: reading is VIEW_ALL_LOGS, as reading the catalogue is
(`director.list_batteries`), and every write is MANAGE_SYSTEM, as editing a
card is. A colour is part of the card, so whoever may edit the card may colour
it and nobody else may.

No `response_model` anywhere: nothing here is a Decimal, but the catalogue's
routes declare none either and the panel validates with zod on its side.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from core.battery_colors import HEX
from core.security import Permission, RequirePermission
from database.config import get_db
from database.models import Worker
from services import battery_color_service

router = APIRouter(prefix="/api/v1/director/battery-colors", tags=["director"])

BAD_GROUP_COLOR = "Колір групи задається як #rrggbb"
BAD_OWN_COLOR = "Свій колір картки задається як #rrggbb"
BLANK_NAME = "Назва колірної групи не може бути порожньою"
LONG_NAME = "Назва колірної групи — до 40 символів"
NOTHING_TO_CHANGE = "Вкажіть нову назву або новий колір групи"


def _hex(value: str, refusal: str) -> str:
    cleaned = value.strip().lower()
    if not HEX.fullmatch(cleaned):
        raise ValueError(refusal)
    return cleaned


def _name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(BLANK_NAME)
    if len(cleaned) > 40:
        raise ValueError(LONG_NAME)
    return cleaned


class ColorGroupCreate(BaseModel):
    name: str = Field(max_length=120)
    color: str = Field(max_length=16)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        return _name(value)

    @field_validator("color")
    @classmethod
    def _clean_color(cls, value: str) -> str:
        return _hex(value, BAD_GROUP_COLOR)


class ColorGroupUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, max_length=16)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        return None if value is None else _name(value)

    @field_validator("color")
    @classmethod
    def _clean_color(cls, value: str | None) -> str | None:
        return None if value is None else _hex(value, BAD_GROUP_COLOR)

    @model_validator(mode="after")
    def _something(self) -> ColorGroupUpdate:
        if self.name is None and self.color is None:
            raise ValueError(NOTHING_TO_CHANGE)
        return self


class CardColorUpdate(BaseModel):
    """The card's whole colour, both halves every time: null is «none»."""

    color_group_id: int | None = None
    color_override: str | None = Field(default=None, max_length=16)

    @field_validator("color_override")
    @classmethod
    def _clean_override(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return _hex(value, BAD_OWN_COLOR)


@router.get("")
async def list_color_groups(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_ALL_LOGS)),
) -> dict[str, Any]:
    data = await battery_color_service.list_groups(db)
    return {"status": "success", "data": data}


@router.post("")
async def create_color_group(
    payload: ColorGroupCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    data = await battery_color_service.create_group(db, payload.name, payload.color, current_user)
    return {"status": "success", "data": data}


@router.patch("/{group_id}")
async def update_color_group(
    group_id: int,
    payload: ColorGroupUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    data = await battery_color_service.update_group(
        db, group_id, payload.name, payload.color, current_user
    )
    return {"status": "success", "data": data}


@router.delete("/{group_id}")
async def delete_color_group(
    group_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    data = await battery_color_service.delete_group(db, group_id, current_user)
    return {"status": "success", "data": data}


@router.patch("/cards/{battery_id}")
async def set_card_color(
    battery_id: int,
    payload: CardColorUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM)),
) -> dict[str, Any]:
    data = await battery_color_service.set_card_color(
        db, battery_id, payload.color_group_id, payload.color_override, current_user
    )
    return {"status": "success", "data": data}
