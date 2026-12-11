"""
Servidor MCP (Model Context Protocol) para o Sistema de Tickets ALG TI.

Expõe ferramentas que o OpenBot (agente no WhatsApp) usa para operar o sistema:
abrir/listar/detalhar tickets, comentar, mudar status, atribuir e gerar relatórios.

Arquitetura:
    OpenBot --(MCP Streamable HTTP + X-API-Key)--> este serviço :8001
        --(REST + JWT)--> backend FastAPI :8000

Identidade: cada ferramenta recebe o `whatsapp_number` do remetente. O serviço
resolve o número via POST /api/v1/internal/mcp/session no backend (autenticado
pela mesma BOT_API_KEY), que devolve um JWT do usuário vinculado. As chamadas à
API REST usam esse JWT, então permissões por role e auditoria valem normalmente:
usuários comuns só veem os próprios tickets; técnicos/admins têm as ferramentas
de gestão.

Variáveis de ambiente (ver .env):
    TICKETS_API_URL  URL base do backend (padrão http://127.0.0.1:8000)
    BOT_API_KEY      Mesma chave configurada no backend/.env
    MCP_HOST         Interface de escuta (padrão 127.0.0.1; use 0.0.0.0 atrás do nginx)
    MCP_PORT         Porta (padrão 8001)

Execução:
    cd mcp-server
    venv/Scripts/python server.py        (Windows)
    venv/bin/python server.py            (Linux)
"""
import base64
import os
import re
import secrets
import time

import httpx
import uvicorn
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers

load_dotenv()

