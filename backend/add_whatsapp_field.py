"""
Script para adicionar a coluna whatsapp_number na tabela users.

Necessária para a integração com o OpenBot/WhatsApp (serviço MCP):
o número de WhatsApp do usuário é o que identifica quem está falando
com o bot e em nome de quem as ações são executadas.

Executar na VPS após fazer pull do código:
    cd backend
    python add_whatsapp_field.py
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'tickets.db')


def add_whatsapp_field():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    try:
        cursor.execute("PRAGMA table_info(users)")
        columns = [row[1] for row in cursor.fetchall()]

        if 'whatsapp_number' in columns:
            print("✅ Coluna 'whatsapp_number' já existe em 'users'")
        else:
            print("📋 Adicionando coluna 'whatsapp_number' em 'users'...")
            cursor.execute(
                "ALTER TABLE users ADD COLUMN whatsapp_number VARCHAR(20)"
            )
            print("✅ Coluna adicionada")

        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_whatsapp_number "
            "ON users (whatsapp_number)"
        )
        print("✅ Índice único 'ix_users_whatsapp_number' pronto")

        conn.commit()
        print("\n✅ Migração concluída com sucesso!")

    except Exception as e:
        print(f"❌ Erro na migração: {e}")
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    add_whatsapp_field()
