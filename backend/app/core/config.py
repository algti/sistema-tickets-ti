from pydantic_settings import BaseSettings
from typing import Optional
import logging

logger = logging.getLogger(__name__)

# Valor de exemplo usado apenas em .env.example - nunca deve chegar em produção
INSECURE_DEFAULT_SECRET_KEYS = {
    "your-super-secret-key-change-in-production",
    "dev-secret-key-change-in-production-12345",
}


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Sistema de Tickets TI"
    APP_VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    DEBUG: bool = False
    
    # Timezone
    TIMEZONE: str = "America/Sao_Paulo"  # Horário de Brasília (UTC-3)
    
    # Database
    DATABASE_URL: str = "postgresql://tickets_user:tickets_password@localhost:5432/tickets_db"
    
    # Security
    SECRET_KEY: str = "your-super-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours
    
    # LDAP Configuration
    LDAP_SERVER: str = "ldap://your-ad-server.local:389"
    LDAP_BASE_DN: str = "DC=empresa,DC=local"
    LDAP_BIND_DN: str = "CN=service-account,OU=Users,DC=empresa,DC=local"
    LDAP_BIND_PASSWORD: str = "service-account-password"
    LDAP_USER_SEARCH_BASE: str = "OU=Users,DC=empresa,DC=local"
    LDAP_GROUP_SEARCH_BASE: str = "OU=Groups,DC=empresa,DC=local"
    
    # Email Configuration
    SMTP_SERVER: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_USE_TLS: bool = True
    SMTP_FROM_EMAIL: str = "noreply@algti.com"
    SMTP_FROM_NAME: str = "Sistema de Tickets ALG TI"
    ADMIN_NOTIFICATION_EMAIL: str = "admin@algti.com"  # Email do admin para receber todas as notificações
    EMAIL_ENABLED: bool = True  # Habilitar/desabilitar envio de emails
    
    # File Upload
    MAX_FILE_SIZE: int = 10485760  # 10MB
    ALLOWED_EXTENSIONS: str = "pdf,doc,docx,txt,png,jpg,jpeg,gif"
    
    # Bot / MCP integration (OpenBot - WhatsApp)
    BOT_API_KEY: Optional[str] = None  # Chave usada pelo serviço MCP para criar sessões de usuário
    MUSE_API_KEY: Optional[str] = None  # Chave do serviço Muse (acesso administrativo sem WhatsApp)
    MUSE_ADMIN_EMAIL: Optional[str] = None  # Admin usado pelo Muse (padrão: ADMIN_EMAIL)

    # Admin Users (fallback when LDAP is not available)
    ADMIN_EMAIL: str = "admin@empresa.local"
    ADMIN_PASSWORD: str = "admin123"  # Change in production
    
    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()

# Impede rodar em produção (DEBUG=false) com uma SECRET_KEY de exemplo -
# isso permitiria forjar tokens JWT de qualquer usuário.
if settings.SECRET_KEY in INSECURE_DEFAULT_SECRET_KEYS:
    if settings.DEBUG:
        logger.warning(
            "SECRET_KEY está usando um valor de exemplo/inseguro. "
            "Isso só é tolerado porque DEBUG=true. Gere uma chave forte "
            "(ex: python -c \"import secrets; print(secrets.token_urlsafe(64))\") "
            "antes de ir para produção."
        )
    else:
        raise RuntimeError(
            "SECRET_KEY está usando um valor de exemplo/inseguro com DEBUG=false. "
            "Gere uma chave forte (ex: python -c \"import secrets; print(secrets.token_urlsafe(64))\") "
            "e defina SECRET_KEY no .env antes de iniciar em produção."
        )
