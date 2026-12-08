# AGENTS.md — conventions de développement RepoFlow

## Commandes

### Backend (depuis `backend/`)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"            # PostgreSQL : pip install -e ".[dev,postgres]"
ruff check .                       # lint
ruff format --check .              # formatage (CI)
ruff format .                      # correction
pytest                             # tests + couverture (seuil 90 %)
pytest tests/test_x.py::test_y     # test ciblé
pytest -k "expr"                   # par mot-clé
uvicorn app.main:app --reload --port 8000
python -m app.worker               # worker one-shot/boucle
alembic revision --autogenerate -m "description"
alembic upgrade head
alembic downgrade base             # vérifier la réversibilité
```

### Frontend (depuis `frontend/`)

```bash
npm ci                             # ou npm install
npm run lint                       # ESLint
npm run lint:fix
npm run typecheck                  # tsc --noEmit (tsconfig.app.json)
npm test                           # Vitest
npm run test:watch
npm run test:coverage              # seuils : lignes 80 %, fonctions 70 %, énoncés 80 %, branches 65 %
npm run test:e2e                   # Playwright (fournisseur demo)
npm run build                      # tsc -b && vite build
npm run dev                        # port 5173, proxy /api -> VITE_PROXY_TARGET
```

E2E : installer le navigateur une fois avec `npx playwright install --with-deps chromium`
(port backend 8100, frontend 5183, SQLite `/tmp/repoflow-e2e.db`, provider demo).

### Déploiement (racine)

`taskfiles/` est un sous-module Git : `git submodule update --init --recursive`.

```bash
task exec            # stack lampy complète (swarm, réseaux, build, deploy)
task build-all       # images backend/frontend
task deploy          # déploiement
task ls              # services
task shell:backend    # shell conteneur backend
task shell:frontend   # shell conteneur frontend
```

Prérequis : Docker en mode Swarm, stack lampy, go-task. Python >= 3.11, Node >= 20.

## Architecture

- `backend/app/api/` : routes HTTP uniquement. `app/services/` : règles métier.
  `app/integrations/github/` : accès données via le contrat `Provider`.
  `app/schemas/` : Pydantic. `app/models/` : SQLAlchemy. `app/core/` : config, logs, erreurs.
- `frontend/src/types/api.ts` : types alignés sur les schémas Pydantic.
  `src/services/apiClient.ts` : client HTTP centralisé. `src/pages/` / `src/components/`.
- `taskfiles/` : sous-module (tâches Docker/task).

## Règles de code

- Backend : Python typé (`from __future__ import annotations`), Ruff source de vérité.
  Messages API localisés fr/en via `Accept-Language` (`app/core/i18n.py`).
- Frontend : TypeScript `strict`, imports `@/`, composants fonctionnels.
  Interface bilingue via `src/i18n/` (locales `fr` et `en`) — tout libellé passe
  par une clé de traduction, jamais de chaîne en dur.
- Réponses API typées par schémas Pydantic ; types TS dans `src/types/api.ts`.
- Données de démonstration identifiables (`is_demo: true`, `data_source: "demo"`).
- Dépôts archivés exclus des agrégations, mais restent accessibles individuellement.

## Quirks d'environnement

- Backend : settings préfixées `REPOFLOW_`, `env_file=".env"` relatif au CWD
  (lancer depuis `backend/`). Le `.env` racine sert à Docker/task.
- Tables auto-créées au démarrage si `REPOFLOW_AUTO_CREATE_TABLES=true` (défaut).
  La CI vérifie les migrations Alembic avec SQLite.
- Auth optionnelle : `REPOFLOW_API_TOKEN` protège `/api/v1/*` ; santé/métriques restent accessibles.
- Fournisseur `demo` (défaut) ou `github` ; GitHub App prioritaire sur le token ;
  transport GraphQL optionnel (`REPOFLOW_GITHUB_USE_GRAPHQL`).
- Cache/limiteur : backend `memory` ou `redis` ; repli automatique sur mémoire en cas de panne.
  Clés Redis préfixées `cache:` / `ratelimit:` (et non `repoflow:`).
- Worker désactivé par défaut ; fusion auto globalement désactivée ; arrêt d'urgence disponible.

## Tests

- Backend : les tests définissent les variables d'environnement **avant** l'import
  de l'app (voir `tests/conftest.py`). Un `DeprecationWarning` dans `app.*`
  fait échouer la suite (traité comme erreur).
- Couverture : backend >= 90 % ; frontend lignes 80 % / fonctions 70 % /
  énoncés 80 % / branches 65 %.
- Frontend : mocker `apiClient.ts`, ne jamais dépendre d'un vrai serveur.
- E2E Playwright : fournisseur demo, ports dédiés (voir ci-dessus).

## Sécurité — règles non négociables

- Jamais de secret dans le frontend, les logs ou les URL ; tokens GitHub côté serveur.
- Un check échoué, en cours ou inconnu n'est jamais un succès.
- Une PR en brouillon n'est jamais fusionnée automatiquement.
- Aucune fusion automatique par défaut (garde globale + règle).
- Aucun contournement administrateur des protections de branche.
- Toute action réelle sur GitHub exige une autorisation explicite.

## Migrations

Toute modification des modèles SQLAlchemy exige une migration Alembic
autogénérée et testée : `alembic revision --autogenerate`, puis
`alembic upgrade head` et `alembic downgrade base`.

## Vérification avant de terminer

- Backend : `ruff check . && ruff format --check . && pytest`
  (migrations si modèles modifiés).
- Frontend : `npm run lint && npm run typecheck && npm test && npm run test:coverage && npm run build`.

## Git

Branche de référence `develop` ; pull requests vers `develop`. CI verte obligatoire.