# Windows

The road of [Getting Started](GETTING_STARTED.md) on Windows: from an empty folder to an
application of your own, then the two benches of the project, the demo of the shared
plugins and `devtest`.

Everything lives in one folder, `C:\develop` here. The tools come from their zip files:
nothing asks for an administrator, the Pythons already on the machine are neither used nor
touched, and to start over you delete the folder. What each step is for is told in Getting
Started; here are the commands, and what differs.

*Last revised: 2027-01-01. Walked on Windows 10 22H2, 64 bit.*

---

## 1. The folder

You need **git** ([git-scm.com](https://git-scm.com/download/win)) and PowerShell, the one
that comes with Windows. Everything below is typed there.

```powershell
$dev = 'C:\develop'
mkdir "$dev\tools" -Force
```

`$dev` belongs to the terminal that set it: **type the first line again in every new
terminal**. For another folder change it there, and keep the path short and without spaces.

PowerShell has to be allowed to run scripts, for your user only. `npm` and the virtual
environments are scripts:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## 2. uv and Node

Each download is checked before it is opened: both checks must answer `True`.

```powershell
cd "$dev\tools"
$zip = 'uv-x86_64-pc-windows-msvc.zip'
curl.exe -fLO "https://github.com/astral-sh/uv/releases/latest/download/$zip"
curl.exe -fLO "https://github.com/astral-sh/uv/releases/latest/download/$zip.sha256"
(Get-FileHash $zip).Hash -eq (-split (Get-Content "$zip.sha256" -Raw))[0]
Expand-Archive $zip -DestinationPath uv
```

Node is an LTS release, 22.17 or later; [nodejs.org](https://nodejs.org) names the current
one.

```powershell
$node = 'v26.15.1'
curl.exe -fLO "https://nodejs.org/dist/$node/node-$node-win-x64.zip"
curl.exe -fLO "https://nodejs.org/dist/$node/SHASUMS256.txt"
(Get-FileHash "node-$node-win-x64.zip").Hash -eq (-split (Select-String "node-$node-win-x64.zip" SHASUMS256.txt -SimpleMatch).Line)[0]
tar.exe -xf "node-$node-win-x64.zip"
Rename-Item "node-$node-win-x64" node
```

## 3. The environment

These variables keep what the tools download inside the folder, and make uv use only the
Pythons it installs itself. They are set for your user and for this terminal:

```powershell
$vars = [ordered]@{
  UV_PYTHON_INSTALL_DIR = "$dev\tools\uv-python"
  UV_CACHE_DIR          = "$dev\tools\uv-cache"
  UV_PYTHON_PREFERENCE  = 'only-managed'
  COREPACK_HOME         = "$dev\tools\corepack"
  NPM_CONFIG_PREFIX     = "$dev\tools\node"
  NPM_CONFIG_CACHE      = "$dev\tools\npm-cache"
}
foreach ($k in $vars.Keys) {
  [Environment]::SetEnvironmentVariable($k, $vars[$k], 'User')
  Set-Item "env:$k" $vars[$k]
}
```

```powershell
$add = "$dev\tools\uv;$dev\tools\node"
$path = [Environment]::GetEnvironmentVariable('Path', 'User')
if ("$path" -notlike "*$add*") {
  [Environment]::SetEnvironmentVariable('Path', "$add;$path", 'User')
}
$env:Path = "$add;$env:Path"
```

## 4. Python and pnpm

```powershell
uv python install 3.12 --no-bin --no-registry
npm install -g corepack
corepack enable pnpm
corepack install -g pnpm@10.27.0
```

```powershell
pnpm config set store-dir "$dev\tools\pnpm-store" --global
```

The version of pnpm is the one `client/package.json` names under `packageManager`. The two
options of the first line keep that Python to uv: nothing on the PATH, nothing in the
registry.

**What you should see**, in a new terminal: the two programs come from `tools`, and uv lists
one Python, its own.

```powershell
(Get-Command uv).Source
(Get-Command node).Source
pnpm --version
uv python list --only-installed
```

## 5. The repositories

```powershell
mkdir "$dev\kitebase" -Force
cd "$dev\kitebase"
git clone -c core.autocrlf=input https://github.com/kitebase/kitebase.git server
git clone -c core.autocrlf=input https://github.com/kitebase/kitebase-ui.git client
git clone -c core.autocrlf=input https://github.com/kitebase/kitebase-commons.git commons
git clone -c core.autocrlf=input https://github.com/claudiodriussi/andrep.git andrep
```

The fourth is the renderer of the printed reports, and only the demo of chapter 8 needs it.
`core.autocrlf=input` keeps the line endings of the repositories, in these checkouts only.

Clone on a disk of this machine, not on a folder shared with a Linux one: `.venv` and
`node_modules` hold files made for one system.

Then the environment of the workstation:

```powershell
uv venv --python 3.12
.venv\Scripts\activate
uv pip install -e "./server[dev]"
cd client
pnpm install
cd ..
kitebase --help
```

`pnpm install` may propose a newer pnpm and say that it ignored the build scripts of
`@parcel/watcher`: leave both as they are.

## 6. Your application

```powershell
mkdir "$dev\kitebase\apps" -Force
cd "$dev\kitebase\apps"
kitebase new myapp
cd myapp
deactivate
uv sync
uv run kitebase db-sync
```

The server and the client together, until Ctrl-C:

```powershell
uv run kitebase dev
```

Open <http://localhost:5300> and log in with `admin` / `admin`.

The client compiled, and served with the API on one port:

```powershell
uv run kitebase build-client
```

```powershell
uv run server_flask.py
```

Now it is <http://localhost:8300>.

## 7. The calls of Getting Started

Its chapters 2 and 4 call the API with `curl` from a Linux shell. In PowerShell, with the
server running, the token is:

```powershell
$api = 'http://localhost:8300/kitebase'
$login = Invoke-RestMethod "$api/auth/login" -Method Post -ContentType 'application/json' -Body '{"username":"admin","password":"admin"}'
$auth = @{ Authorization = "Bearer $($login.data.token)" }
```

and every other call carries it:

```powershell
Invoke-RestMethod "$api/endpoint/get_page" -Method Post -Headers $auth -ContentType 'application/json' -Body '{"id":"item_list"}' | ConvertTo-Json -Depth 20
```

## 8. The demo of the shared plugins

It has an environment of its own, and a site whose CSS is compiled apart:

```powershell
cd "$dev\kitebase\commons\demo"
uv sync
uv run kitebase db-sync
uv run kitebase run website-css
```

```powershell
uv run kitebase dev
```

The site is <http://localhost:8301>, the client <http://localhost:5301/admin>, with
`admin` / `admin`. The warnings about missing `secrets` concern the services it would call
outside: it runs without them.

The reports in PDF also want a browser of their own, once:
`uv run playwright install chromium`.

## 9. devtest, the bench of the library

It runs in the environment of `server`, which is not the one of the workstation: the web
frameworks are extras, and are installed once.

```powershell
cd "$dev\kitebase\server"
uv sync --extra dev
cd devtest
uv run kitebase run website-css
```

```powershell
uv run kitebase dev
```

The client is <http://localhost:5300>, the site <http://localhost:8300/site/>. The first
start fills the database with the sample data. Besides `admin`, there is a user for each
role: [devtest/README.md](../devtest/README.md) lists them.

## 10. The tests

```powershell
cd "$dev\kitebase\server"
uv run pytest
```

```powershell
cd "$dev\kitebase\client"
pnpm test
```

What you are looking for is no failures. Two kinds of test are skipped: those that want a
PostgreSQL server, and the one that makes a symbolic link, which Windows allows only to an
administrator or in Developer Mode.

---

## When something is in the way

**One `kitebase dev` at a time.** The client is one checkout, and vite refuses to start
twice on it: `Found another Vite dev process for this project`. Stop the first, or start
the second with `uv run kitebase dev --no-client`.

**The firewall asks about Python** the first time a server starts. Cancel is enough to work
on this machine; allow it only if other machines must reach the server.

**A port is in use.** This says which process holds it:

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8300,5300 -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess
```

**`uv` or `node` is not recognized.** The terminal was opened before chapter 3, or the
program that holds it was, an editor for instance: start that again.

**Paths in `config.yaml`** are written with forward slashes: `C:/develop/...`.

## Updating, and removing

- **uv**: replace the content of `tools\uv` with that of a newer zip; `uv self update` is
  only for those who used the installer.
- **Node**: the same with `tools\node`, then the three commands of chapter 4 that bring
  corepack and pnpm.
- **Everything**: close what is running, take away what chapters 3 and 4 set, then delete
  the folder:

```powershell
pnpm config delete store-dir --global
foreach ($k in 'UV_PYTHON_INSTALL_DIR','UV_CACHE_DIR','UV_PYTHON_PREFERENCE','COREPACK_HOME','NPM_CONFIG_PREFIX','NPM_CONFIG_CACHE') {
  [Environment]::SetEnvironmentVariable($k, $null, 'User')
}
$path = [Environment]::GetEnvironmentVariable('Path', 'User')
[Environment]::SetEnvironmentVariable('Path', $path.Replace("$dev\tools\uv;$dev\tools\node;", ''), 'User')
```
