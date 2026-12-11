"""
Endpoints internos para o serviço MCP (integração OpenBot/WhatsApp).

Estes endpoints NÃO são usados pelo frontend. Eles permitem que o serviço MCP
(processo separado) resolva a identidade do usuário pelo número de WhatsApp e
obtenha um JWT para agir em nome dele na API REST - reutilizando todas as
permissões, filtros por role, auditoria e notificações já implementadas.

Autenticação: header X-API-Key (ou Authorization: Bearer) com settings.BOT_API_KEY.
"""
import re
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.models.models import User as UserModel, LoginAudit
from app.utils.otp import get_client_ip, get_user_agent

router = APIRouter()


def _extract_api_key(request: Request) -> str:
    """Extrai a chave de API do header X-API-Key ou Authorization: Bearer"""
    key = request.headers.get("x-api-key", "")
    if not key:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    return key


async def verify_mcp_api_key(request: Request) -> None:
    """Valida a chave compartilhada entre o backend e o serviço MCP."""
    if not settings.BOT_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Integração MCP desabilitada (BOT_API_KEY não configurada)"
        )
    key = _extract_api_key(request)
    if not key or not secrets.compare_digest(key, settings.BOT_API_KEY):
        raise HTTPException(status_code=401, detail="Chave de API inválida")


async def verify_muse_api_key(request: Request) -> None:
    """Valida a chave exclusiva do serviço Muse (não aceita a BOT_API_KEY)."""
    if not settings.MUSE_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Integração Muse desabilitada (MUSE_API_KEY não configurada)"
        )
    key = _extract_api_key(request)
    if not key or not secrets.compare_digest(key, settings.MUSE_API_KEY):
        raise HTTPException(status_code=401, detail="Chave de API inválida")


def normalize_whatsapp(number: str) -> str:
    """Normaliza um número de WhatsApp para comparação: mantém apenas dígitos."""
    return re.sub(r"\D", "", number or "")


class MCPSessionRequest(BaseModel):
    whatsapp_number: str = Field(..., min_length=8, max_length=20)


class MCPSessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict


def find_user_by_whatsapp(db: Session, whatsapp_number: str):
    """Localiza usuário pelo número de WhatsApp, tolerando formatos diferentes
    (+55, espaços, parênteses, traços). Compara apenas os dígitos."""
    target = normalize_whatsapp(whatsapp_number)
    if not target:
        return None
    candidates = db.query(UserModel).filter(
        UserModel.whatsapp_number.isnot(None)
    ).all()
    for user in candidates:
        if normalize_whatsapp(user.whatsapp_number) == target:
            return user
    return None


@router.post("/session", response_model=MCPSessionResponse)
async def create_mcp_session(
    request: Request,
    session_request: MCPSessionRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_mcp_api_key)
):
    """
    Resolve o número de WhatsApp para um usuário do sistema e devolve um JWT
    de curta duração para que o serviço MCP aja em nome dele na API REST.

    Retorna 404 se o número não estiver vinculado a nenhum usuário, para que o
    agente possa orientar a pessoa a se cadastrar/vincular.
    """
    client_ip = get_client_ip(request)
    user_agent = get_user_agent(request)
    number = session_request.whatsapp_number

    user = find_user_by_whatsapp(db, number)

    if not user:
        db.add(LoginAudit(
            email=f"whatsapp:{normalize_whatsapp(number)}",
            login_method="whatsapp",
            ip_address=client_ip,
            user_agent=user_agent,
            success=False,
            reason="Número de WhatsApp não vinculado a usuário"
        ))
        db.commit()
        raise HTTPException(
            status_code=404,
            detail="Número de WhatsApp não vinculado a nenhum usuário do sistema"
        )

    if not user.is_active:
        db.add(LoginAudit(
            user_id=user.id,
            email=user.email,
            login_method="whatsapp",
            ip_address=client_ip,
            user_agent=user_agent,
            success=False,
            reason="Usuário inativo (WhatsApp)"
        ))
        db.commit()
        raise HTTPException(status_code=403, detail="Usuário inativo")

    role = user.role.value if hasattr(user.role, "value") else str(user.role)

    db.add(LoginAudit(
        user_id=user.id,
        email=user.email,
        login_method="whatsapp",
        ip_address=client_ip,
        user_agent=user_agent,
        success=True,
        reason="Sessão MCP criada"
    ))
    db.commit()

    token = create_access_token(
        subject=user.email,
        expires_delta=timedelta(minutes=30)
    )

    return MCPSessionResponse(
        access_token=token,
        user={
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": role,
            "department": user.department,
            "company_id": user.company_id
        }
    )


@router.post("/muse-session", response_model=MCPSessionResponse)
async def create_muse_session(
    request: Request,
    db: Session = Depends(get_db),
    _: None = Depends(verify_muse_api_key)
):
    """Sessão administrativa para o serviço Muse, sem vínculo com WhatsApp.
    Age como o admin definido em MUSE_ADMIN_EMAIL (ou ADMIN_EMAIL)."""
    email = settings.MUSE_ADMIN_EMAIL or settings.ADMIN_EMAIL
    user = db.query(UserModel).filter(UserModel.email == email).first()
    client_ip = get_client_ip(request)
    user_agent = get_user_agent(request)
    role = (user.role.value if hasattr(user.role, "value") else str(user.role)) if user else None

    if not user or not user.is_active or role != "admin":
        db.add(LoginAudit(
            user_id=user.id if user else None,
            email=email,
            login_method="muse",
            ip_address=client_ip,
            user_agent=user_agent,
            success=False,
            reason="Usuário admin do Muse inexistente, inativo ou sem perfil admin"
        ))
        db.commit()
        raise HTTPException(status_code=403, detail="Usuário admin do Muse inválido")

    db.add(LoginAudit(
        user_id=user.id,
        email=user.email,
        login_method="muse",
        ip_address=client_ip,
        user_agent=user_agent,
        success=True,
        reason="Sessão Muse criada"
    ))
    db.commit()

    token = create_access_token(subject=user.email, expires_delta=timedelta(minutes=30))
    return MCPSessionResponse(
        access_token=token,
        user={
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": role,
            "department": user.department,
            "company_id": user.company_id
        }
    )
