"""Services liés aux dépôts et aux pull requests."""

from __future__ import annotations

import asyncio
import json
import unicodedata
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import Codec
from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.core.i18n import DEFAULT_LOCALE
from app.db.session import get_session_factory
from app.integrations.github.provider import Provider
from app.integrations.github.types import (
    CheckRecord,
    IssueRecord,
    PullRequestDetailRecord,
    PullRequestFileRecord,
    PullRequestRecord,
    PullRequestReviewRecord,
    RepositoryRecord,
    TimelineEventRecord,
)
from app.models.entities import PersistedIssue, PersistedPullRequest, PersistedRepository
from app.schemas.common import ProviderInfo
from app.schemas.issue import Issue, IssueState
from app.schemas.pull_request import (
    Check,
    PullRequest,
    PullRequestDetail,
    PullRequestFile,
    PullRequestReview,
    PullRequestState,
    ReviewDecision,
    TimelineEvent,
)
from app.schemas.repository import Repository
from app.services import sync_service
from app.services.merge_rules import aggregate_checks_state, evaluate_merge_eligibility


def provider_info(provider: Provider) -> ProviderInfo:
    """Description du fournisseur pour les réponses d'API."""
    return ProviderInfo(
        name=provider.name,
        is_demo=provider.is_demo,
        requires_token=provider.requires_token,
    )


def _model_list_codec(model: type[BaseModel]) -> Codec:
    """Codec des listes de records Pydantic pour le backend Redis."""

    def encode(value: list[BaseModel]) -> str:
        return json.dumps([item.model_dump(mode="json") for item in value])

    def decode(raw: str) -> list[BaseModel]:
        return [model.model_validate(item) for item in json.loads(raw)]

    return encode, decode


def _model_codec(model: type[BaseModel]) -> Codec:
    """Codec d'un record Pydantic unique pour le backend Redis."""

    def encode(value: BaseModel) -> str:
        return value.model_dump_json()

    def decode(raw: str) -> BaseModel:
        return model.model_validate_json(raw)

    return encode, decode


def _combined_codec() -> Codec:
    """Codec du tuple ``(dépôts, pull requests)`` pour le backend Redis."""
    repository_codec = _model_list_codec(RepositoryRecord)
    pull_request_codec = _model_list_codec(PullRequestRecord)

    def encode(value: tuple[list[RepositoryRecord], list[PullRequestRecord]]) -> str:
        repositories, pull_requests = value
        return json.dumps(
            {
                "repositories": repository_codec[0](repositories),
                "pull_requests": pull_request_codec[0](pull_requests),
            }
        )

    def decode(raw: str) -> tuple[list[RepositoryRecord], list[PullRequestRecord]]:
        payload = json.loads(raw)
        return (
            repository_codec[1](payload["repositories"]),
            pull_request_codec[1](payload["pull_requests"]),
        )

    return encode, decode


def repository_to_schema(repository: RepositoryRecord, *, is_demo: bool) -> Repository:
    """Convertit un dépôt du fournisseur en schéma d'API."""
    return Repository(
        id=repository.id,
        owner=repository.owner,
        name=repository.name,
        full_name=repository.full_name,
        default_branch=repository.default_branch,
        private=repository.private,
        open_issues_count=repository.open_issues_count,
        open_pull_requests_count=repository.open_pull_requests_count,
        last_updated=repository.updated_at,
        html_url=repository.html_url,
        is_demo=is_demo,
    )


def pull_request_to_schema(
    pr: PullRequestRecord, *, is_demo: bool, locale: str = DEFAULT_LOCALE
) -> PullRequest:
    """Convertit une pull request du fournisseur en schéma d'API.

    Le calcul de l'état agrégé des checks et de l'éligibilité est effectué
    par les règles métier (`app.services.merge_rules`).
    """
    return PullRequest(
        id=pr.id,
        number=pr.number,
        repository_full_name=pr.repository_full_name,
        title=pr.title,
        author=pr.author,
        source_branch=pr.source_branch,
        target_branch=pr.target_branch,
        state=pr.state,
        is_draft=pr.is_draft,
        checks=[Check.model_validate(check.model_dump()) for check in pr.checks],
        checks_state=aggregate_checks_state(pr.checks),
        review_decision=pr.review_decision,
        mergeable=pr.mergeable,
        changed_files=pr.changed_files,
        additions=pr.additions,
        deletions=pr.deletions,
        merge_eligibility=evaluate_merge_eligibility(pr, locale=locale),
        created_at=pr.created_at,
        updated_at=pr.updated_at,
        html_url=pr.html_url,
        is_demo=is_demo,
    )


