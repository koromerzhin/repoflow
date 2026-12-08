"""Routes des pull requests."""

from __future__ import annotations

from fastapi import APIRouter, Path, Query, Request

from app.api.deps import DbDep, ProviderDep
from app.core.i18n import get_locale
from app.schemas.pull_request import PullRequestDetail, PullRequestListResponse
from app.services.data_service import get_pull_request, get_pull_requests

router = APIRouter()


@router.get(
    "/pull-requests",
    response_model=PullRequestListResponse,
    tags=["pull-requests"],
)
async def pull_requests(
    request: Request,
    provider: ProviderDep,
    db: DbDep,
    repository: str | None = Query(default=None, description="Filtre par dépôt (owner/name)."),
    search: str | None = Query(
        default=None,
        max_length=200,
        description="Recherche texte (titre, auteur, numéro, dépôt, branches).",
    ),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(
        default=0,
        ge=0,
        description="Décalage dans la liste complète (début de page).",
    ),
    refresh: bool = Query(default=False, description="Ignore le cache et recharge les données."),
) -> PullRequestListResponse:
    """Liste des pull requests et de leurs checks CI."""
    items = await get_pull_requests(
        provider,
        db,
        repository_full_name=repository,
        search=search,
        refresh=refresh,
        locale=get_locale(request),
    )
    page = items[offset : offset + limit]
    next_cursor = offset + len(page) if offset + len(page) < len(items) else None
    return PullRequestListResponse(
        items=page, total=len(items), data_source=provider.name, next_cursor=next_cursor
    )


@router.get(
    "/pull-requests/{number}",
    response_model=PullRequestDetail,
    tags=["pull-requests"],
)
async def pull_request_detail(
    request: Request,
    provider: ProviderDep,
    db: DbDep,
    number: int = Path(ge=1, description="Numéro de la pull request."),
    repository: str = Query(description="Dépôt de la pull request (owner/name)."),
    refresh: bool = Query(default=False, description="Ignore le cache et recharge les données."),
) -> PullRequestDetail:
    """Fiche détaillée d'une pull request : fichiers, revues et chronologie."""
    return await get_pull_request(
        provider,
        db,
        repository_full_name=repository,
        number=number,
        refresh=refresh,
        locale=get_locale(request),
    )