TICKETS_API_URL = os.getenv("TICKETS_API_URL", "http://127.0.0.1:8000").rstrip("/")
BOT_API_KEY = os.getenv("BOT_API_KEY", "")
MUSE_API_KEY = os.getenv("MUSE_API_KEY", "")
MCP_HOST = os.getenv("MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.getenv("MCP_PORT", "8001"))

SESSION_TTL_SECONDS = 25 * 60  # JWT interno dura 30 min; renova antes de expirar

mcp = FastMCP("Sistema de Tickets ALG TI")

# Cache de sessões: número normalizado -> {token, user, expires_at}
_sessions: dict = {}

STAFF_ROLES = ("admin", "technician")
TICKET_STATUSES = ("open", "in_progress", "waiting_user", "resolved", "closed", "reopened")
TICKET_PRIORITIES = ("low", "medium", "high", "urgent")


def _normalize_number(number: str) -> str:
    return re.sub(r"\D", "", number or "")


def _is_muse_request() -> bool:
    """True se a chamada MCP atual foi autenticada com a MUSE_API_KEY."""
    if not MUSE_API_KEY:
        return False
    headers = get_http_headers(include_all=True)
    key = headers.get("x-api-key", "")
    if not key:
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    return bool(key) and secrets.compare_digest(key, MUSE_API_KEY)


async def _get_muse_session() -> dict:
    """Sessão administrativa do Muse (sem WhatsApp), via endpoint interno."""
    sess = _sessions.get("__muse__")
    if sess and sess["expires_at"] > time.time() + 30:
        return sess
    async with httpx.AsyncClient(base_url=TICKETS_API_URL, timeout=30) as client:
        resp = await client.post(
            "/api/v1/internal/mcp/muse-session",
            headers={"X-API-Key": MUSE_API_KEY},
        )
    if resp.status_code != 200:
        raise ToolError(f"Falha ao autenticar sessão Muse (HTTP {resp.status_code}).")
    data = resp.json()
    sess = {
        "token": data["access_token"],
        "user": data["user"],
        "expires_at": time.time() + SESSION_TTL_SECONDS,
    }
    _sessions["__muse__"] = sess
    return sess


async def _get_session(whatsapp_number: str = "") -> dict:
    """Resolve o número de WhatsApp para uma sessão autenticada (JWT + dados do
    usuário), usando o endpoint interno do backend. Faz cache por número."""
    if _is_muse_request():
        return await _get_muse_session()

    normalized = _normalize_number(whatsapp_number)
    if not normalized:
        raise ToolError("Número de WhatsApp inválido ou não informado.")

    sess = _sessions.get(normalized)
    if sess and sess["expires_at"] > time.time() + 30:
        return sess

    if not BOT_API_KEY:
        raise ToolError("Serviço MCP sem BOT_API_KEY configurada.")

    async with httpx.AsyncClient(base_url=TICKETS_API_URL, timeout=30) as client:
        resp = await client.post(
            "/api/v1/internal/mcp/session",
            json={"whatsapp_number": whatsapp_number},
            headers={"X-API-Key": BOT_API_KEY},
        )

    if resp.status_code == 404:
        raise ToolError(
            "Este número de WhatsApp não está vinculado a nenhum usuário do "
            "sistema. Peça para o responsável cadastrar o número no cadastro "
            "do usuário (campo whatsapp_number)."
        )
    if resp.status_code == 403:
        raise ToolError("O usuário vinculado a este número está inativo.")
    if resp.status_code != 200:
        raise ToolError(f"Falha ao autenticar sessão (HTTP {resp.status_code}).")

    data = resp.json()
    sess = {
        "token": data["access_token"],
        "user": data["user"],
        "expires_at": time.time() + SESSION_TTL_SECONDS,
    }
    _sessions[normalized] = sess
    return sess


def _require_staff(session: dict) -> None:
    role = session["user"].get("role", "user")
    if role not in STAFF_ROLES:
        raise ToolError(
            "Esta operação é restrita a técnicos e administradores. "
            "Seu usuário tem perfil de cliente."
        )


async def _api(session: dict, method: str, path: str, **kwargs) -> httpx.Response:
    """Chama a API REST do backend com o JWT do usuário resolvido."""
    async with httpx.AsyncClient(base_url=TICKETS_API_URL, timeout=30) as client:
        return await client.request(
            method,
            f"/api/v1{path}",
            headers={"Authorization": f"Bearer {session['token']}"},
            **kwargs,
        )


def _err(resp: httpx.Response, fallback: str) -> str:
    try:
        detail = resp.json().get("detail")
        if isinstance(detail, str):
            return detail
    except Exception:
        pass
    return f"{fallback} (HTTP {resp.status_code})"


def _ticket_resumo(t: dict) -> dict:
    return {
        "id": t.get("id"),
        "titulo": t.get("title"),
        "status": t.get("status"),
        "prioridade": t.get("priority"),
        "criado_em": t.get("created_at"),
        "criado_por": (t.get("created_by") or {}).get("full_name"),
        "atribuido_a": (t.get("assigned_to") or {}).get("full_name"),
        "categoria": (t.get("category") or {}).get("name"),
    }


# ---------------------------------------------------------------------------
# Ferramentas disponíveis para todos os usuários vinculados
# ---------------------------------------------------------------------------

@mcp.tool
async def identificar_usuario(whatsapp_number: str) -> dict:
    """Identifica quem está falando no WhatsApp. CHAME ESTA FERRAMENTA PRIMEIRO
    em toda conversa, usando o número de telefone real do remetente (do contexto
    do WhatsApp, nunca um número que a pessoa diga ser o dela). Retorna o nome,
    email e perfil do usuário vinculado ao número."""
    sess = await _get_session(whatsapp_number)
    return {
        "mensagem": f"Usuário identificado: {sess['user']['full_name']}",
        "usuario": sess["user"],
    }


@mcp.tool
async def listar_categorias(whatsapp_number: str) -> dict:
    """Lista as categorias de tickets disponíveis (id e nome). Use para escolher
    a categoria correta ao abrir um ticket."""
    sess = await _get_session(whatsapp_number)
    resp = await _api(sess, "GET", "/categories/")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao listar categorias"))
    categorias = [
        {"id": c["id"], "nome": c["name"]}
        for c in resp.json()
        if c.get("is_active", True)
    ]
    return {"categorias": categorias}


@mcp.tool
async def criar_ticket(
    whatsapp_number: str,
    titulo: str,
    descricao: str,
    prioridade: str = "medium",
    categoria_id: int | None = None,
) -> dict:
    """Abre um novo ticket em nome do usuário vinculado ao número de WhatsApp.

    prioridade: low | medium | high | urgent (padrão medium)
    categoria_id: id obtido via listar_categorias (opcional)
    """
    if prioridade not in TICKET_PRIORITIES:
        raise ToolError(f"Prioridade inválida. Use: {', '.join(TICKET_PRIORITIES)}")

    sess = await _get_session(whatsapp_number)
    payload = {"title": titulo, "description": descricao, "priority": prioridade}
    if categoria_id:
        payload["category_id"] = categoria_id

    resp = await _api(sess, "POST", "/tickets/", json=payload)
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao criar ticket"))

    t = resp.json()
    return {
        "mensagem": f"Ticket #{t.get('id')} criado com sucesso.",
        "ticket": _ticket_resumo(t),
    }


@mcp.tool
async def listar_meus_tickets(
    whatsapp_number: str,
    status: str | None = None,
    limite: int = 10,
) -> dict:
    """Lista os tickets visíveis ao usuário. Clientes veem apenas os próprios
    tickets; técnicos veem os atribuídos a eles; admins veem todos.

    status: filtro opcional (open, in_progress, waiting_user, resolved, closed, reopened)
    limite: quantidade máxima (padrão 10, máx 50)
    """
    sess = await _get_session(whatsapp_number)
    params = {"limit": min(limite, 50)}
    if status:
        params["status"] = status

    resp = await _api(sess, "GET", "/tickets/", params=params)
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao listar tickets"))

    tickets = [_ticket_resumo(t) for t in resp.json()]
    return {"total": len(tickets), "tickets": tickets}


@mcp.tool
async def detalhar_ticket(whatsapp_number: str, ticket_id: int) -> dict:
    """Retorna todos os detalhes de um ticket pelo número (id): título,
    descrição, status, prioridade, solução, datas e responsáveis."""
    sess = await _get_session(whatsapp_number)
    resp = await _api(sess, "GET", f"/tickets/{ticket_id}")
    if resp.status_code == 404:
        raise ToolError(f"Ticket #{ticket_id} não encontrado.")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao consultar ticket"))
    return {"ticket": resp.json()}


@mcp.tool
async def adicionar_comentario(
    whatsapp_number: str,
    ticket_id: int,
    texto: str,
    interno: bool = False,
) -> dict:
    """Adiciona um comentário a um ticket. 'interno=true' cria nota interna
    (visível só para a equipe; ignorado para clientes)."""
    sess = await _get_session(whatsapp_number)
    resp = await _api(
        sess, "POST", f"/tickets/{ticket_id}/comments",
        json={"content": texto, "is_internal": interno},
    )
    if resp.status_code == 404:
        raise ToolError(f"Ticket #{ticket_id} não encontrado.")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao comentar no ticket"))
    return {"mensagem": f"Comentário adicionado ao ticket #{ticket_id}."}


# ---------------------------------------------------------------------------
# Ferramentas restritas a técnicos e administradores
# ---------------------------------------------------------------------------

@mcp.tool
async def buscar_tickets(
    whatsapp_number: str,
    busca: str | None = None,
    status: str | None = None,
    prioridade: str | None = None,
    limite: int = 15,
) -> dict:
    """Busca tickets por texto (título/descrição/solução) e filtros. Use para
    localizar o ticket que o usuário mencionou antes de agir sobre ele.
    APENAS técnicos/admins."""
    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    params = {"limit": min(limite, 50)}
    if busca:
        params["search"] = busca
    if status:
        params["status"] = status
    if prioridade:
        params["priority"] = prioridade

    resp = await _api(sess, "GET", "/tickets/", params=params)
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao buscar tickets"))

    tickets = [_ticket_resumo(t) for t in resp.json()]
    return {"total": len(tickets), "tickets": tickets}


@mcp.tool
async def mudar_status_ticket(
    whatsapp_number: str,
    ticket_id: int,
    novo_status: str,
    solucao: str | None = None,
) -> dict:
    """Altera o status de um ticket. Para FECHAR use novo_status='closed' e
    informe a 'solucao'. Para reabrir use 'reopened'.
    Status válidos: open, in_progress, waiting_user, resolved, closed, reopened.
    APENAS técnicos/admins."""
    if novo_status not in TICKET_STATUSES:
        raise ToolError(f"Status inválido. Use: {', '.join(TICKET_STATUSES)}")

    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    payload = {"status": novo_status}
    if solucao:
        payload["solution"] = solucao

    resp = await _api(sess, "PUT", f"/tickets/{ticket_id}", json=payload)
    if resp.status_code == 404:
        raise ToolError(f"Ticket #{ticket_id} não encontrado.")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao alterar status"))

    return {
        "mensagem": f"Ticket #{ticket_id} agora está com status '{novo_status}'.",
        "ticket": _ticket_resumo(resp.json()),
    }


@mcp.tool
async def atribuir_ticket(
    whatsapp_number: str,
    ticket_id: int,
    tecnico_id: int,
) -> dict:
    """Atribui um ticket a um técnico. Obtenha o tecnico_id via listar_tecnicos.
    APENAS técnicos/admins."""
    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    resp = await _api(
        sess, "PUT", f"/tickets/{ticket_id}",
        json={"assigned_to_id": tecnico_id},
    )
    if resp.status_code == 404:
        raise ToolError(f"Ticket #{ticket_id} não encontrado.")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao atribuir ticket"))

    t = resp.json()
    return {
        "mensagem": f"Ticket #{ticket_id} atribuído com sucesso.",
        "atribuido_a": (t.get("assigned_to") or {}).get("full_name"),
    }


@mcp.tool
async def listar_tecnicos(whatsapp_number: str) -> dict:
    """Lista os técnicos e administradores disponíveis para atribuição de
    tickets (id e nome). APENAS técnicos/admins."""
    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    resp = await _api(sess, "GET", "/users/technicians")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao listar técnicos"))

    tecnicos = [
        {"id": u["id"], "nome": u["full_name"], "email": u["email"], "role": u.get("role")}
        for u in resp.json()
    ]
    return {"tecnicos": tecnicos}


@mcp.tool
async def relatorio_atendimentos(whatsapp_number: str) -> dict:
    """Resumo geral de atendimentos: totais por status, tempo médio de
    resolução, tickets fechados no mês e distribuição por prioridade/categoria.
    APENAS técnicos/admins."""
    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    resp = await _api(sess, "GET", "/dashboard/stats")
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao gerar relatório"))

    s = resp.json()
    return {
        "total_tickets": s.get("total_tickets"),
        "abertos": s.get("open_tickets"),
        "em_andamento": s.get("in_progress_tickets"),
        "resolvidos": s.get("resolved_tickets"),
        "fechados": s.get("closed_tickets"),
        "fechados_este_mes": s.get("closed_this_month"),
        "tempo_medio_resolucao_horas": s.get("avg_resolution_time"),
        "tempo_medio_aberto_horas": s.get("avg_time_open"),
        "por_prioridade": s.get("tickets_by_priority"),
        "por_categoria": s.get("tickets_by_category"),
    }


@mcp.tool
async def relatorio_tecnicos(whatsapp_number: str, dias: int = 30) -> dict:
    """Desempenho por técnico: tickets atendidos, taxa de resolução, tempo
    médio e avaliação média. 'dias' define o período (padrão 30).
    APENAS técnicos/admins."""
    sess = await _get_session(whatsapp_number)
    _require_staff(sess)

    resp = await _api(
        sess, "GET", "/reports/performance/technicians",
        params={"days": dias},
    )
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao gerar relatório de técnicos"))

    return {"periodo_dias": dias, "tecnicos": resp.json().get("technicians", [])}


# ---------------------------------------------------------------------------
# Gerenciamento completo (usuários, empresas, categorias, ativos, avaliações,
# relatórios, configurações). Permissões aplicadas pelo backend conforme o
# usuário da sessão (para o Muse, o admin configurado).
# Ações destrutivas/sensíveis exigem confirmar=True.
# ---------------------------------------------------------------------------

def _confirmar(confirmar: bool, acao: str) -> None:
    if confirmar is not True:
        raise ToolError(
            f"Ação destrutiva/sensível ({acao}) não executada. Descreva a ação ao "
            "solicitante e, só após confirmação explícita, chame novamente com confirmar=True."
        )


async def _call(sess: dict, method: str, path: str, erro: str, **kwargs):
    resp = await _api(sess, method, path, **kwargs)
    if resp.status_code == 404:
        raise ToolError(f"{erro}: registro não encontrado.")
    if resp.status_code not in (200, 201):
        raise ToolError(_err(resp, erro))
    try:
        return resp.json()
    except Exception:
        return {"mensagem": "OK"}


def _params(**kw) -> dict:
    return {k: v for k, v in kw.items() if v is not None}


# --- Usuários ---------------------------------------------------------------

@mcp.tool
async def listar_usuarios(
    whatsapp_number: str,
    busca: str | None = None,
    role: str | None = None,
    ativo: bool | None = None,
    empresa_id: int | None = None,
    limite: int = 50,
    pular: int = 0,
) -> dict:
    """Lista usuários do sistema. role: user | technician | admin."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, role=role, company_id=empresa_id,
                     is_active=None if ativo is None else str(ativo).lower(),
                     limit=min(limite, 100), skip=pular)
    data = await _call(sess, "GET", "/users/", "Falha ao listar usuários", params=params)
    return {"total": len(data), "usuarios": data}


@mcp.tool
async def detalhar_usuario(whatsapp_number: str, usuario_id: int) -> dict:
    """Retorna os dados completos de um usuário."""
    sess = await _get_session(whatsapp_number)
    return {"usuario": await _call(sess, "GET", f"/users/{usuario_id}", "Falha ao consultar usuário")}


@mcp.tool
async def criar_usuario(whatsapp_number: str, dados: dict) -> dict:
    """Cria um usuário. 'dados': email, full_name (obrigatórios), password,
    role (user|technician|admin), department, phone, whatsapp_number, company_id."""
    sess = await _get_session(whatsapp_number)
    return {"usuario": await _call(sess, "POST", "/users/", "Falha ao criar usuário", json=dados)}


@mcp.tool
async def editar_usuario(whatsapp_number: str, usuario_id: int, dados: dict) -> dict:
    """Edita um usuário. 'dados' aceita: email, full_name, department, phone,
    whatsapp_number, role, password, is_active, company_id (só o que mudar)."""
    sess = await _get_session(whatsapp_number)
    return {"usuario": await _call(sess, "PUT", f"/users/{usuario_id}", "Falha ao editar usuário", json=dados)}


@mcp.tool
async def alterar_status_usuario(whatsapp_number: str, usuario_id: int, ativo: bool, confirmar: bool = False) -> dict:
    """Ativa (ativo=true) ou desativa (ativo=false) um usuário.
    Desativar exige confirmar=True."""
    if not ativo:
        _confirmar(confirmar, f"desativar usuário #{usuario_id}")
    sess = await _get_session(whatsapp_number)
    if ativo:
        return await _call(sess, "PUT", f"/users/{usuario_id}/activate", "Falha ao ativar usuário")
    return await _call(sess, "DELETE", f"/users/{usuario_id}", "Falha ao desativar usuário")


@mcp.tool
async def excluir_usuario(whatsapp_number: str, usuario_id: int, confirmar: bool = False) -> dict:
    """EXCLUI DEFINITIVAMENTE um usuário (irreversível). Exige confirmar=True.
    Prefira alterar_status_usuario para apenas desativar."""
    _confirmar(confirmar, f"excluir definitivamente o usuário #{usuario_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/users/{usuario_id}/delete", "Falha ao excluir usuário")


# --- Empresas ---------------------------------------------------------------

@mcp.tool
async def listar_empresas(
    whatsapp_number: str,
    busca: str | None = None,
    ativa: bool | None = None,
    com_contrato: bool | None = None,
    limite: int = 50,
    pular: int = 0,
) -> dict:
    """Lista empresas clientes."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, is_active=ativa, has_contract=com_contrato,
                     limit=min(limite, 100), skip=pular)
    data = await _call(sess, "GET", "/companies/", "Falha ao listar empresas", params=params)
    return {"total": len(data), "empresas": data}


