"""
Base de Conhecimento.

Visibilidade dos artigos:
- public: visível para todas as empresas
- restricted: visível somente para as empresas vinculadas ao artigo

Admin e técnicos veem todos os artigos. Clientes (role user) veem os públicos e
os restritos da própria empresa. Somente admin cria/edita/exclui.
A filtragem é feita sempre no backend.
"""
import logging
import os
import urllib.parse
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_admin, get_current_user, get_user_from_token_param
from app.models.models import (
    Category, Company, KnowledgeArticle, KnowledgeAttachment, User, knowledge_article_companies
)

logger = logging.getLogger(__name__)
router = APIRouter()

KB_DIR = "kb_files"  # fora de /uploads (que é servido publicamente)
VISIBILITIES = ("public", "restricted")


class ArticleCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)
    summary: Optional[str] = None
    tags: Optional[str] = None
    is_faq: bool = False
    category_id: Optional[int] = None
    visibility: str = "public"
    company_ids: List[int] = []


class ArticleUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    content: Optional[str] = Field(None, min_length=1)
    summary: Optional[str] = None
    tags: Optional[str] = None
    is_faq: Optional[bool] = None
    category_id: Optional[int] = None
    visibility: Optional[str] = None
    company_ids: Optional[List[int]] = None


def _role(user: User) -> str:
    return (user.role.value if hasattr(user.role, "value") else str(user.role)).lower()


def _is_staff(user: User) -> bool:
    return _role(user) in ("admin", "technician")


def _article_ids_for_company(company_id: int):
    return select(knowledge_article_companies.c.article_id).where(
        knowledge_article_companies.c.company_id == company_id
    )


def _visible_filter(user: User):
    """Condição dos artigos visíveis ao usuário (None = sem filtro)."""
    if _is_staff(user):
        return None
    public = KnowledgeArticle.visibility == "public"
    if user.company_id:
        return or_(
            public,
            (KnowledgeArticle.visibility == "restricted")
            & KnowledgeArticle.id.in_(_article_ids_for_company(user.company_id)),
        )
    return public


def _can_view(article: KnowledgeArticle, user: User) -> bool:
    if _is_staff(user) or article.visibility == "public":
        return True
    return bool(user.company_id) and any(c.id == user.company_id for c in article.companies)


