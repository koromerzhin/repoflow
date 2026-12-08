"""Configuration centralisée de RepoFlow, chargée depuis l'environnement."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ProviderName = Literal["demo", "github"]


class Settings(BaseSettings):
    """Paramètres applicatifs.

    Toutes les variables peuvent être surchargées via l'environnement en
    utilisant le préfixe ``REPOFLOW_`` (ex. ``REPOFLOW_DATABASE_URL``).
    Aucune valeur secrète n'a de défaut.
    """

    model_config = SettingsConfigDict(
        env_prefix="REPOFLOW_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "RepoFlow"
    version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    api_v1_prefix: str = "/api/v1"
    # ``NoDecode`` : on accepte une liste séparée par des virgules plutôt que
    # du JSON, décodée par le validateur ci-dessous.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    database_url: str = "sqlite+pysqlite:///./repoflow.db"
    auto_create_tables: bool = True

    # Réglages de pool SQLAlchemy (PostgreSQL et autres bases non-SQLite).
    db_pool_pre_ping: bool = True
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)

    # Durée de mise en cache mémoire des données du fournisseur (secondes).
    # 0 désactive le cache. Le cache est invalidé par ``?refresh=true``.
    cache_ttl_seconds: int = Field(default=30, ge=0)

    # Intervalles de vérification (secondes) : dépôts 1x/jour, autres 1x/heure.
    repository_sync_interval_seconds: int = Field(default=86400, ge=0)
    data_sync_interval_seconds: int = Field(default=3600, ge=0)

    # Backend de cache : ``memory`` (par instance) ou ``redis`` (partagé).
    # Une panne Redis replie automatiquement sur le cache mémoire.
    cache_backend: Literal["memory", "redis"] = "memory"
    cache_redis_url: str = "redis://localhost:6379/0"

    # Intégration GitHub.
    # ``demo`` n'exige aucun token : des données fictives sont servies.
    # ``github`` nécessite un token et interroge l'API GitHub réelle.
    github_provider: ProviderName = "demo"
    github_token: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    github_timeout: float = 30.0
    github_per_page: int = Field(default=100, ge=1, le=100)
    github_max_pages: int = Field(default=10, ge=1, le=100)
    # Nombre de dépôts interrogés en parallèle lors de l'agrégation des PR
    # (borne la charge imposée à l'API GitHub).
    github_max_concurrency: int = Field(default=8, ge=1, le=50)
    # Budget maximal, en secondes, alloué à la récupération des PR d'un dépôt.
    # Au-delà, le dépôt est ignoré et les données déjà collectées sont servies.
    github_collection_timeout: float = Field(default=30.0, gt=0)

    # GitHub App (prioritaire sur le token personnel si configurée).
    # Le jeton d'installation est échangé automatiquement (quota 15 000/h).
    # La clé privée peut être fournie en PEM (``\n`` échappés acceptés) ou en
    # base64 dans ``REPOFLOW_GITHUB_APP_PRIVATE_KEY``.
    github_app_id: str | None = None
    github_app_private_key: SecretStr | None = None
    github_app_installation_id: int | None = None

    # Transport GraphQL pour la liste des pull requests (1 requête par page
    # au lieu de 4-5 par pull request en REST).
    github_use_graphql: bool = False

    # La fusion automatique est désactivée par défaut et ne doit pas être
    # activée tant que les garde-fous serveur ne sont pas en place.
    auto_merge_enabled_globally: bool = False
    kill_switch_engaged: bool = False

    # Worker d'analyse périodique (désactivé par défaut).
    worker_enabled: bool = False
    worker_interval_seconds: int = Field(default=300, ge=1)

    # Rétention du journal d'audit, en jours (0 = illimitée).
    # La purge s'exécute à chaque passe du worker.
    audit_retention_days: int = Field(default=0, ge=0)

    # Observabilité.
    # Identifiant de corrélation et journal d'accès : toujours actifs.
    # Exposition des métriques (``/api/metrics``).
    metrics_enabled: bool = True

    # Authentification : jeton porteur partagé (vide = authentification
    # désactivée, adapté au développement et au mode démonstration). Lorsqu'il
    # est défini, les routes de l'API v1 exigent ``Authorization: Bearer``.
    api_token: SecretStr | None = None
    # Préfixes d'URL protégés par le jeton (sondes et métriques restent
    # accessibles aux orchestrateurs sans authentification).
    auth_protected_prefixes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["/api/v1"]
    )

    # Durcissement sécurité.
    security_headers_enabled: bool = True
    # En-tête HSTS : à activer uniquement en HTTPS (désactivé en développement).
    hsts_enabled: bool = False
    # Limitation de débit par adresse IP (fenêtre fixe, en mémoire). Désactivé
    # par défaut ; à activer derrière un proxy qui définit l'adresse réelle.
    rate_limit_enabled: bool = False
    rate_limit_requests: int = Field(default=120, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    # Backend du limiteur : "memory" (par instance) ou "redis" (partagé,
    # repli automatique sur mémoire en cas de panne).
    rate_limit_backend: Literal["memory", "redis"] = "memory"

    @field_validator("cors_origins", "auth_protected_prefixes", mode="before")
    @classmethod
    def _split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    # Une variable d'environnement vide (ex. ``REPOFLOW_GITHUB_APP_ID=`` dans
    # ``.env``) signifie « non configuré », pas une valeur invalide.
    @field_validator(
        "github_app_id", "github_app_private_key", "github_app_installation_id", mode="before"
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def is_demo(self) -> bool:
        return self.github_provider == "demo"

    @property
    def auth_enabled(self) -> bool:
        """Vrai lorsqu'un jeton d'accès est configuré."""
        token = self.api_token
        return bool(token is not None and token.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    """Retourne l'instance de configuration mise en cache."""
    return Settings()