# État des synchronisations en arrière-plan (évite les doublons).
_SYNCING: set[str] = set()
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()
_LAST_ATTEMPT: dict[str, datetime] = {}


def _is_stale(rows: list, interval_seconds: int) -> bool:
    if not rows:
        return True
    latest = max((row.synced_at for row in rows), default=None)
    if latest is None:
        return True
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=UTC)
    return datetime.now(UTC) - latest > timedelta(seconds=interval_seconds)


async def _background_sync(kind: str, provider: Provider) -> None:
    key = f"{provider.name}:{kind}"
    if key in _SYNCING:
        return
    _SYNCING.add(key)
    try:
        session = get_session_factory()()
        try:
            if kind == "repositories":
                await sync_service.sync_repositories(session, provider)
            elif kind == "pull_requests":
                await sync_service.sync_pull_requests(session, provider)
            elif kind == "issues":
                await sync_service.sync_issues(session, provider)
        finally:
            session.close()
    except Exception:
        from app.core.logging import get_logger

        get_logger(__name__).exception("Échec de la synchronisation en arrière-plan (%s).", kind)
    finally:
        _SYNCING.discard(key)
        _LAST_ATTEMPT[key] = datetime.now(UTC)


def _schedule_background(kind: str, provider: Provider, interval_seconds: int) -> None:
    key = f"{provider.name}:{kind}"
    if key in _SYNCING:
        return
    last = _LAST_ATTEMPT.get(key)
    if last is not None and datetime.now(UTC) - last < timedelta(seconds=interval_seconds):
        return
    _LAST_ATTEMPT[key] = datetime.now(UTC)
    task = asyncio.create_task(_background_sync(kind, provider))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def get_repositories(
    provider: Provider, db: Session, *, refresh: bool = False
) -> list[Repository]:
    """Dépôts disponibles en base (lecture DB)."""
    if refresh:
        await sync_service.sync_repositories(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:repositories"] = datetime.now(UTC)

    rows = db.scalars(
        select(PersistedRepository).where(PersistedRepository.data_source == provider.name)
    ).all()
    if not rows:
        await sync_service.sync_repositories(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:repositories"] = datetime.now(UTC)
        rows = db.scalars(
            select(PersistedRepository).where(PersistedRepository.data_source == provider.name)
        ).all()
    else:
        settings = get_settings()
        if _is_stale(rows, settings.repository_sync_interval_seconds):
            _schedule_background(
                "repositories", provider, settings.repository_sync_interval_seconds
            )

    records = [_repository_row_to_record(row) for row in rows]
    return [repository_to_schema(record, is_demo=provider.is_demo) for record in records]


async def get_pull_requests(
    provider: Provider,
    db: Session,
    repository_full_name: str | None = None,
    *,
    search: str | None = None,
    refresh: bool = False,
    locale: str = DEFAULT_LOCALE,
) -> list[PullRequest]:
    """Pull requests disponibles en base (lecture DB)."""
    if refresh:
        if repository_full_name:
            await sync_service.sync_pull_requests(db, provider, repository_full_name)
        else:
            await sync_service.sync_all(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:pull_requests"] = datetime.now(UTC)

    data_source = provider.name
    rows = db.scalars(
        select(PersistedPullRequest).where(PersistedPullRequest.data_source == data_source)
    ).all()
    if not rows:
        if repository_full_name:
            await sync_service.sync_pull_requests(db, provider, repository_full_name)
        else:
            await sync_service.sync_all(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:pull_requests"] = datetime.now(UTC)
        rows = db.scalars(
            select(PersistedPullRequest).where(PersistedPullRequest.data_source == data_source)
        ).all()
    else:
        settings = get_settings()
        if _is_stale(rows, settings.data_sync_interval_seconds):
            _schedule_background("pull_requests", provider, settings.data_sync_interval_seconds)
    result: list[PullRequest] = []
    for row in rows:
        record = _pr_row_to_record(row)
        if repository_full_name is not None and record.repository_full_name != repository_full_name:
            continue
        if not matches_query(
            record.title,
            record.author,
            record.number,
            record.repository_full_name,
            record.source_branch,
            record.target_branch,
            query=search,
        ):
            continue
        result.append(pull_request_to_schema(record, is_demo=provider.is_demo, locale=locale))
    return result


def pull_request_detail_to_schema(
    pr: PullRequestDetailRecord, *, is_demo: bool, locale: str = DEFAULT_LOCALE
) -> PullRequestDetail:
    """Convertit une pull request détaillée du fournisseur en schéma d'API."""
    base = pull_request_to_schema(pr, is_demo=is_demo, locale=locale)
    return PullRequestDetail(
        **base.model_dump(),
        body=pr.body,
        files=[PullRequestFile.model_validate(item.model_dump()) for item in pr.files],
        reviews=[PullRequestReview.model_validate(item.model_dump()) for item in pr.reviews],
        timeline=[TimelineEvent.model_validate(item.model_dump()) for item in pr.timeline],
    )


async def get_pull_request(
    provider: Provider,
    db: Session,
    repository_full_name: str,
    number: int,
    *,
    refresh: bool = False,
    locale: str = DEFAULT_LOCALE,
) -> PullRequestDetail:
    """Fiche détaillée d'une pull request (lecture DB)."""
    if refresh:
        await sync_service.sync_pull_requests(db, provider, repository_full_name)

    row = db.scalar(
        select(PersistedPullRequest).where(
            PersistedPullRequest.data_source == provider.name,
            PersistedPullRequest.repository_full_name == repository_full_name,
            PersistedPullRequest.number == number,
        )
    )
    if row is None:
        await sync_service.sync_pull_requests(db, provider, repository_full_name)
        row = db.scalar(
            select(PersistedPullRequest).where(
                PersistedPullRequest.data_source == provider.name,
                PersistedPullRequest.repository_full_name == repository_full_name,
                PersistedPullRequest.number == number,
            )
        )
    if row is None:
        raise NotFoundError(
            "Pull request introuvable.",
            code="pull_request_not_found",
            params={"number": number, "repository_full_name": repository_full_name},
        )
    record = _pr_row_to_detail_record(row)
    settings = get_settings()
    if _is_stale([row], settings.data_sync_interval_seconds):
        _schedule_background("pull_requests", provider, settings.data_sync_interval_seconds)
    return pull_request_detail_to_schema(record, is_demo=provider.is_demo, locale=locale)


def issue_to_schema(issue: IssueRecord, *, is_demo: bool) -> Issue:
    """Convertit une issue du fournisseur en schéma d'API."""
    return Issue(
        id=issue.id,
        number=issue.number,
        repository_full_name=issue.repository_full_name,
        title=issue.title,
        author=issue.author,
        state=issue.state,
        is_pull_request=issue.is_pull_request,
        body=issue.body,
        labels=list(issue.labels),
        assignees=list(issue.assignees),
        milestone=issue.milestone,
        created_at=issue.created_at,
        updated_at=issue.updated_at,
        html_url=issue.html_url,
        is_demo=is_demo,
    )


def _pr_row_to_record(row: PersistedPullRequest) -> PullRequestRecord:
    """Reconstruit un ``PullRequestRecord`` depuis une ligne DB."""
    checks = [CheckRecord.model_validate(item) for item in json.loads(row.checks_json or "[]")]
    return PullRequestRecord(
        id=row.github_id,
        number=row.number,
        repository_full_name=row.repository_full_name,
        title=row.title,
        author=row.author,
        source_branch=row.source_branch,
        target_branch=row.target_branch,
        state=PullRequestState(row.state),
        is_draft=row.is_draft,
        mergeable=row.mergeable,
        changed_files=row.changed_files,
        additions=row.additions,
        deletions=row.deletions,
        review_decision=ReviewDecision(row.review_decision),
        checks=checks,
        created_at=row.created_at,
        updated_at=row.updated_at,
        html_url=row.html_url,
    )


def _pr_row_to_detail_record(row: PersistedPullRequest) -> PullRequestDetailRecord:
    """Reconstruit un ``PullRequestDetailRecord`` depuis une ligne DB."""
    base = _pr_row_to_record(row)
    return PullRequestDetailRecord(
        **base.model_dump(),
        body=row.body,
        files=[
            PullRequestFileRecord.model_validate(item)
            for item in json.loads(row.files_json or "[]")
        ],
        reviews=[
            PullRequestReviewRecord.model_validate(item)
            for item in json.loads(row.reviews_json or "[]")
        ],
        timeline=[
            TimelineEventRecord.model_validate(item)
            for item in json.loads(row.timeline_json or "[]")
        ],
    )


def _issue_row_to_record(row: PersistedIssue) -> IssueRecord:
    """Reconstruit un ``IssueRecord`` depuis une ligne DB."""
    return IssueRecord(
        id=row.github_id,
        number=row.number,
        repository_full_name=row.repository_full_name,
        title=row.title,
        author=row.author,
        state=IssueState(row.state),
        is_pull_request=row.is_pull_request,
        body=row.body,
        labels=list(json.loads(row.labels_json or "[]")),
        assignees=list(json.loads(row.assignees_json or "[]")),
        milestone=row.milestone,
        created_at=row.created_at,
        updated_at=row.updated_at,
        html_url=row.html_url,
    )


def _repository_row_to_record(row: PersistedRepository) -> RepositoryRecord:
    """Reconstruit un ``RepositoryRecord`` depuis une ligne DB."""
    return RepositoryRecord(
        id=row.github_id,
        owner=row.owner,
        name=row.name,
        full_name=row.full_name,
        default_branch=row.default_branch,
        private=row.private,
        archived=row.archived,
        open_issues_count=row.open_issues_count,
        open_pull_requests_count=row.open_pull_requests_count,
        updated_at=row.updated_at,
        html_url=row.html_url,
    )


def matches_query(*values: object, query: str | None) -> bool:
    """Filtre texte insensible à la casse et aux accents.

    Appliqué après la mise en cache : le cache conserve toujours la liste
    complète du fournisseur.
    """
    normalized = _normalize(query or "")
    if not normalized:
        return True
    haystack = _normalize(" ".join(str(value) for value in values if value is not None))
    return normalized in haystack


def _normalize(value: str) -> str:
    """Normalise pour la recherche : casse et accents neutralisés."""
    decomposed = unicodedata.normalize("NFD", value.strip().lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


async def get_issues(
    provider: Provider,
    db: Session,
    repository_full_name: str | None = None,
    state: str | None = None,
    *,
    search: str | None = None,
    refresh: bool = False,
) -> list[Issue]:
    """Issues disponibles en base (lecture DB)."""
    if refresh:
        if repository_full_name:
            await sync_service.sync_issues(db, provider, repository_full_name, state="all")
        else:
            await sync_service.sync_all(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:issues"] = datetime.now(UTC)

    data_source = provider.name
    rows = db.scalars(select(PersistedIssue).where(PersistedIssue.data_source == data_source)).all()
    if not rows:
        if repository_full_name:
            await sync_service.sync_issues(db, provider, repository_full_name, state="all")
        else:
            await sync_service.sync_all(db, provider)
        _LAST_ATTEMPT[f"{provider.name}:issues"] = datetime.now(UTC)
        rows = db.scalars(
            select(PersistedIssue).where(PersistedIssue.data_source == data_source)
        ).all()
    else:
        settings = get_settings()
        if _is_stale(rows, settings.data_sync_interval_seconds):
            _schedule_background("issues", provider, settings.data_sync_interval_seconds)
    result: list[Issue] = []
    for row in rows:
        record = _issue_row_to_record(row)
        if repository_full_name is not None and record.repository_full_name != repository_full_name:
            continue
        if state not in (None, "all") and record.state.value != state:
            continue
        if not matches_query(
            record.title,
            record.author,
            record.number,
            record.repository_full_name,
            *record.labels,
            *record.assignees,
            record.milestone,
            query=search,
        ):
            continue
        result.append(issue_to_schema(record, is_demo=provider.is_demo))
    return result


async def get_combined_data(
    provider: Provider, db: Session | None = None, *, refresh: bool = False
) -> tuple[list[RepositoryRecord], list[PullRequestRecord]]:
    """Récupère dépôts et pull requests depuis la base (lecture DB)."""
    own_session = db is None
    session = get_session_factory()() if own_session else db
    assert session is not None
    try:
        if refresh:
            await sync_service.sync_all(session, provider)

        repo_rows = session.scalars(
            select(PersistedRepository).where(PersistedRepository.data_source == provider.name)
        ).all()
        pr_rows = session.scalars(
            select(PersistedPullRequest).where(PersistedPullRequest.data_source == provider.name)
        ).all()
        if not repo_rows or not pr_rows:
            await sync_service.sync_all(session, provider)
            repo_rows = session.scalars(
                select(PersistedRepository).where(PersistedRepository.data_source == provider.name)
            ).all()
            pr_rows = session.scalars(
                select(PersistedPullRequest).where(
                    PersistedPullRequest.data_source == provider.name
                )
            ).all()

        repositories = [_repository_row_to_record(row) for row in repo_rows]
        pull_requests = [_pr_row_to_record(row) for row in pr_rows]
        return repositories, pull_requests
    finally:
        if own_session:
            session.close()