@mcp.tool
async def detalhar_empresa(whatsapp_number: str, empresa_id: int) -> dict:
    """Retorna os dados completos de uma empresa."""
    sess = await _get_session(whatsapp_number)
    return {"empresa": await _call(sess, "GET", f"/companies/{empresa_id}", "Falha ao consultar empresa")}


@mcp.tool
async def listar_usuarios_empresa(whatsapp_number: str, empresa_id: int) -> dict:
    """Lista os usuários vinculados a uma empresa."""
    sess = await _get_session(whatsapp_number)
    return {"usuarios": await _call(sess, "GET", f"/companies/{empresa_id}/users", "Falha ao listar usuários da empresa")}


@mcp.tool
async def criar_empresa(whatsapp_number: str, dados: dict) -> dict:
    """Cria uma empresa. 'dados' obrigatórios: name, legal_name, cnpj, email,
    phone, street, number, neighborhood, zip_code. Opcionais: complement,
    has_contract, contract_start_date, contract_end_date, contract_value,
    hourly_rate, contract_status, commercial_responsible, service_type, notes."""
    sess = await _get_session(whatsapp_number)
    return {"empresa": await _call(sess, "POST", "/companies/", "Falha ao criar empresa", json=dados)}


@mcp.tool
async def editar_empresa(whatsapp_number: str, empresa_id: int, dados: dict) -> dict:
    """Edita uma empresa (mesmos campos de criar_empresa, mais is_active;
    envie só o que mudar)."""
    sess = await _get_session(whatsapp_number)
    return {"empresa": await _call(sess, "PUT", f"/companies/{empresa_id}", "Falha ao editar empresa", json=dados)}