def _serialize(article: KnowledgeArticle, user: User, full: bool = True) -> dict:
    data = {
        "id": article.id,
        "title": article.title,
        "summary": article.summary,
        "tags": article.tags or "",
        "is_faq": bool(article.is_faq),
        "visibility": article.visibility,
        "views_count": article.views_count or 0,
        "category_id": article.category_id,
        "category": {"id": article.category.id, "name": article.category.name} if article.category else None,
        "author_id": article.author_id,
        "author": {"full_name": article.author.full_name} if article.author else None,
        "created_at": article.created_at.isoformat() if article.created_at else None,
        "updated_at": article.updated_at.isoformat() if article.updated_at else None,
        "attachments_count": len(article.attachments),
    }
    if _is_staff(user):
        data["companies"] = [{"id": c.id, "name": c.name} for c in article.companies]
        data["company_ids"] = [c.id for c in article.companies]
    if full:
        data["content"] = article.content
        data["attachments"] = [
            {
                "id": a.id,
                "original_filename": a.original_filename,
                "file_size": a.file_size,
                "content_type": a.content_type,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in article.attachments
        ]
    return data


def _base_query(db: Session):
    return db.query(KnowledgeArticle).options(
        joinedload(KnowledgeArticle.category),
        joinedload(KnowledgeArticle.author),
        joinedload(KnowledgeArticle.companies),
        joinedload(KnowledgeArticle.attachments),
    )


def _validate(db: Session, visibility: Optional[str], category_id: Optional[int],
              final_visibility: str, final_company_ids: List[int]):
    if visibility is not None and visibility not in VISIBILITIES:
        raise HTTPException(status_code=400, detail=f"Visibilidade inválida. Use: {', '.join(VISIBILITIES)}")
    if final_visibility == "restricted":
        if not final_company_ids:
            raise HTTPException(status_code=400, detail="Artigo restrito precisa de ao menos uma empresa")
        found = db.query(Company.id).filter(Company.id.in_(final_company_ids)).count()
        if found != len(set(final_company_ids)):
            raise HTTPException(status_code=400, detail="Uma ou mais empresas não existem")
    if category_id is not None and not db.query(Category).filter(Category.id == category_id).first():
        raise HTTPException(status_code=400, detail="Categoria não encontrada")


def _list(db: Session, user: User, search=None, category_id=None, is_faq=None,
          company_id=None, visibility=None, skip=0, limit=100):
    q = _base_query(db)
    cond = _visible_filter(user)
    if cond is not None:
        q = q.filter(cond)
    if search:
        like = f"%{search}%"
        q = q.filter(or_(
            KnowledgeArticle.title.ilike(like),
            KnowledgeArticle.content.ilike(like),
            KnowledgeArticle.summary.ilike(like),
            KnowledgeArticle.tags.ilike(like),
        ))
    if category_id:
        q = q.filter(KnowledgeArticle.category_id == category_id)
    if is_faq is not None:
        q = q.filter(KnowledgeArticle.is_faq == is_faq)
    if visibility:
        q = q.filter(KnowledgeArticle.visibility == visibility)
    if company_id and _is_staff(user):
        q = q.filter(or_(
            KnowledgeArticle.visibility == "public",
            KnowledgeArticle.id.in_(_article_ids_for_company(company_id)),
        ))
    articles = q.order_by(KnowledgeArticle.created_at.desc()).offset(skip).limit(limit).all()
    return [_serialize(a, user, full=False) for a in articles]


@router.get("/articles")
async def list_articles(
    search: Optional[str] = Query(None),
    category_id: Optional[int] = Query(None),
    is_faq: Optional[bool] = Query(None),
    company_id: Optional[int] = Query(None, description="Equipe: artigos visíveis a esta empresa"),
    visibility: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _list(db, current_user, search, category_id, is_faq, company_id, visibility, skip, limit)


@router.get("/search")
async def search_articles(
    q: str = Query(..., min_length=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _list(db, current_user, search=q, limit=50)


@router.get("/faq")
async def list_faq(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _list(db, current_user, is_faq=True)


@router.get("/articles/{article_id}")
async def get_article(
    article_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    article = _base_query(db).filter(KnowledgeArticle.id == article_id).first()
    # 404 também sem permissão, para não revelar a existência do artigo
    if not article or not _can_view(article, current_user):
        raise HTTPException(status_code=404, detail="Artigo não encontrado")
    article.views_count = (article.views_count or 0) + 1
    db.commit()
    db.refresh(article)
    return _serialize(article, current_user)


@router.post("/articles")
async def create_article(
    data: ArticleCreate,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    company_ids = list(dict.fromkeys(data.company_ids))
    _validate(db, data.visibility, data.category_id, data.visibility, company_ids)
    article = KnowledgeArticle(
        title=data.title, content=data.content, summary=data.summary, tags=data.tags,
        is_faq=data.is_faq, category_id=data.category_id, visibility=data.visibility,
        author_id=current_user.id,
    )
    if data.visibility == "restricted":
        article.companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
    db.add(article)
    db.commit()
    return _serialize(_base_query(db).filter(KnowledgeArticle.id == article.id).first(), current_user)


@router.put("/articles/{article_id}")
async def update_article(
    article_id: int,
    data: ArticleUpdate,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    article = _base_query(db).filter(KnowledgeArticle.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artigo não encontrado")

    fields = data.dict(exclude_unset=True)
    final_visibility = fields.get("visibility") or article.visibility
    if fields.get("company_ids") is not None:
        final_company_ids = list(dict.fromkeys(fields["company_ids"]))
    else:
        final_company_ids = [c.id for c in article.companies]
    _validate(db, fields.get("visibility"), fields.get("category_id"), final_visibility, final_company_ids)

    for key in ("title", "content", "summary", "tags", "is_faq", "category_id"):
        if key in fields:
            setattr(article, key, fields[key])
    article.visibility = final_visibility
    if final_visibility == "public":
        article.companies = []
    else:
        article.companies = db.query(Company).filter(Company.id.in_(final_company_ids)).all()

    db.commit()
    return _serialize(_base_query(db).filter(KnowledgeArticle.id == article_id).first(), current_user)


@router.delete("/articles/{article_id}")
async def delete_article(
    article_id: int,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    article = _base_query(db).filter(KnowledgeArticle.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artigo não encontrado")
    paths = [a.file_path for a in article.attachments]
    article.companies = []
    db.delete(article)
    db.commit()
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            logger.warning("Não foi possível remover o arquivo %s", p)
    return {"message": "Artigo excluído com sucesso"}


@router.post("/articles/{article_id}/attachments")
async def upload_attachment(
    article_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    article = db.query(KnowledgeArticle).filter(KnowledgeArticle.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artigo não encontrado")
    if not file.filename or "." not in file.filename:
        raise HTTPException(status_code=400, detail="Arquivo inválido ou sem extensão")

    ext = file.filename.rsplit(".", 1)[-1].lower()
    allowed = [e.strip() for e in settings.ALLOWED_EXTENSIONS.split(",")]
    if ext not in allowed:
        raise HTTPException(status_code=400, detail=f"Tipo não permitido. Permitidos: {', '.join(allowed)}")

    content = await file.read()
    if len(content) > settings.MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail=f"Arquivo muito grande. Máximo: {settings.MAX_FILE_SIZE} bytes")

    os.makedirs(KB_DIR, exist_ok=True)
    safe_name = os.path.basename(file.filename)
    unique = f"{uuid.uuid4()}_{safe_name}"
    path = os.path.join(KB_DIR, unique)
    with open(path, "wb") as fh:
        fh.write(content)

    att = KnowledgeAttachment(
        filename=unique, original_filename=safe_name, file_path=path,
        file_size=len(content), content_type=file.content_type,
        article_id=article_id, uploaded_by_id=current_user.id,
    )
    db.add(att)
    db.commit()
    db.refresh(att)
    return {"message": "Arquivo enviado", "attachment_id": att.id, "filename": att.original_filename}


@router.get("/articles/{article_id}/attachments/{attachment_id}/download")
async def download_attachment(
    article_id: int,
    attachment_id: int,
    current_user: User = Depends(get_user_from_token_param),
    db: Session = Depends(get_db),
):
    article = _base_query(db).filter(KnowledgeArticle.id == article_id).first()
    if not article or not _can_view(article, current_user):
        raise HTTPException(status_code=404, detail="Artigo não encontrado")
    att = next((a for a in article.attachments if a.id == attachment_id), None)
    if not att or not os.path.exists(att.file_path):
        raise HTTPException(status_code=404, detail="Anexo não encontrado")

    clean = att.original_filename.replace('"', "").replace("\\", "").replace("/", "")
    return FileResponse(
        path=att.file_path,
        filename=clean,
        media_type=att.content_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename=\"{clean}\"; filename*=UTF-8''{urllib.parse.quote(clean)}"},
    )


@router.delete("/articles/{article_id}/attachments/{attachment_id}")
async def delete_attachment(
    article_id: int,
    attachment_id: int,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    att = db.query(KnowledgeAttachment).filter(
        KnowledgeAttachment.id == attachment_id, KnowledgeAttachment.article_id == article_id
    ).first()
    if not att:
        raise HTTPException(status_code=404, detail="Anexo não encontrado")
    path = att.file_path
    db.delete(att)
    db.commit()
    try:
        os.remove(path)
    except OSError:
        logger.warning("Não foi possível remover o arquivo %s", path)
    return {"message": "Anexo removido"}
