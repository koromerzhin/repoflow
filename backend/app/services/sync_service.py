"""Synchronisation des pull requests et issues vers la base de données.

La base de données est la source de lecture pour le front. Ce module
alimente (upsert) les tables ``pull_requests`` et ``issues`` depuis le
fournisseur (démo ou GitHub), et nettoie les enregistrements dont le dépôt
n'est plus accessible.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.github.provider import Provider
from app.integrations.github.types import (
    IssueRecord,
    PullRequestDetailRecord,
)
from app.models.entities import PersistedIssue, PersistedPullRequest, PersistedRepository
from app.services.merge_rules import aggregate_checks_state


def latest_synced_at(session: Session, model: type, data_source: str) -> datetime | None:
    """Dernier horodatage de synchronisation pour un type d'entité."""
    return session.scalar(select(func.max(model.synced_at)).where(model.data_source == data_source))


def _now() -> datetime:
    return datetime.now(UTC)


def _upsert_pull_request(
    session: Session, data_source: str, record: PullRequestDetailRecord
) -> None:
    existing = session.scalar(
        select(PersistedPullRequest).where(
            PersistedPullRequest.data_source == data_source,
            PersistedPullRequest.repository_full_name == record.repository_full_name,
            PersistedPullRequest.number == record.number,
        )
    )
    values = {
        "github_id": record.id,
        "title": record.title,
        "author": record.author,
        "source_branch": record.source_branch,
        "target_branch": record.target_branch,
        "state": record.state.value,
        "is_draft": record.is_draft,
        "mergeable": record.mergeable,
        "changed_files": record.changed_files,
        "additions": record.additions,
        "deletions": record.deletions,
        "review_decision": record.review_decision.value,
        "checks_state": aggregate_checks_state(record.checks).value,
        "checks_json": json.dumps([c.model_dump(mode="json") for c in record.checks]),
        "body": record.body,
        "files_json": json.dumps([f.model_dump(mode="json") for f in record.files]),
        "reviews_json": json.dumps([r.model_dump(mode="json") for r in record.reviews]),
        "timeline_json": json.dumps([t.model_dump(mode="json") for t in record.timeline]),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "html_url": record.html_url,
        "synced_at": _now(),
    }
    if existing is None:
        session.add(
            PersistedPullRequest(
                data_source=data_source,
                repository_full_name=record.repository_full_name,
                number=record.number,
                **values,
            )
        )
    else:
        for key, value in values.items():
            setattr(existing, key, value)


def _upsert_issue(session: Session, data_source: str, record: IssueRecord) -> None:
    existing = session.scalar(
        select(PersistedIssue).where(
            PersistedIssue.data_source == data_source,
            PersistedIssue.repository_full_name == record.repository_full_name,
            PersistedIssue.number == record.number,
        )
    )
    values = {
        "github_id": record.id,
        "title": record.title,
        "author": record.author,
        "state": record.state.value,
        "is_pull_request": record.is_pull_request,
        "body": record.body,
        "labels_json": json.dumps(list(record.labels)),
        "assignees_json": json.dumps(list(record.assignees)),
        "milestone": record.milestone,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "html_url": record.html_url,
        "synced_at": _now(),
    }
    if existing is None:
        session.add(
            PersistedIssue(
                data_source=data_source,
                repository_full_name=record.repository_full_name,
                number=record.number,
                **values,
            )
        )
    else:
        for key, value in values.items():
            setattr(existing, key, value)


async def sync_repositories(session: Session, provider: Provider) -> None:
    """Synchronise les dépôts accessibles (upsert + nettoyage)."""
    repositories = await provider.list_repositories()
    accessible = {r.full_name for r in repositories}

    for record in repositories:
        existing = session.scalar(
            select(PersistedRepository).where(
                PersistedRepository.data_source == provider.name,
                PersistedRepository.full_name == record.full_name,
            )
        )
        values = {
            "github_id": record.id,
            "owner": record.owner,
            "name": record.name,
            "default_branch": record.default_branch,
            "private": record.private,
            "archived": record.archived,
            "open_issues_count": record.open_issues_count,
            "open_pull_requests_count": record.open_pull_requests_count,
            "updated_at": record.updated_at,
            "html_url": record.html_url,
            "synced_at": _now(),
        }
        if existing is None:
            session.add(
                PersistedRepository(
                    data_source=provider.name,
                    full_name=record.full_name,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(existing, key, value)

    for row in list(
        session.scalars(
            select(PersistedRepository).where(PersistedRepository.data_source == provider.name)
        ).all()
    ):
        if row.full_name not in accessible:
            session.delete(row)
    session.commit()


async def sync_pull_requests(
    session: Session, provider: Provider, repository_full_name: str | None = None
) -> None:
    """Synchronise les pull requests (tous états) pour un ou tous les dépôts."""
    if repository_full_name is None:
        repositories = await provider.list_repositories()
        full_names = [r.full_name for r in repositories if not r.archived]
    else:
        full_names = [repository_full_name]

    for full_name in full_names:
        pull_requests = await provider.list_pull_requests(full_name, state="all")
        for pr in pull_requests:
            detail = await provider.get_pull_request(full_name, pr.number)
            _upsert_pull_request(session, provider.name, detail)
    session.commit()


async def sync_issues(
    session: Session,
    provider: Provider,
    repository_full_name: str | None = None,
    state: str = "all",
) -> None:
    """Synchronise les issues (tous états par défaut) pour un ou tous les dépôts."""
    if repository_full_name is None:
        repositories = await provider.list_repositories()
        full_names = [r.full_name for r in repositories if not r.archived]
    else:
        full_names = [repository_full_name]

    for full_name in full_names:
        issues = await provider.list_issues(full_name, state=state)
        for issue in issues:
            _upsert_issue(session, provider.name, issue)
    session.commit()


async def sync_all(session: Session, provider: Provider) -> None:
    """Synchronise PR + issues pour tous les dépôts accessibles, puis nettoie."""
    await sync_repositories(session, provider)
    repositories = await provider.list_repositories()
    accessible = {r.full_name for r in repositories if not r.archived}

    for repository in repositories:
        if repository.archived:
            continue
        await sync_pull_requests(session, provider, repository.full_name)
        await sync_issues(session, provider, repository.full_name, state="all")

    for model in (PersistedPullRequest, PersistedIssue):
        rows = list(session.scalars(select(model).where(model.data_source == provider.name)).all())
        for row in rows:
            if row.repository_full_name not in accessible:
                session.delete(row)
    session.commit()