@mcp.tool
async def alterar_status_empresa(whatsapp_number: str, empresa_id: int, ativa: bool, confirmar: bool = False) -> dict:
    """Ativa ou desativa uma empresa. Desativar exige confirmar=True."""
    if not ativa:
        _confirmar(confirmar, f"desativar empresa #{empresa_id}")
    sess = await _get_session(whatsapp_number)
    if ativa:
        return await _call(sess, "PUT", f"/companies/{empresa_id}/activate", "Falha ao ativar empresa")
    return await _call(sess, "DELETE", f"/companies/{empresa_id}", "Falha ao desativar empresa")


# --- Categorias de tickets --------------------------------------------------

@mcp.tool
async def listar_categorias_todas(whatsapp_number: str, busca: str | None = None, ativa: bool | None = None) -> dict:
    """Lista categorias de tickets, inclusive inativas (use 'ativa' para filtrar)."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, is_active=None if ativa is None else str(ativa).lower(), limit=100)
    return {"categorias": await _call(sess, "GET", "/categories/", "Falha ao listar categorias", params=params)}


@mcp.tool
async def criar_categoria(whatsapp_number: str, nome: str, descricao: str | None = None, cor: str = "#6B7280") -> dict:
    """Cria uma categoria de tickets."""
    sess = await _get_session(whatsapp_number)
    body = {"name": nome, "description": descricao, "color": cor}
    return {"categoria": await _call(sess, "POST", "/categories/", "Falha ao criar categoria", json=body)}


@mcp.tool
async def editar_categoria(whatsapp_number: str, categoria_id: int, dados: dict) -> dict:
    """Edita uma categoria. 'dados': name, description, color, is_active."""
    sess = await _get_session(whatsapp_number)
    return {"categoria": await _call(sess, "PUT", f"/categories/{categoria_id}", "Falha ao editar categoria", json=dados)}


@mcp.tool
async def alterar_status_categoria(whatsapp_number: str, categoria_id: int, ativa: bool, confirmar: bool = False) -> dict:
    """Ativa ou desativa uma categoria. Desativar exige confirmar=True."""
    if not ativa:
        _confirmar(confirmar, f"desativar categoria #{categoria_id}")
    sess = await _get_session(whatsapp_number)
    if ativa:
        return await _call(sess, "PUT", f"/categories/{categoria_id}/activate", "Falha ao ativar categoria")
    return await _call(sess, "DELETE", f"/categories/{categoria_id}", "Falha ao desativar categoria")


# --- Ativos -----------------------------------------------------------------

@mcp.tool
async def listar_ativos(
    whatsapp_number: str,
    busca: str | None = None,
    status: str | None = None,
    categoria_id: int | None = None,
    empresa_id: int | None = None,
    em_manutencao: bool | None = None,
    limite: int = 100,
    pular: int = 0,
) -> dict:
    """Lista ativos (equipamentos) com filtros."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, status=status, category_id=categoria_id, company_id=empresa_id,
                     in_maintenance=em_manutencao, limit=min(limite, 500), skip=pular)
    data = await _call(sess, "GET", "/assets/", "Falha ao listar ativos", params=params)
    return {"total": len(data), "ativos": data}


