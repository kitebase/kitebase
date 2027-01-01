# Kitebase

Management applications declared in YAML, and composed from plugins.

Anyone who has written software for a business has described the same field five times:
in the table, in the model, in the endpoint, in the form, in the list. With **Kitebase**
you say it once, and your time goes where the application is different from all the
others: the rules of the business, in Python, and the few screens that deserve to be
made by hand.

**Pre-beta**: the first application has been in production since November 2026, and
others are being built on it to go there.

## What it looks like

A plugin declares a table. The types say what a column *is*, not only how it is stored:

```yaml
# customers/model.yaml
tables:
  Customer:
    columns:
      - { name: id, type: ID }
      - { name: name, type: Description }
      - { name: credit_limit, type: Money }
```

Another plugin, which knows the first but does not touch its files, adds to it:

```yaml
# garage/model.yaml
tables:
  Customer:
    columns:
      - { name: plate, type: UpperCode, label: Number plate, $after: name }
```

Kitebase merges the two and writes the SQLAlchemy models, as a source file you can open,
read and step through:

```python
class Customer(Base):
    __tablename__ = 'customer'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    plate: Mapped[str] = mapped_column(CaseString(length=32, case='upper'), index=True, nullable=True)
    credit_limit: Mapped[Decimal] = mapped_column(Numeric(precision=15, scale=2), nullable=True)
```

The table has its API, its list and its form already, with the number plate in both.
Pages, menus, roles and help compose in the same way. Below, the list belongs to the
plugin of the partners; the *Docs* column, the activities and the documents come from
others:

![The list of partners, with the activities of the selected one](docs/images/partners.png)

## Working in it

Pages open one on top of the other. You are writing an opportunity and the customer is
not there: you open the customers, add the new one, pick it, and you are back where you
were, with what you had already written.

![A customer created on the way, without leaving the opportunity](docs/images/pages.gif)

The same rows can be a table, cards or a board:

![The board of the opportunities](docs/images/board.png)

## What is already there

Plugins are made to be shared, and the
[shared ones](https://github.com/kitebase/kitebase-commons) cover a good part of what an
office needs. You take what you want:

- **partners, products, tax codes**, the base of a management application;
- **CRM, projects and hours, activities** on any record;
- **a document archive**, which also works on its own;
- **roles and permissions**, down to the single row and column;
- **printing, mail, settings**, and edits by two people that do not overwrite each other;
- **a site** over the same data, public or behind a login.

Kitebase runs as an application of its own, or as the admin inside an existing Flask or
FastAPI one.

## Seeing inside

What is declared in many places has to be readable in one. `kitebase inspector` opens, in
the browser, the application as it is once its plugins are composed:

![A column in the inspector: what it is, who wrote it, the types it comes from](docs/images/inspector.png)

Take a column: here is what it ended up being, the plugin, the file and the line that
wrote it, and the chain of types it inherits from, one click from your editor. It is the
same for every page, view, menu entry and role. You can look at a page as a given role
receives it, with what that role may not see already taken out, read what each key of the
YAML means and where it is used, and go through the endpoints with their documentation.

The mistakes are there too, with their place: they are the ones `kitebase check` reports
from the command line. The inspector only reads, and never touches the database.

## Where it stands

The mechanisms are in place and in use. Until the beta a minor version may ask you to
change something, and the [CHANGELOG](CHANGELOG.md) says what. From the beta on, a name
that changes will keep working for one more minor version.

Not there yet: sales documents and accounting, which are in the works, a state machine
with declared transitions, multi-tenancy, an audit trail, calendar and gantt views, a
queue for long work. `db-sync` aligns the database without
dropping anything on its own, but a renamed column is yours to move. The interface is
made for working, with lists and forms: a product that lives by its own screens would
throw most of it away.

Kitebase is written by one developer, who has been making business software since the
MS-DOS and dBASE days. There is no community yet.

## Try it

The demo puts the shared plugins together. With git, [uv](https://docs.astral.sh/uv/),
Node 22.17 and pnpm:

```bash
mkdir kitebase && cd kitebase
git clone https://github.com/kitebase/kitebase          server
git clone https://github.com/kitebase/kitebase-ui       client
git clone https://github.com/kitebase/kitebase-commons  commons
git clone https://github.com/claudiodriussi/andrep      andrep    # prints the reports

(cd client && pnpm install)
cd commons/demo && uv sync
uv run kitebase dev          # http://localhost:5301, admin / admin
```

Then [Getting Started](docs/GETTING_STARTED.md) walks from here to an application of your
own.

## More

- [WINDOWS](docs/WINDOWS.md): the same road on Windows, with every command it takes.
- [PLUGIN_MODEL](docs/PLUGIN_MODEL.md): what a plugin can declare, and how the merge works.
- [APPLICATION](docs/APPLICATION.md): the files of an application, its commands, its servers.
- [PATTERNS](docs/PATTERNS.md): recurring requests, and the form kitebase answers them with.
- [kitebase-ui](https://github.com/kitebase/kitebase-ui), the client in Svelte 5, and
  [kitebase-commons](https://github.com/kitebase/kitebase-commons), the shared plugins.

The name: the library is the base that holds the string, and each application is a kite,
free to fly its own way while staying tied to it.

MIT, see [LICENSE](LICENSE).
