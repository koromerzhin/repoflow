"""Modèles ORM de RepoFlow.

Ces tables stockent la configuration locale (dépôts suivis, règles
d'automatisation), l'historique d'audit et les agrégats quotidiens. Les
données GitHub détaillées ne sont pas persistées : seuls des agrégats par
dépôt le sont, pour suivre leur évolution.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class RepositoryConfig(TimestampMixin, Base):
    """Dépôt GitHub suivi par l'application."""

    __tablename__ = "repository_configs"
    __table_args__ = (UniqueConstraint("full_name", name="uq_repository_full_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(255), default="main", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    rules: Mapped[list[AutomationRule]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )


class AutomationRule(TimestampMixin, Base):
    """Règle d'automatisation attachée à un dépôt.

    ``auto_merge_enabled`` vaut ``False`` par défaut : la fusion automatique
    n'est jamais activée implicitement.
    """

    __tablename__ = "automation_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("repository_configs.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    branch_pattern: Mapped[str] = mapped_column(String(255), default="*", nullable=False)
    auto_merge_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    required_approvals: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    require_green_checks: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    repository: Mapped[RepositoryConfig] = relationship(back_populates="rules")


class AuditEvent(TimestampMixin, Base):
    """Entrée de journal d'audit, immuable par convention."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    repository_full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pull_request_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(255), default="system", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


class SystemSetting(TimestampMixin, Base):
    """Réglage persistant modifiable à chaud (ex. arrêt d'urgence).

    Permet à l'arrêt d'urgence de survivre à un redémarrage, sans redéployer.
    """

    __tablename__ = "system_settings"
    __table_args__ = (UniqueConstraint("key", name="uq_system_settings_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class PersistedRepository(TimestampMixin, Base):
    """Dépôt persisté (lecture DB, alimenté par la synchronisation)."""

    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint(
            "data_source",
            "full_name",
            name="uq_repositories_source_full_name",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data_source: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    github_id: Mapped[str] = mapped_column(String(255), nullable=False)
    owner: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    default_branch: Mapped[str] = mapped_column(String(255), default="main", nullable=False)
    private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    open_issues_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    open_pull_requests_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    html_url: Mapped[str] = mapped_column(String(500), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PersistedPullRequest(TimestampMixin, Base):
    """Pull request persistée (lecture DB, alimentée par la synchronisation)."""

    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint(
            "data_source",
            "repository_full_name",
            "number",
            name="uq_pull_requests_source_repo_number",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data_source: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    repository_full_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    github_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    source_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    target_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(50), nullable=False)
    is_draft: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mergeable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    changed_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    additions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deletions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    review_decision: Mapped[str] = mapped_column(String(50), nullable=False, default="none")
    checks_state: Mapped[str] = mapped_column(String(50), nullable=False, default="unknown")
    checks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    reviews_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    timeline_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    html_url: Mapped[str] = mapped_column(String(500), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PersistedIssue(TimestampMixin, Base):
    """Issue persistée (lecture DB, alimentée par la synchronisation)."""

    __tablename__ = "issues"
    __table_args__ = (
        UniqueConstraint(
            "data_source",
            "repository_full_name",
            "number",
            name="uq_issues_source_repo_number",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data_source: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    repository_full_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    github_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(50), nullable=False)
    is_pull_request: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    labels_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    assignees_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    milestone: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    html_url: Mapped[str] = mapped_column(String(500), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DailySnapshot(TimestampMixin, Base):
    """Agrégat quotidien par dépôt, alimenté par le worker."""

    __tablename__ = "daily_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "repository_full_name", "snapshot_date", name="uq_daily_snapshots_repo_date"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_full_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    data_source: Mapped[str] = mapped_column(String(50), nullable=False, default="demo")
    open_pull_requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pull_requests_ready_to_merge: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pull_requests_with_failing_checks: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    pull_requests_pending_checks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    open_issues: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