@mcp.tool
async def detalhar_ativo(whatsapp_number: str, ativo_id: int) -> dict:
    """Retorna os dados completos de um ativo."""
    sess = await _get_session(whatsapp_number)
    return {"ativo": await _call(sess, "GET", f"/assets/{ativo_id}", "Falha ao consultar ativo")}


@mcp.tool
async def criar_ativo(whatsapp_number: str, dados: dict) -> dict:
    """Cria um ativo. 'dados': name, asset_tag (obrigatórios), serial_number,
    status, location, purchase_date, warranty_expiry, purchase_cost, notes,
    in_maintenance, category_id, assigned_to_id, company_id."""
    sess = await _get_session(whatsapp_number)
    return {"ativo": await _call(sess, "POST", "/assets/", "Falha ao criar ativo", json=dados)}


@mcp.tool
async def editar_ativo(whatsapp_number: str, ativo_id: int, dados: dict) -> dict:
    """Edita um ativo (mesmos campos de criar_ativo; envie só o que mudar)."""
    sess = await _get_session(whatsapp_number)
    return {"ativo": await _call(sess, "PUT", f"/assets/{ativo_id}", "Falha ao editar ativo", json=dados)}


@mcp.tool
async def excluir_ativo(whatsapp_number: str, ativo_id: int, confirmar: bool = False) -> dict:
    """EXCLUI DEFINITIVAMENTE um ativo. Exige confirmar=True."""
    _confirmar(confirmar, f"excluir ativo #{ativo_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/assets/{ativo_id}", "Falha ao excluir ativo")


@mcp.tool
async def listar_categorias_ativos(whatsapp_number: str) -> dict:
    """Lista as categorias de ativos."""
    sess = await _get_session(whatsapp_number)
    return {"categorias": await _call(sess, "GET", "/assets/categories/", "Falha ao listar categorias de ativos")}


@mcp.tool
async def criar_categoria_ativo(whatsapp_number: str, nome: str, descricao: str | None = None) -> dict:
    """Cria uma categoria de ativos."""
    sess = await _get_session(whatsapp_number)
    body = {"name": nome, "description": descricao}
    return {"categoria": await _call(sess, "POST", "/assets/categories/", "Falha ao criar categoria de ativo", json=body)}


@mcp.tool
async def editar_categoria_ativo(whatsapp_number: str, categoria_id: int, dados: dict) -> dict:
    """Edita uma categoria de ativos. 'dados': name, description, is_active."""
    sess = await _get_session(whatsapp_number)
    return {"categoria": await _call(sess, "PUT", f"/assets/categories/{categoria_id}", "Falha ao editar categoria de ativo", json=dados)}


@mcp.tool
async def excluir_categoria_ativo(whatsapp_number: str, categoria_id: int, confirmar: bool = False) -> dict:
    """Exclui uma categoria de ativos. Exige confirmar=True."""
    _confirmar(confirmar, f"excluir categoria de ativo #{categoria_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/assets/categories/{categoria_id}", "Falha ao excluir categoria de ativo")


# --- Tickets: edição, exclusão e anexos -------------------------------------

@mcp.tool
async def editar_ticket(whatsapp_number: str, ticket_id: int, dados: dict) -> dict:
    """Edita campos de um ticket. 'dados': title, description, status, priority,
    category_id, assigned_to_id, solution, time_spent_hours."""
    sess = await _get_session(whatsapp_number)
    t = await _call(sess, "PUT", f"/tickets/{ticket_id}", "Falha ao editar ticket", json=dados)
    return {"mensagem": f"Ticket #{ticket_id} atualizado.", "ticket": _ticket_resumo(t)}


@mcp.tool
async def excluir_ticket(whatsapp_number: str, ticket_id: int, confirmar: bool = False) -> dict:
    """EXCLUI DEFINITIVAMENTE um ticket (somente admin). Exige confirmar=True."""
    _confirmar(confirmar, f"excluir ticket #{ticket_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/tickets/{ticket_id}", "Falha ao excluir ticket")


@mcp.tool
async def listar_anexos_ticket(whatsapp_number: str, ticket_id: int) -> dict:
    """Lista os anexos de um ticket (id, nome, tamanho, tipo)."""
    sess = await _get_session(whatsapp_number)
    t = await _call(sess, "GET", f"/tickets/{ticket_id}", "Falha ao consultar ticket")
    return {"anexos": t.get("attachments", [])}


@mcp.tool
async def baixar_anexo_ticket(whatsapp_number: str, ticket_id: int, anexo_id: int) -> dict:
    """Baixa um anexo e devolve o conteúdo em base64 (limite de 5 MB)."""
    sess = await _get_session(whatsapp_number)
    resp = await _api(
        sess, "GET", f"/tickets/{ticket_id}/attachments/{anexo_id}/download",
        params={"token": sess["token"]},
    )
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao baixar anexo"))
    if len(resp.content) > 5 * 1024 * 1024:
        raise ToolError("Anexo maior que 5 MB; baixe pela interface web.")
    return {
        "content_type": resp.headers.get("content-type"),
        "tamanho": len(resp.content),
        "conteudo_base64": base64.b64encode(resp.content).decode(),
    }


