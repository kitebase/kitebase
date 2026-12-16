# Kitebase

Anyone who has written software for a business has described the same field five
times: in the table, in the model, in the endpoint, in the form, in the list. Then
the customer asks for another one, and the five have to agree again. Most of that
work is not the application. It is what stands before it.

With **Kitebase** you say it once, in YAML: what the tables are, and what their
columns mean. From there it makes the SQLAlchemy models, the API, and an interface
with a list and a form for every table, which works before you have written a page.
Your time goes where the application is different from all the others: the rules of
the business, in Python, and the few screens that deserve to be made by hand.

Nothing of what is generated is a cage. An application is a set of plugins laid one
over the other, and each can add to what is below it, or change it, without touching
its files: a column on someone else's table, a tab in someone else's form. It is the
idea of systems such as Odoo, Drupal and WordPress, in a library you can read.

The name says the same thing: the library is the base that holds the string, and each
application is a kite, free to fly its own way while staying tied to it.

## What you can make with it

- **A management application**: customers, orders, projects, whatever an office keeps
  track of, with its users, its roles and its printed documents.
- **The admin of something that exists**, inside a Flask or a FastAPI application that has
  its own pages and needs somewhere to look after its data.
- **A site over the same data**, public or for who logs in, or exported as static files:
  the [website](https://github.com/kitebase/kitebase-commons/blob/main/plugins/website/README.md)
  plugin, which has a
  [tutorial](https://github.com/kitebase/kitebase-commons/blob/main/plugins/website/TUTORIAL.md)
  of its own.

You do not start from the bare library. The
[shared plugins](https://github.com/kitebase/kitebase-commons) bring partners, products,
documents, mail, printing, a CRM, and you take the ones you want.

## When it is not for you

The interface is the one a management application needs, lists and forms that are quick
to work in: for a product whose screens are its reason to exist, the part that kitebase
gives you is the part you would throw away. And it is young: what is there is in use,
what is missing is said below.

## Status

Version 0.x, under active development: APIs may still change. The first real
application built on it has been in production since November 2026.

Built and in use: model generation and `db-sync`, the plugin merge, lists and
forms with their child collections, cards and boards, the querybuilder, roles
and permissions with record rules, translated help and manual, media files,
export, the `check` diagnostics and the inspector.

Not built yet: a state machine with declared transitions, multi-tenancy, an
audit trail, calendar and gantt views.

## Try it

With [uv](https://docs.astral.sh/uv/), and nothing cloned:

```bash
uvx --from "kitebase @ git+https://github.com/kitebase/kitebase" kitebase new hello
cd hello
uv sync
uv run kitebase db-sync      # create the database from the YAML schema
uv run server_flask.py       # the API on http://localhost:8300, admin/admin
```

The admin client, the shared plugins and a library you can edit need the
workstation: [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) walks the whole
road from an empty machine, and every step of it has been tried.

## The three repositories

| repository | on disk | what it is |
|---|---|---|
| [kitebase](https://github.com/kitebase/kitebase) | `server/` | the library: plugins, model generation, dispatcher, CLI |
| [kitebase-ui](https://github.com/kitebase/kitebase-ui) | `client/` | the client library and the generic shell (Svelte 5) |
| [kitebase-commons](https://github.com/kitebase/kitebase-commons) | `commons/` | shared plugins: a vocabulary of types, mixins, the party model |

## How it works

Schema and interface are declared, the server makes of them models and descriptors, and
one client draws what the descriptors say. Piece by piece:

- **Plugins.** An application is a list of plugin roots in `config.yaml`. Each
  plugin brings YAML (tables, pages, menus) and Python (endpoints, behaviours),
  and the plugins are merged in dependency order: a plugin extends another
  without editing it.
- **The schema.** Tables are declared in `model.yaml`, with types that say what
  a column is (`Money`, `UpperCode`), not only how it is stored. The models are
  generated from it, and `kitebase db-sync` aligns the database without ever
  dropping data.
- **The interface is data.** Pages, forms and menus are descriptors the server
  sends; every table has a list and a form before anyone writes one, and a page
  declared in YAML replaces or extends the generated one.
- **One dispatcher.** Everything except login goes through
  `POST /kitebase/endpoint/{op}`: the built-in CRUD and queries, and the
  operations a plugin declares with `@endpoint`.
- **The querybuilder.** A JSON query language the client can use to ask for
  joins, filters and aggregations, translated to SQLAlchemy on the server.
- **The client.** The shell is generic: it draws what the descriptors say, and
  compiles in the `.svelte` components the plugins bring. `kitebase dev` runs it
  against an application; `kitebase build-client` compiles it into the
  application, which then serves client and API from one origin.
- **Access.** The core calls a guard on every door to the data and derives the
  permissions from the schema; the `acl` plugin of kitebase-commons brings the
  roles, the record rules and the permissions on columns. Without it, every
  authenticated user can do everything.
- **The inspector.** `kitebase inspector` shows the application as it runs:
  where each column is written, plugin by plugin and line by line, the types,
  the meaning of every YAML key, the endpoints and what `check` reports.
- **Two frameworks.** The same routes on Flask and on FastAPI; an application
  installs the one it serves with, `kitebase[flask]` or `kitebase[fastapi]`.

## Working on kitebase itself

```bash
mkdir kitebase && cd kitebase
git clone https://github.com/kitebase/kitebase.git         server
git clone https://github.com/kitebase/kitebase-ui.git      client
git clone https://github.com/kitebase/kitebase-commons.git commons

cd server
uv sync --all-extras         # the library, editable, with the tests and both frameworks
uv run pytest
cd devtest
uv run kitebase dev          # the library's bench, with its client
```

GETTING_STARTED § 1 explains the layout, and § 5 how a workstation is verified.

## Documentation

- [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md): from an empty machine to an
  application with its client and the shared plugins.
- [docs/PLUGIN_MODEL.md](docs/PLUGIN_MODEL.md): how plugins declare the data
  model, the interface and the menu, and how the merge composes them.
- [docs/APPLICATION.md](docs/APPLICATION.md): the anatomy of an application,
  its bootstrap, entry points and servers.
- [docs/PATTERNS.md](docs/PATTERNS.md): recurring requests and the form kitebase
  answers them with: the problem, the form, an example, what to avoid.
- [CHANGELOG.md](CHANGELOG.md): one entry per release.

## License

MIT, see [LICENSE](LICENSE).
