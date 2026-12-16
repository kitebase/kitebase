# Kitebase Inspector

The developer's view of a running Kitebase application: its tables and where
each column is written, plugin by plugin and line by line; the types a column
inherits from; the vocabulary of the YAML with the meaning of each key; the
endpoints with their docstrings; what `kitebase check` reports.

```bash
cd my-app
kitebase inspector              # http://localhost:8400, compiles the page when needed
kitebase inspector --port 8410
kitebase inspector build        # compile the page now
kitebase inspector dev          # work on the inspector itself: Vite on 5190, /api to the server
```

The server is `kitebase/inspector.py`, standard library only, listening on
127.0.0.1; the answers come from `kitebase/introspect.py`, on the application
as it runs. When the plugins' files change the page says so, and composes the
application again on request.

Each plugin has the colour of whose it is: the project, another repository, the
core. "Only what the project writes" leaves in what the project adds or extends.

A file opens in the editor chosen on the page: VS Code at first, VSCodium, Cursor,
Windsurf, Zed, PyCharm, IntelliJ IDEA, any other by its link
(`myeditor://open?file={file}&line={line}`), or the path and the line copied. The
choice is yours and not of the project: it is kept in
`~/.config/kitebase/inspector.yaml` (`%APPDATA%\kitebase` on Windows), for every
project or for one. The link works where the editor registered it with the system,
which its installer does; only VS Code on Linux has been tried.

This directory is the page: Svelte 5 and Vite, no SvelteKit and no
`@kitebase/ui` (the inspector has to work when the descriptors are broken).
It compiles into `kitebase/inspector_ui/`, which git ignores. Compiling needs
Node.js and pnpm, once per workstation.
