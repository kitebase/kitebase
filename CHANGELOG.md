# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.7.0] - 2026-12-17

Server and client carry this tag; the shared plugins (`kitebase-commons`) have
their first, and their 0.7.x goes with kitebase 0.7.x.

### Upgrading from 0.6.0
- **`kite.py`**: write it again from a fresh `kitebase new`. An application now
  starts with `declare()`, `generate()` and `open()`. Regenerate `model.py` too.
- **Python names**: `kitebase.db` is gone, its names live in `kitebase.app`,
  `model_base`, `schema` and `sqltypes`; `app.pm` and `app.cp` are `app.plugins`
  and `app.dispatcher`; the context is read from `kitebase.context`.
- **Refusals** answer with their HTTP status (403, 404, 409...), and an endpoint
  refuses by raising one of `kitebase.errors`.
- **`db` with method `get`** reads by id or the whole table: a filter is refused,
  use `query`. Expressions in a query may name only columns and listed functions.
- **`read_file`** is gone: files go through the media routes. In the table schema
  `search_pk` is `search_key`.
- **A plugin module that fails to import stops the start**: declare it `optional`
  if it depends on a plugin that may be missing.
- **SQLite enforces foreign keys**: a row pointing at nothing is refused when it is
  written again. `PRAGMA foreign_key_check` lists them.
- **Commons**: `Config` left `common`, replaced by the `settings` plugin, and
  `UserLog` left `users`. Their tables stay in the database, unread.
- **Client**: SvelteKit 3 and Vite 8, Node 22.17 or later. Date fields follow the
  language of the browser, as numbers and lists do.

### Core
- Access control on every data port: permissions derived from the schema, record
  rules, column groups. Media files with signed URLs and renditions.
- Table rules (`@on_write`), proposals and forms in phases; import from
  spreadsheets, export, duplicate, seeds, `db-copy`, hosted HTML pages.
- Help for users, as a guide and a manual; `kitebase inspector` for developers.

### Client
- Board and cards beside the table, prepared filters, export and print; editors
  for Markdown, files and sets; the guide in the application; theme and dark mode.

### Plugins
- New beside `common`, `users`, `partners`, `persons` and `reports`: `acl`,
  `settings`, `smtp`, `tags`, `tables`, `jobs`, `concurrency`, `products`, `taxes`,
  `activities`, `crm`, `projects`, `dms`, `website`, `blog`, and the smaller ones
  that join them.

## [0.6.0] - 2026-10-05

The first kitebase release: everything since 0.5.0, renamed. Server and client
(`kitebase-ui`) carry the same tag, and the tag names the pair tested together.

### Changed
- Renamed from coframe to kitebase: the package (`import kitebase`), the CLI,
  the default route prefix (`/kitebase/...`), the environment variables
  (`KITEBASE_*`) and the repositories (`github.com/kitebase/*`). Tags up to
  v0.5.0 are coframe releases.
- Installable from git: `pyproject.toml` at the repository root, extras
  `[flask]` and `[fastapi]`, neither framework the default; `uv.lock` tracked.
- The library logs and never installs a handler: the application decides what
  to listen to.
- Generated columns are nullable unless declared otherwise.

### Added
- **Plugins**: several plugin roots, each with an `include:` selection and its
  dependency closure; smart merge of lists (`$remove`, `$after`, `$before`,
  `$replace`) with golden tests of the merged tree; `$plugin` metadata.
- **UI descriptors**: `get_page` (pages generated from the schema, or written
  starting from them with `$auto`), `get_menu`, `get_type_schema`,
  `get_server_config`; collections and aggregates read and saved as one tree;
  `owned` rows; field attributes taken from the model.
- **Schema**: virtual columns and `effective_columns`, soft foreign keys,
  many-to-many and self-referencing relationships, junction tables, composite
  types, `case`, `secret`, `query_rank`, column validation with field errors,
  `timezone:` checked at startup, system defaults such as `$op_date`.
- **Queries**: `$and`, filtering through relationships, text search over the
  declared columns, date and time filters by precision, query behaviors
  (`add_query_behavior`) such as the commons' Archivable.
- **Database**: `db-check`, `db-sync` (never loses data without `--force`),
  `db-backup` while the server runs.
- **Hosting**: routes registered on an app or a Blueprint/APIRouter mounted by
  the host, one login shared with the host's session (`auth/token`,
  `host_session`), the built client served from `clientui/` where
  `client.role` says.
- **CLI**: `kitebase new`, `kitebase dev`, `kitebase build-client`, `check` with
  diagnostics and dumps; every other command is handed to the application's
  `kite.py`, including the commands the application adds.
- i18n of the server's messages, `MemorySet` for schema-aware data in memory,
  multi-tenancy groundwork, JWT renewal.

### Fixed
- The session context is restored even when there was none; a worker no longer
  returns to the pool with an identity.
- `read_file` is closed unless `allowed_dirs` names a directory.
- A filter that cannot be read is refused, not dropped; a paginated query has a
  total order.

## [0.5.0] - 2026-02-11
### Added
- FastAPI support: async endpoints next to the sync ones, with a dual-mode
  context that works under both Flask and FastAPI; a FastAPI server example in
  devtest.
- `read_file` endpoint.
- Authentication extended, with `update_context`.
### Changed
- Package restructured; `PluginsManager` merges lists through handlers.

## [0.4.0] - 2025-03-31
### Added
- Querybuilder from endpoint
- Authentication endpoint
- Utility functions
- Context information for database sessions
- Flask server to interact with Coframe
- Jupyter notebook for API testing

## [0.3.2] - 2025-03-28
### Added
- CRUD database endpoints
- Querybuilder integration
- Standalone querybuilder demo

## [0.3.0] - 2025-03-15
### Added
- Command processor support with endpoint decorators
- Centralized SQLAlchemy interaction

## [0.2.0] - 2025-03-07
### Added
- Many-to-many relationship support
- Multiple inheritance for model classes from plugin source code

## [0.1.1] - 2025-01-27
### Added
- Refactored YAML schema
- Rewritten parser according to YAML schema
- Cleaned up source with type annotations
- Rewritten source generator (missing m2m relationship and multiple inheritance)

## [0.1.0] - 2025-01-27
### Added
- First but incomplete model.py source generator