@mcp.tool
async def enviar_anexo_ticket(
    whatsapp_number: str,
    ticket_id: int,
    nome_arquivo: str,
    conteudo_base64: str,
    content_type: str = "application/octet-stream",
) -> dict:
    """Envia um arquivo (conteúdo em base64) como anexo de um ticket."""
    try:
        raw = base64.b64decode(conteudo_base64, validate=True)
    except Exception:
        raise ToolError("conteudo_base64 inválido.")
    sess = await _get_session(whatsapp_number)
    resp = await _api(
        sess, "POST", f"/tickets/{ticket_id}/attachments",
        files={"file": (nome_arquivo, raw, content_type)},
    )
    if resp.status_code not in (200, 201):
        raise ToolError(_err(resp, "Falha ao enviar anexo"))
    return {"mensagem": f"Anexo '{nome_arquivo}' enviado ao ticket #{ticket_id}.", "resposta": resp.json()}


# --- Avaliações -------------------------------------------------------------

@mcp.tool
async def avaliar_ticket(whatsapp_number: str, ticket_id: int, nota: int, feedback: str | None = None,
                         qualidade_solucao: int | None = None, tempo_resposta: int | None = None,
                         nota_tecnico: int | None = None) -> dict:
    """Cria a avaliação (notas de 1 a 5) de um ticket. O backend só permite ao
    criador do ticket avaliar."""
    sess = await _get_session(whatsapp_number)
    body = _params(rating=nota, feedback=feedback, resolution_quality=qualidade_solucao,
                   response_time_rating=tempo_resposta, technician_rating=nota_tecnico)
    return {"avaliacao": await _call(sess, "POST", f"/evaluations/tickets/{ticket_id}/evaluation", "Falha ao avaliar ticket", json=body)}


@mcp.tool
async def ver_avaliacao_ticket(whatsapp_number: str, ticket_id: int) -> dict:
    """Retorna a avaliação de um ticket."""
    sess = await _get_session(whatsapp_number)
    return {"avaliacao": await _call(sess, "GET", f"/evaluations/tickets/{ticket_id}/evaluation", "Falha ao consultar avaliação")}


@mcp.tool
async def editar_avaliacao_ticket(whatsapp_number: str, ticket_id: int, dados: dict) -> dict:
    """Edita a avaliação de um ticket. 'dados': rating, feedback,
    resolution_quality, response_time_rating, technician_rating."""
    sess = await _get_session(whatsapp_number)
    return {"avaliacao": await _call(sess, "PUT", f"/evaluations/tickets/{ticket_id}/evaluation", "Falha ao editar avaliação", json=dados)}


@mcp.tool
async def excluir_avaliacao_ticket(whatsapp_number: str, ticket_id: int, confirmar: bool = False) -> dict:
    """Exclui a avaliação de um ticket. Exige confirmar=True."""
    _confirmar(confirmar, f"excluir avaliação do ticket #{ticket_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/evaluations/tickets/{ticket_id}/evaluation", "Falha ao excluir avaliação")


@mcp.tool
async def listar_avaliacoes(whatsapp_number: str, nota: int | None = None, tecnico_id: int | None = None,
                            data_inicio: str | None = None, data_fim: str | None = None,
                            limite: int = 100, pular: int = 0) -> dict:
    """Lista avaliações com filtros (datas no formato YYYY-MM-DD)."""
    sess = await _get_session(whatsapp_number)
    params = _params(rating=nota, technician_id=tecnico_id, date_from=data_inicio,
                     date_to=data_fim, limit=min(limite, 1000), skip=pular)
    data = await _call(sess, "GET", "/evaluations/evaluations", "Falha ao listar avaliações", params=params)
    return {"total": len(data), "avaliacoes": data}


@mcp.tool
async def metricas_satisfacao(whatsapp_number: str, dias: int = 30, tecnico_id: int | None = None,
                              por_tecnico: bool = False) -> dict:
    """Métricas de satisfação do período. por_tecnico=true devolve o ranking por técnico."""
    sess = await _get_session(whatsapp_number)
    if por_tecnico:
        return {"tecnicos": await _call(sess, "GET", "/evaluations/metrics/technicians",
                                        "Falha ao obter métricas", params={"days": dias})}
    return await _call(sess, "GET", "/evaluations/metrics/satisfaction", "Falha ao obter métricas",
                       params=_params(days=dias, technician_id=tecnico_id))


# --- Relatórios e dashboard -------------------------------------------------

RELATORIOS = {
    "dashboard_stats": "/dashboard/stats",
    "tickets_por_mes": "/dashboard/tickets-by-month",
    "desempenho_tecnicos_dashboard": "/dashboard/technician-performance",
    "tendencia_prioridades": "/dashboard/priority-trends",
    "performance_tecnicos": "/reports/performance/technicians",
    "metricas_departamento": "/reports/metrics/department",
    "linha_do_tempo": "/reports/metrics/timeline",
    "sla": "/reports/sla/analysis",
    "exportar_dados": "/reports/export/data",
    "geral": "/reports/general",
    "por_empresa": "/reports/by-company",
    "por_usuario": "/reports/by-user",
    "por_usuario_empresa": "/reports/by-user-company",
    "por_categoria": "/reports/by-category",
    "detalhado_empresa_usuario": "/reports/detailed-company-user",
    "satisfacao_avancado": "/reports/advanced/satisfaction-analysis",
    "reabertos": "/reports/advanced/reopened-analysis",
    "produtividade": "/reports/advanced/productivity-analysis",
    "financeiro_consolidado": "/reports/advanced/financial-consolidated",
    "carga_trabalho": "/reports/advanced/workload-distribution",
}


