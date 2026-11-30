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
import os
import re
import secrets
import time

import httpx
import uvicorn
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

load_dotenv()

TICKETS_API_URL = os.getenv("TICKETS_API_URL", "http://127.0.0.1:8000").rstrip("/")
BOT_API_KEY = os.getenv("BOT_API_KEY", "")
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


async def _get_session(whatsapp_number: str) -> dict:
    """Resolve o número de WhatsApp para uma sessão autenticada (JWT + dados do
    usuário), usando o endpoint interno do backend. Faz cache por número."""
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

        if not BOT_API_KEY or not key or not secrets.compare_digest(key, BOT_API_KEY):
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
