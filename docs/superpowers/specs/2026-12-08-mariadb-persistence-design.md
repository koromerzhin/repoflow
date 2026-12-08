# Design : persistance MariaDB des pull requests et issues (RepoFlow)

Date : 2026-12-08
Branche : `feature/mariadb-persistence`

## Intention

Limiter les appels à l'API GitHub en persistant l'intégralité des pull
requests et issues (et leur détail) dans MariaDB. Le front lit exclusivement
depuis la base de données ; GitHub n'est plus interrogé qu'au moment de la
synchronisation (worker périodique ou `?refresh=true`).

## Décisions retenues (questions)

1. Branche créée depuis `develop` après commit des modifications en cours.
2. Périmètre persisté : PR (liste + détail complet) + issues + checks.
3. États : tous (`state=all` côté GitHub), y compris fermées/fusionnées.
4. Synchronisation : worker périodique + `?refresh=true` ciblé ; pas de webhooks.
5. Mode démo : même chemin que GitHub (DB source de lecture, sync depuis le
   fournisseur, seed au premier démarrage).
6. Filtrage/pagination : en SQL (WHERE/LIMIT/OFFSET), comme l'API actuelle.
7. Schéma : une table par entité principale, sous-objets en colonnes JSON.
8. Driver : `pymysql` (optionnel `pip install -e ".[mariadb]"`).
9. Identité : upsert par `(repository_full_name, number)` ; suppression
   uniquement des enregistrements dont le dépôt n'est plus accessible.

## Approches considérées

- **A (retenue)** : DB source de lecture + sync périodique/on-demand, schéma
  JSON, upsert. Minimise les appels GitHub et garde l'API actuelle.
- **B** : conserver le cache TTL et ajouter une DB comme cache secondaire.
  Rejeté : double source de vérité, complexité.
- **C** : webhooks temps réel. Rejeté pour l'instant : infra et secret
  supplémentaires, pas nécessaire pour limiter les appels.

## Modèles de données

Nouvelles tables (SQLAlchemy + Alembic) :

`pull_requests`
- `id` (PK), `data_source` (string, index), `repository_full_name` (index),
  `number` (index), `github_id` (string), `title`, `author`, `source_branch`,
  `target_branch`, `state`, `is_draft`, `mergeable`, `changed_files`,
  `additions`, `deletions`, `review_decision`, `checks_state`,
  `checks_json` (Text), `body`, `files_json`, `reviews_json`,
  `timeline_json`, `created_at`, `updated_at`, `html_url`, `synced_at`,
  `created_at_db`/`updated_at_db` via TimestampMixin.
- Contrainte unique `(data_source, repository_full_name, number)`.

`issues`
- `id` (PK), `data_source` (index), `repository_full_name` (index),
  `number` (index), `github_id`, `title`, `author`, `state`,
  `is_pull_request`, `body`, `labels_json`, `assignees_json`, `milestone`,
  `created_at`, `updated_at`, `html_url`, `synced_at`, + TimestampMixin.
- Contrainte unique `(data_source, repository_full_name, number)`.

Les colonnes JSON sont stockées en Text (JSON sérialisé) pour la portabilité
SQLite/MariaDB. Les champs scalaires permettent le filtrage SQL.

## Synchronisation

Nouveau service `app/services/sync_service.py` :

- `sync_pull_requests(session, provider, repository_full_name=None)` :
  liste les PR (`state=all`), récupère le détail de chacune, upsert.
- `sync_issues(session, provider, repository_full_name=None, state="all")` :
  liste et upsert.
- `sync_all(session, provider)` : pour chaque dépôt non archivé renvoyé par
  `provider.list_repositories()`, synchronise PR et issues ; supprime les
  enregistrements dont le dépôt n'est plus présent.

Appelé par le worker (`run_once`) après l'analyse, et par les routes avec
`?refresh=true` (sync ciblée puis lecture DB).

Pour GitHub, `list_pull_requests` doit être étendu pour accepter un état
(`state="all"` par défaut dans la sync) — ou appeler l'API avec
`state=all`. Le fournisseur démo renvoie déjà tous les états.

## Lecture (data_service)

`get_repositories` reste provider (référentiel), inchangé.

`get_pull_requests`, `get_pull_request`, `get_issues` lisent depuis la DB
filtrée par `data_source = provider.name`, avec filtres SQL (dépôt, recherche
texte) et pagination offset/limit. Les schémas API existants sont reconstruits
depuis les lignes DB. `merge_eligibility` est recalculé à la lecture (règles
métier inchangées) ou stocké ? Recalculé à la lecture pour rester à jour.

`is_demo` dérivé de `data_source == "demo"`.

## Modifications provider

- `Provider.list_pull_requests` : ajouter paramètre optionnel
  `state: str | None = None` (GitHub : `state` passé à l'API ; démo filtre).
  Sync utilise `state="all"`.

## Driver et config

- Ajout dépendance optionnelle `mariadb = ["pymysql>=1.1"]`.
- `create_engine_from_url` gère déjà les URL non-SQLite avec pool ; pymysql
  fonctionne sans modification.
- Documentation : `REPOFLOW_DATABASE_URL=mysql+pymysql://...`.

## Migrations

Nouvelle migration Alembic autogénérée pour `pull_requests` et `issues`,
testée `upgrade head` / `downgrade base` (SQLite en CI).

## Tests

- Tests unitaires du sync (upsert, nettoyage).
- Tests data_service lecture DB (fixtures seed).
- Couverture maintenue ≥ 90 % backend.

## Non-objectifs

- Pas de webhooks temps réel.
- Pas de normalisation des sous-objets en tables séparées.
- Pas de changement du front (il consomme déjà l'API).