@mcp.tool
async def gerar_relatorio(whatsapp_number: str, tipo: str, parametros: dict | None = None) -> dict:
    """Gera um relatório. 'tipo' é um de: dashboard_stats, tickets_por_mes,
    desempenho_tecnicos_dashboard, tendencia_prioridades, performance_tecnicos,
    metricas_departamento, linha_do_tempo, sla, exportar_dados, geral,
    por_empresa, por_usuario, por_usuario_empresa, por_categoria,
    detalhado_empresa_usuario, satisfacao_avancado, reabertos, produtividade,
    financeiro_consolidado, carga_trabalho, financeiro_empresa (exige
    parametros={'company_id': N}). 'parametros' são filtros de query
    (ex.: {'days': 30}, datas, company_id etc.)."""
    sess = await _get_session(whatsapp_number)
    params = dict(parametros or {})
    if tipo == "financeiro_empresa":
        cid = params.pop("company_id", None)
        if not cid:
            raise ToolError("Informe parametros={'company_id': N}.")
        path = f"/reports/financial/company/{int(cid)}"
    elif tipo in RELATORIOS:
        path = RELATORIOS[tipo]
    else:
        raise ToolError(f"Tipo inválido. Use: {', '.join(RELATORIOS)}, financeiro_empresa")
    return {"tipo": tipo, "dados": await _call(sess, "GET", path, "Falha ao gerar relatório", params=params)}


# --- Templates de tickets ---------------------------------------------------

