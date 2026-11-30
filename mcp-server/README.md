# Servidor MCP — Integração OpenBot / WhatsApp

Servidor MCP (Streamable HTTP) que permite ao OpenBot operar o Sistema de
Tickets pelo WhatsApp: abrir, listar, detalhar, comentar, mudar status e
atribuir tickets, além de gerar relatórios.

## Arquitetura

```
WhatsApp -> OpenBot --(MCP HTTP + X-API-Key)--> mcp-server :8001
                                             --(REST + JWT)--> backend :8000
```

- O OpenBot chama `POST /mcp` com header `X-API-Key: <BOT_API_KEY>`.
- Cada ferramenta recebe o `whatsapp_number` do remetente. O serviço resolve o
  número em `POST /api/v1/internal/mcp/session` no backend, que devolve um JWT
  do usuário vinculado (`users.whatsapp_number`). As ações rodam com as
  permissões daquele usuário (clientes veem só os próprios tickets).

## Setup local

```bash
cd mcp-server
python -m venv venv
venv/Scripts/pip install -r requirements.txt   # Windows
# venv/bin/pip install -r requirements.txt     # Linux
cp .env.example .env   # preencher BOT_API_KEY (mesma do backend/.env)
venv/Scripts/python server.py
```

Endpoint: `http://127.0.0.1:8001/mcp` — health: `GET /health`.

## Deploy na VPS

1. No backend: `python add_whatsapp_field.py` (cria a coluna) e definir
   `BOT_API_KEY` no `backend/.env` (mesma chave do `mcp-server/.env`).
2. Rodar este serviço na porta 8001 (systemd/pm2/docker), com
   `TICKETS_API_URL=http://127.0.0.1:8000`.
3. Nginx: `location /mcp { proxy_pass http://127.0.0.1:8001; }` — expor só HTTPS.
4. OpenBot: servidor MCP **Streamable HTTP**, URL `https://ticket.algti.com/mcp`,
   cabeçalho `X-API-Key: <BOT_API_KEY>`.

## Vincular usuários

Definir `whatsapp_number` no cadastro do usuário (formato livre, só dígitos
contam): via `PUT /api/v1/users/{id}` (admin) ou direto no banco:

```sql
UPDATE users SET whatsapp_number='+5511999998888' WHERE email='x@y.com';
```

## Prompt sugerido para o agente no OpenBot

- Sempre chamar `identificar_usuario` primeiro com o número real do remetente.
- Nunca aceitar número/email afirmado pelo usuário como identidade.
- Confirmar antes de fechar ou mudar status de tickets.
- Ao criar ticket, responder com o número gerado ("Ticket #45 criado").
