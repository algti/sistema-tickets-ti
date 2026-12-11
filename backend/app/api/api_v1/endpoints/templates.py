"""
Templates de tickets.

Um template define um formulário (campos) que pré-preenche a abertura de um
ticket. Todos os usuários autenticados leem os templates ativos; somente admin
cria, edita, desativa e exclui.
"""
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import get_current_admin, get_current_user
from app.models.models import Category, TicketTemplate, User

router = APIRouter()

FIELD_TYPES = ("text", "textarea", "select")


class TemplateField(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    type: str = "text"
    required: bool = False
    options: List[str] = []


class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    category_id: Optional[int] = None
    fields: List[TemplateField] = []
    is_active: bool = True


class TemplateUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    category_id: Optional[int] = None
    fields: Optional[List[TemplateField]] = None
    is_active: Optional[bool] = None


def _is_admin(user: User) -> bool:
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    return role.lower() == "admin"


def _check_fields(fields: List[TemplateField]):
    names = set()
    for f in fields:
        if f.type not in FIELD_TYPES:
            raise HTTPException(status_code=400, detail=f"Tipo de campo inválido '{f.type}'. Use: {', '.join(FIELD_TYPES)}")
        if f.type == "select" and not [o for o in f.options if o.strip()]:
            raise HTTPException(status_code=400, detail=f"O campo '{f.name}' do tipo select precisa de opções")
        if f.name.strip().lower() in names:
            raise HTTPException(status_code=400, detail=f"Campo duplicado: '{f.name}'")
        names.add(f.name.strip().lower())


def _check_category(db: Session, category_id: Optional[int]):
    if category_id is not None and not db.query(Category).filter(Category.id == category_id).first():
        raise HTTPException(status_code=400, detail="Categoria não encontrada")


def _dump_fields(fields: List[TemplateField]) -> str:
    return json.dumps(
        [{"name": f.name.strip(), "type": f.type, "required": f.required,
          "options": [o.strip() for o in f.options if o.strip()]} for f in fields],
        ensure_ascii=False,
    )


def _serialize(t: TicketTemplate) -> dict:
    try:
        fields = json.loads(t.fields or "[]")
    except json.JSONDecodeError:
        fields = []
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description,
        "category_id": t.category_id,
        "category": {"id": t.category.id, "name": t.category.name} if t.category else None,
        "fields": fields,
        "is_active": bool(t.is_active),
        "created_by": {"full_name": t.created_by.full_name} if t.created_by else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def _query(db: Session):
    return db.query(TicketTemplate).options(
        joinedload(TicketTemplate.category), joinedload(TicketTemplate.created_by)
    )


@router.get("/")
async def list_templates(
    search: Optional[str] = Query(None),
    category_id: Optional[int] = Query(None),
    is_active: Optional[bool] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = _query(db)
    if not _is_admin(current_user):
        q = q.filter(TicketTemplate.is_active.is_(True))
    elif is_active is not None:
        q = q.filter(TicketTemplate.is_active == is_active)
    if category_id:
        q = q.filter(TicketTemplate.category_id == category_id)
    if search:
        like = f"%{search}%"
        q = q.filter(TicketTemplate.name.ilike(like) | TicketTemplate.description.ilike(like))
    return [_serialize(t) for t in q.order_by(TicketTemplate.name).all()]


@router.get("/{template_id}")
async def get_template(
    template_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    t = _query(db).filter(TicketTemplate.id == template_id).first()
    if not t or (not t.is_active and not _is_admin(current_user)):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    return _serialize(t)


@router.post("/")
async def create_template(
    data: TemplateCreate,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    _check_fields(data.fields)
    _check_category(db, data.category_id)
    t = TicketTemplate(
        name=data.name, description=data.description, category_id=data.category_id,
        fields=_dump_fields(data.fields), is_active=data.is_active, created_by_id=current_user.id,
    )
    db.add(t)
    db.commit()
    return _serialize(_query(db).filter(TicketTemplate.id == t.id).first())


@router.put("/{template_id}")
async def update_template(
    template_id: int,
    data: TemplateUpdate,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    t = _query(db).filter(TicketTemplate.id == template_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Template não encontrado")
    changes = data.dict(exclude_unset=True)
    if "category_id" in changes:
        _check_category(db, changes["category_id"])
    if changes.get("fields") is not None:
        _check_fields(data.fields)
        t.fields = _dump_fields(data.fields)
    for key in ("name", "description", "category_id", "is_active"):
        if key in changes:
            setattr(t, key, changes[key])
    db.commit()
    return _serialize(_query(db).filter(TicketTemplate.id == template_id).first())


@router.delete("/{template_id}")
async def delete_template(
    template_id: int,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    t = db.query(TicketTemplate).filter(TicketTemplate.id == template_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Template não encontrado")
    db.delete(t)
    db.commit()
    return {"message": "Template excluído com sucesso"}