@mcp.tool
async def listar_templates(
    whatsapp_number: str,
    busca: str | None = None,
    categoria_id: int | None = None,
    ativo: bool | None = None,
) -> dict:
    """Lista templates de tickets (formulários que pré-preenchem a abertura de
    um ticket), com seus campos. Admin vê também os inativos."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, category_id=categoria_id, is_active=ativo)
    data = await _call(sess, "GET", "/templates/", "Falha ao listar templates", params=params)
    return {"total": len(data), "templates": data}


@mcp.tool
async def detalhar_template(whatsapp_number: str, template_id: int) -> dict:
    """Retorna um template com todos os seus campos."""
    sess = await _get_session(whatsapp_number)
    return {"template": await _call(sess, "GET", f"/templates/{template_id}", "Falha ao consultar template")}


@mcp.tool
async def criar_template(
    whatsapp_number: str,
    nome: str,
    campos: list[dict] | None = None,
    descricao: str | None = None,
    categoria_id: int | None = None,
    ativo: bool = True,
) -> dict:
    """Cria um template de ticket. 'campos' é uma lista de objetos:
    {"name": "Equipamento", "type": "text|textarea|select", "required": true,
    "options": ["A","B"]}. 'options' é obrigatório para type=select.
    Nomes de campos não podem se repetir."""
    body = {"name": nome, "description": descricao, "category_id": categoria_id,
            "fields": campos or [], "is_active": ativo}
    sess = await _get_session(whatsapp_number)
    return {"template": await _call(sess, "POST", "/templates/", "Falha ao criar template", json=body)}


@mcp.tool
async def editar_template(whatsapp_number: str, template_id: int, dados: dict) -> dict:
    """Edita um template (envie só o que muda). 'dados': name, description,
    category_id, is_active e fields (lista completa; substitui os campos atuais)."""
    sess = await _get_session(whatsapp_number)
    return {"template": await _call(sess, "PUT", f"/templates/{template_id}", "Falha ao editar template", json=dados)}


@mcp.tool
async def excluir_template(whatsapp_number: str, template_id: int, confirmar: bool = False) -> dict:
    """EXCLUI DEFINITIVAMENTE um template. Exige confirmar=True. Para apenas
    escondê-lo, use editar_template com is_active=false."""
    _confirmar(confirmar, f"excluir template #{template_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/templates/{template_id}", "Falha ao excluir template")


# --- Base de Conhecimento ---------------------------------------------------

@mcp.tool
async def listar_artigos(
    whatsapp_number: str,
    busca: str | None = None,
    categoria_id: int | None = None,
    apenas_faq: bool | None = None,
    empresa_id: int | None = None,
    visibilidade: str | None = None,
    limite: int = 100,
    pular: int = 0,
) -> dict:
    """Lista artigos da Base de Conhecimento (sem o conteúdo completo; use
    detalhar_artigo). visibilidade: public (todas as empresas) | restricted
    (somente empresas vinculadas). empresa_id filtra os artigos visíveis a uma
    empresa (públicos + restritos dela)."""
    sess = await _get_session(whatsapp_number)
    params = _params(search=busca, category_id=categoria_id, is_faq=apenas_faq,
                     company_id=empresa_id, visibility=visibilidade,
                     limit=min(limite, 500), skip=pular)
    data = await _call(sess, "GET", "/knowledge/articles", "Falha ao listar artigos", params=params)
    return {"total": len(data), "artigos": data}


@mcp.tool
async def detalhar_artigo(whatsapp_number: str, artigo_id: int) -> dict:
    """Retorna um artigo completo: conteúdo, visibilidade, empresas vinculadas e anexos."""
    sess = await _get_session(whatsapp_number)
    return {"artigo": await _call(sess, "GET", f"/knowledge/articles/{artigo_id}", "Falha ao consultar artigo")}


@mcp.tool
async def criar_artigo(
    whatsapp_number: str,
    titulo: str,
    conteudo: str,
    visibilidade: str = "public",
    empresa_ids: list[int] | None = None,
    resumo: str | None = None,
    tags: str | None = None,
    categoria_id: int | None = None,
    faq: bool = False,
) -> dict:
    """Cria e publica um artigo. visibilidade='public' vale para todas as
    empresas; visibilidade='restricted' exige empresa_ids (uma ou mais empresas
    que poderão ver o artigo; use para conteúdo com acessos, pastas etc.).
    Obtenha ids de empresas via listar_empresas."""
    body = {"title": titulo, "content": conteudo, "visibility": visibilidade,
            "company_ids": empresa_ids or [], "is_faq": faq,
            "summary": resumo, "tags": tags, "category_id": categoria_id}
    sess = await _get_session(whatsapp_number)
    return {"artigo": await _call(sess, "POST", "/knowledge/articles", "Falha ao criar artigo", json=body)}


@mcp.tool
async def editar_artigo(whatsapp_number: str, artigo_id: int, dados: dict) -> dict:
    """Edita um artigo (envie só o que muda). 'dados': title, content, summary,
    tags, is_faq, category_id, visibility ('public'|'restricted') e company_ids
    (lista de ids; substitui as empresas atuais). Ao mudar para 'public' os
    vínculos de empresa são removidos."""
    sess = await _get_session(whatsapp_number)
    return {"artigo": await _call(sess, "PUT", f"/knowledge/articles/{artigo_id}", "Falha ao editar artigo", json=dados)}


@mcp.tool
async def excluir_artigo(whatsapp_number: str, artigo_id: int, confirmar: bool = False) -> dict:
    """EXCLUI DEFINITIVAMENTE um artigo e seus anexos. Exige confirmar=True."""
    _confirmar(confirmar, f"excluir artigo #{artigo_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/knowledge/articles/{artigo_id}", "Falha ao excluir artigo")


@mcp.tool
async def enviar_anexo_artigo(
    whatsapp_number: str,
    artigo_id: int,
    nome_arquivo: str,
    conteudo_base64: str,
    content_type: str = "application/octet-stream",
) -> dict:
    """Anexa um arquivo (base64) a um artigo. Extensões: pdf, doc, docx, txt, png, jpg, jpeg, gif (até 10 MB)."""
    try:
        raw = base64.b64decode(conteudo_base64, validate=True)
    except Exception:
        raise ToolError("conteudo_base64 inválido.")
    sess = await _get_session(whatsapp_number)
    resp = await _api(
        sess, "POST", f"/knowledge/articles/{artigo_id}/attachments",
        files={"file": (nome_arquivo, raw, content_type)},
    )
    if resp.status_code not in (200, 201):
        raise ToolError(_err(resp, "Falha ao enviar anexo"))
    return resp.json()


@mcp.tool
async def baixar_anexo_artigo(whatsapp_number: str, artigo_id: int, anexo_id: int) -> dict:
    """Baixa um anexo de artigo em base64 (limite de 5 MB)."""
    sess = await _get_session(whatsapp_number)
    resp = await _api(
        sess, "GET", f"/knowledge/articles/{artigo_id}/attachments/{anexo_id}/download",
        params={"token": sess["token"]},
    )
    if resp.status_code != 200:
        raise ToolError(_err(resp, "Falha ao baixar anexo"))
    if len(resp.content) > 5 * 1024 * 1024:
        raise ToolError("Anexo maior que 5 MB; baixe pela interface web.")
    return {
        "content_type": resp.headers.get("content-type"),
        "tamanho": len(resp.content),
        "conteudo_base64": base64.b64encode(resp.content).decode(),
    }


@mcp.tool
async def remover_anexo_artigo(whatsapp_number: str, artigo_id: int, anexo_id: int, confirmar: bool = False) -> dict:
    """Remove um anexo de um artigo. Exige confirmar=True."""
    _confirmar(confirmar, f"remover anexo #{anexo_id} do artigo #{artigo_id}")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "DELETE", f"/knowledge/articles/{artigo_id}/attachments/{anexo_id}",
                       "Falha ao remover anexo")


# --- Configurações ----------------------------------------------------------

@mcp.tool
async def ver_configuracoes(whatsapp_number: str) -> dict:
    """Lê as configurações do sistema (general, sla, permissions, integrations)."""
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "GET", "/settings/", "Falha ao ler configurações")


@mcp.tool
async def alterar_configuracoes(whatsapp_number: str, dados: dict, confirmar: bool = False) -> dict:
    """Altera configurações do sistema. 'dados': {general:{}, sla:{}, permissions:{}, integrations:{}}
    (só as seções/chaves a mudar). Exige confirmar=True."""
    _confirmar(confirmar, "alterar configurações do sistema")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "PUT", "/settings/", "Falha ao alterar configurações", json=dados)


@mcp.tool
async def resetar_configuracoes(whatsapp_number: str, confirmar: bool = False) -> dict:
    """APAGA TODAS as configurações e volta ao padrão (irreversível). Exige confirmar=True."""
    _confirmar(confirmar, "resetar todas as configurações")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "GET", "/settings/reset", "Falha ao resetar configurações")


@mcp.tool
async def testar_email(whatsapp_number: str, confirmar: bool = False) -> dict:
    """Testa a configuração SMTP (pode enviar um e-mail real). Exige confirmar=True."""
    _confirmar(confirmar, "testar envio de e-mail")
    sess = await _get_session(whatsapp_number)
    return await _call(sess, "GET", "/settings/test-email", "Falha ao testar e-mail")


# ---------------------------------------------------------------------------
# HTTP app: Streamable HTTP + autenticação por API key (OpenBot -> MCP)
# ---------------------------------------------------------------------------

class ApiKeyAuth:
    """Middleware ASGI: exige X-API-Key (ou Authorization: Bearer) igual à
    BOT_API_KEY. Libera apenas /health sem autenticação."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope["path"] == "/health":
            await self._json(send, 200, b'{"status":"ok"}')
            return

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        key = headers.get("x-api-key", "")
        if not key:
            auth = headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                key = auth[7:].strip()

        valid = [k for k in (BOT_API_KEY, MUSE_API_KEY) if k]
        if not key or not any(secrets.compare_digest(key, k) for k in valid):
            await self._json(send, 401, b'{"error":"invalid or missing API key"}')
            return

        await self.app(scope, receive, send)

    @staticmethod
    async def _json(send, status: int, body: bytes):
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": body})


mcp_app = mcp.http_app(path="/mcp")
app = ApiKeyAuth(mcp_app)

if __name__ == "__main__":
    if not BOT_API_KEY:
        print("AVISO: BOT_API_KEY não definida - todas as chamadas serão rejeitadas.")
    print(f"Servidor MCP em http://{MCP_HOST}:{MCP_PORT}/mcp")
    uvicorn.run(app, host=MCP_HOST, port=MCP_PORT)
