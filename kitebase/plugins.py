import re
import sys
import os
import importlib
import importlib.machinery
import importlib.util
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Union, Any
import yaml
from kitebase import apptime, secrets
from kitebase.utils import IDENTITY_KEYS, deep_merge, identity_key

# Merge directives. They belong to the YAML protocol, not to a single function:
# every one of them is consumed while merging and never reaches a consumer.
REPLACE = '$replace'   # on a dict: the listed keys supersede, they do not merge
REMOVE = '$remove'     # on a list item, or on a dict value: drop it
AFTER = '$after'
BEFORE = '$before'

_CORE_TIMESTAMP: Optional[float] = None

# A requirement as pip writes it: the name, then optional [extras], then
# whatever follows (a version, a marker), which is not checked here.
_REQUIREMENT = re.compile(r'^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[([^\]]*)\])?')


def _normalized(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def unmet_requirement(spec: str) -> Optional[str]:
    """
    Why the Python package `spec` asks for is not usable here, or None.

    Checks that the distribution is installed and, for each extra named in
    brackets, that the distributions the extra pulls in are installed too
    (`andrep[playwright]` without playwright is not andrep[playwright]). The
    version part of the spec is not compared: presence is what decides whether
    the plugin's code can import at all.
    """
    from importlib import metadata

    match = _REQUIREMENT.match(spec or '')
    if not match:
        return f"'{spec}' is not a requirement"
    name, extras = match.group(1), match.group(2)
    try:
        declared = metadata.requires(name) or []
    except metadata.PackageNotFoundError:
        return f"'{name}' is not installed"

    for extra in [e.strip() for e in (extras or '').split(',') if e.strip()]:
        wanted = _normalized(extra)
        pulled = []
        for requirement in declared:
            marker = requirement.partition(';')[2]
            found = re.search(r'extra\s*==\s*[\'"]([^\'"]+)[\'"]', marker)
            if found and _normalized(found.group(1)) == wanted:
                pulled.append(_REQUIREMENT.match(requirement).group(1))
        if not pulled:
            return f"'{name}' declares no extra '{extra}'"
        for dependency in pulled:
            try:
                metadata.distribution(dependency)
            except metadata.PackageNotFoundError:
                return f"'{name}[{extra}]' needs '{dependency}', which is not installed"
    return None


def expand_shorthand(node: Any) -> Any:
    """
    Expand the shorthand forms of a plugin's YAML, in place.

    Today there is one: inside a `fields:` list, a bare string is the field of
    that name, so the common case — a field with nothing to say about itself —
    costs one token instead of a nested mapping.

    Expanded **as the file is read**, before the merge, and that is the whole
    point: the merge indexes a list by the identity of its items (`name` among
    them), so a field written short is still addressable by a derived plugin
    (`$after: name`). Left to the client, the shorthand would have bought
    brevity by making a form unmergeable — and a list of bare strings would fall
    back to append semantics without anyone asking for it.

    `- filler:` stays a mapping: a bare `filler` could not be told apart from a
    field so named.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'fields' and isinstance(value, list):
                node[key] = [{'name': i} if isinstance(i, str) else i for i in value]
            expand_shorthand(node[key])
    elif isinstance(node, list):
        for item in node:
            expand_shorthand(item)
    return node


def _core_timestamp() -> float:
    """
    Newest modification time among the core modules, computed once.

    Only the package's own top-level files: the generator and the schema live
    there, while `locale/` holds translations that cannot change a model.
    """
    global _CORE_TIMESTAMP
    if _CORE_TIMESTAMP is None:
        core = Path(__file__).parent
        _CORE_TIMESTAMP = max((f.stat().st_mtime for f in core.glob('*.py')), default=0.0)
    return _CORE_TIMESTAMP


_ENGINE_NAME = re.compile(r'^[a-z][a-z0-9_]*$')
# Names Windows reserves for devices, whatever the extension: an engine name
# becomes a folder name, and a folder called `con` cannot be created there.
_WINDOWS_RESERVED = {'con', 'prn', 'aux', 'nul',
                     *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}


# The configuration a process loads instead of config.yaml (the CLI's --config)
CONFIG_ENV = 'KITEBASE_CONFIG'


def _read_yaml(path: Path) -> Dict[str, Any]:
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def chosen_config(config: Union[str, Path] = "config.yaml") -> Path:
    """The configuration file this process loads: `config`, or the file of the
    same directory KITEBASE_CONFIG names."""
    base = Path(config).resolve()
    name = os.environ.get(CONFIG_ENV)
    if not name:
        return base
    chosen = (base.parent / name).resolve()
    if chosen.parent != base.parent:
        raise ValueError(f"{CONFIG_ENV}={name}: a configuration sits beside {base.name}, "
                         f"in {base.parent}, where its relative paths are read from")
    if not chosen.is_file():
        raise FileNotFoundError(f"{CONFIG_ENV}={name}: no such file in {base.parent}")
    return chosen


def compose_config(path: Union[str, Path]) -> Tuple[Dict[str, Any], List[Path]]:
    """
    A configuration file as the application reads it, and the files it comes
    from. A variant writes `extends: config.yaml` and only what it changes,
    merged over the base by `deep_merge`: a mapping key by key, any other value
    (a list too) replaced. One level: the base extends nothing.
    """
    path = Path(path).resolve()
    data = _read_yaml(path)
    extends = data.pop('extends', None)
    if extends is None:
        return data, [path]
    base_path = (path.parent / extends).resolve()
    if not base_path.is_file():
        raise FileNotFoundError(f"{path.name} extends {extends}: no such file in {path.parent}")
    base = _read_yaml(base_path)
    if 'extends' in base:
        raise ValueError(f"{path.name} extends {extends}, which extends another: "
                         f"one level only, the variant over its base")
    deep_merge(base, data)
    return base, [base_path, path]


def _plugin_package(directory: Path) -> str:
    """
    The package of a plugin directory, made from that directory and no other.

    Not left to sys.path: two roots may hold a plugin of the same name, and the
    one the application chose is the one whose code runs.
    """
    name = directory.name
    package = sys.modules.get(name)
    if package is not None:
        if str(directory) in [str(Path(p).resolve()) for p in getattr(package, '__path__', [])]:
            return name
        raise ImportError(
            f"'{name}' is already imported from "
            f"{getattr(package, '__file__', None) or list(getattr(package, '__path__', []))}: "
            f"the plugin in {directory} cannot be loaded under the same name")

    init = directory / '__init__.py'
    spec = importlib.util.spec_from_file_location(
        name, str(init) if init.exists() else None,
        loader=None if init.exists() else importlib.machinery.NamespaceLoader(
            name, [str(directory)], None),
        submodule_search_locations=[str(directory)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    try:
        spec.loader.exec_module(package)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return name


def load_module(path: Union[str, Path]) -> None:
    """
    Import one Python file of a plugin as `<plugin>.<module>`, the name any
    other module imports it by: one file, one module, whoever asks first.

    What the module registers on import (endpoints, write rules, a guard) is
    registered by then; a file that does not exist is skipped.

    Raises:
        ImportError: If the file does not load, naming the module and the cause
    """
    path = Path(path).resolve()
    if not path.exists():
        return

    directory = path.parent
    is_init = path.stem == '__init__'
    full_module_name = directory.name if is_init else f"{directory.name}.{path.stem}"
    try:
        _plugin_package(directory)
        if not is_init:
            importlib.import_module(full_module_name)
    except Exception as e:
        # A module that does not load stops the start: an app missing
        # some of its endpoints fails later, and further from the cause.
        hint = ''
        if isinstance(e, ModuleNotFoundError):
            hint = (" (if the module exists only alongside another plugin, "
                    "list it under `optional` in its plugin's config.yaml)")
        raise ImportError(
            f"Plugin module '{full_module_name}' ({path}) does not load: "
            f"{type(e).__name__}: {e}{hint}") from e


def load_modules(paths: List[Union[str, Path]]) -> None:
    """Import the Python files of the plugins, in the order given."""
    for path in paths:
        load_module(path)


def check_engine_name(name: str) -> str:
    """An engine name is also a folder name: lowercase, digits, `_`, on any OS."""
    if not _ENGINE_NAME.match(name) or name in _WINDOWS_RESERVED:
        raise ValueError(
            f"Engine name {name!r}: use lowercase letters, digits and '_', starting "
            "with a letter, and not a name Windows reserves (con, nul, com1...)")
    return name


class PluginsManager:
    """
    Manages the loading, dependency resolution, and merging of plugins.

    This class handles:
    - Plugin discovery and loading from filesystem
    - Plugin dependency resolution
    - Configuration management
    - Data merging from multiple plugins
    - History tracking of all plugin operations
    """

    def __init__(self, logger_name: str = 'kitebase') -> None:
        """
        Initialize the plugin manager.

        Args:
            logger_name: Name for the logger instance
        """
        self.history: Dict[str, List[str]] = {}
        self.issues: List[Dict[str, Any]] = []
        self.data: Dict[str, Any] = {}
        self.config: Dict[str, Any] = {}
        self.plugins: Dict[str, 'Plugin'] = {}
        self.sorted: List[str] = []
        self.merge_handlers: Dict[str, Any] = {}
        # The application config, once loaded: an input to what is generated.
        self.config_file: Optional[Path] = None

        # Everything an application declares by a relative path — plugin roots,
        # the sqlite file, the log, the generated model — hangs from the
        # directory of its config.yaml, not from the current one. An app is
        # then startable from anywhere: a service, a cron job, a command run
        # from somewhere else. Set for real by load_config().
        self.app_root: Path = Path.cwd()

        # The library speaks, it does not listen: no handler, no level. An
        # application that wants the lines calls server_utils.setup_logging.
        self.logger = logging.getLogger(logger_name)

    def add_issue(self, severity: str, code: str, path: str, message: str,
                  plugin: Optional[str] = None) -> None:
        """
        Record a load-time issue (same format as kitebase.diagnostics).

        Issues are collected here during merge and picked up later by
        diagnostics.run_checks(). Exact duplicates are skipped.

        Args:
            severity: 'error', 'warning' or 'info'
            code:     Short machine-readable code (e.g. 'merge-overlap')
            path:     Dot-notation path of the affected key
            message:  Human-readable description
            plugin:   Name of the plugin that triggered the issue
        """
        issue = {'severity': severity, 'code': code, 'path': path,
                 'message': message, 'plugin': plugin}
        if issue not in self.issues:
            self.issues.append(issue)

    def register_merge_handler(self, pattern: str, handler: Any) -> None:
        """
        Register a custom merge handler for a specific data path pattern.

        Args:
            pattern: Dot-notation path pattern (supports wildcards like 'tables.*.columns')
            handler: Callable that takes (base_list, new_list, plugin) and returns merged list
        """
        self.merge_handlers[pattern] = handler

    def _get_merge_handler(self, key_path: str) -> Optional[Any]:
        """
        Find a merge handler for the given key path.

        Args:
            key_path: Complete dot-notation path

        Returns:
            Handler function if found, None otherwise
        """
        import fnmatch

        # Exact match first
        if key_path in self.merge_handlers:
            return self.merge_handlers[key_path]

        # Pattern match with wildcards
        for pattern, handler in self.merge_handlers.items():
            if fnmatch.fnmatch(key_path, pattern):
                return handler

        return None

    def load_config(self, config: Union[str, Path] = "config.yaml") -> None:
        """
        Load global configuration from YAML file.

        KITEBASE_CONFIG (the CLI's --config) names another file of the same
        directory to load instead, for this process: a variant that writes
        `extends: config.yaml` and only what it changes (`compose_config`).

        Args:
            config: Path to configuration file
        """
        self.config = {
            "name": "myapp",
            "version": '',
            "description": "",
            "author": "",
            "license": "",
            "plugins": ['plugins'],
            "db_engine": "",
            "timezone": "",
            "week_start": "",
        }
        self.app_root = Path(config).resolve().parent
        self.config_file = chosen_config(config)
        data, self.config_files = compose_config(self.config_file)
        deep_merge(self.config, data)
        if self.config_file != Path(config).resolve():
            via = f' extends {self.config_files[0].name}' if len(self.config_files) > 1 else ''
            self.logger.info(f"Configuration: {self.config_file.name}{via} ({CONFIG_ENV})")

        # The engine: a URL, or the name of an entry in secrets/engines.yaml.
        # KITEBASE_ENGINE picks another one for this process (the CLI's
        # --engine sets it); a name is resolved only when the engine opens.
        # Another engine is chosen by name, because its name places its media
        # (media_base): two databases never write files into the same folder.
        # A variant that changes the engine chooses it as --engine does, by
        # name: the default stays the base's, and so does its media folder.
        secrets.set_app_root(self.app_root)
        self.db_engine_source = self.config_files[0].name
        self.default_engine = self.config['db_engine']
        self.engine_name: Optional[str] = None
        if len(self.config_files) > 1:
            self.default_engine = _read_yaml(self.config_files[0]).get('db_engine') or ''
        if self.default_engine and '://' not in self.default_engine:
            check_engine_name(self.default_engine)
        variant = self.config['db_engine']
        if variant != self.default_engine:
            if '://' in variant:
                raise ValueError(
                    f"{self.config_file.name} changes db_engine to a URL: a variant chooses "
                    f"the engine by name, of secrets/engines.yaml, which keeps its media apart")
            check_engine_name(variant)
            self.engine_name = variant
            self.db_engine_source = self.config_file.name
        chosen = os.environ.get('KITEBASE_ENGINE')
        if chosen and chosen != self.config['db_engine']:
            if '://' in chosen:
                raise ValueError(
                    "KITEBASE_ENGINE (or --engine) takes a name of secrets/engines.yaml, "
                    "not a URL: the name is what keeps that database's media apart")
            check_engine_name(chosen)
            self.config['db_engine'] = chosen
            self.engine_name = None if chosen == self.default_engine else chosen
            self.db_engine_source = 'KITEBASE_ENGINE'

        # The timezone the stored naive datetimes are written in. Declaring it
        # is what asks for the guarantee: from here on the clock is read
        # through it, and a process whose own clock disagrees does not start.
        # See kitebase.apptime for why an ambient timezone is the dangerous one.
        apptime.set_app_timezone(self.config['timezone'])
        apptime.check_process_timezone()
        apptime.set_week_start(self.config['week_start'])

        # `log_file` used to redirect this logger alone to a file, truncated at
        # every start. Where the log goes is the process's choice, made once
        # for every logger (server_utils.setup_logging, from the environment):
        # a file named here would be a second, narrower answer to the same
        # question, so it is not honoured — and said, not ignored.
        if self.config.get('log_file'):
            self.logger.warning(
                "config.yaml 'log_file' is no longer honoured: the log is configured "
                "by the process (server_utils.setup_logging), not by the library.")

    def engines_dir(self) -> Path:
        """
        Where the engines other than the default keep their files: one folder
        each, named after the engine. `KITEBASE_ENGINES_DIR`, else
        `media.engines_dir` in config.yaml, else `engines/` in the app directory.
        """
        declared = (os.environ.get('KITEBASE_ENGINES_DIR')
                    or (self.config.get('media') or {}).get('engines_dir')
                    or 'engines')
        return self.resolve_path(declared)

    def media_base(self, engine: Optional[str] = None) -> Path:
        """
        The directory the relative media roots hang from, for `engine`.

        The default engine keeps the application directory, so `media/books`
        stays where it always was. Any other engine, by name, gets
        `<engines_dir>/<name>/`, mirroring that layout: a database and its
        files make one unit, and two databases never allocate the same path.
        An absolute root is the same folder for every engine.

        Args:
            engine: an engine name; None means the one this process runs on
        """
        name = self.engine_name if engine is None else engine
        if not name or name == self.default_engine:
            return self.app_root
        check_engine_name(name)
        return self.engines_dir() / name

    def resolve_media_path(self, path: Union[str, Path]) -> Path:
        """A media root's path, against the media base of this process's engine."""
        return (self.media_base() / Path(path)).resolve()

    def resolve_path(self, path: Union[str, Path]) -> Path:
        """
        Resolve a path the application declared, against its own directory.

        An absolute path is left alone; a relative one hangs from the directory
        holding config.yaml. resolve() also normalises out-of-tree roots
        ('../plugins') to a single canonical form, so sys.path never holds the
        same directory twice under two spellings.

        Args:
            path: absolute or relative to the app directory

        Returns:
            The absolute, normalised path
        """
        return (self.app_root / Path(path)).resolve()

    def load_plugins(self) -> None:
        """
        Load and initialize all plugins from configured directories.

        Raises:
            ValueError: If plugin directory doesn't exist or duplicate plugin names found
        """
        if not self.config:
            self.load_config()

        # Discover plugins — every plugin in every root, as before. Selection
        # happens afterwards, over the complete picture: a root's `include` can
        # then pull a dependency that lives in a different root, and there is
        # one notion of "what depends on what" rather than one per root.
        found: Dict[str, List[Plugin]] = {}
        chosen: Dict[str, Plugin] = {}
        for declared, include in self._plugin_roots():
            plugins_dir = self.resolve_path(declared)
            if not plugins_dir.exists():
                raise ValueError(
                    f"The plugins folder: {declared} does not exist "
                    f"(looked in {plugins_dir})")

            # Add plugin directory to Python path for imports, in the single
            # canonical spelling resolve_path() produces: '..' and duplicate
            # entries would import the same module twice under two names.
            sys.path.append(str(plugins_dir))

            # Scan for plugin directories
            in_root: Dict[str, Plugin] = {}
            for plugin_dir in sorted(plugins_dir.iterdir()):
                if plugin_dir.is_dir():
                    config_file = plugin_dir / "config.yaml"
                    if not config_file.exists():
                        continue  # Not a plugin directory

                    plugin = Plugin(plugin_dir)
                    if plugin.name in in_root:
                        raise ValueError(
                            f"Duplicate plugin name: {plugin.name} "
                            f"({in_root[plugin.name].plugin_dir}, {plugin_dir})")
                    in_root[plugin.name] = plugin
                    found.setdefault(plugin.name, []).append(plugin)

            if include is None:
                take = list(in_root)        # whole root
            else:
                unknown = [n for n in include if n not in in_root]
                if unknown:
                    raise ValueError(
                        f"Plugins not found in root {plugins_dir}: "
                        f"{', '.join(sorted(unknown))} "
                        f"(available: {', '.join(sorted(in_root)) or 'none'})")
                take = include

            # An explicit request carries its root with it, so two roots asked
            # for the same name is a conflict — but only then. Two roots may
            # well hold alternative plugins under one name: naming the one you
            # want in `include` is how you choose, and the other stays inert.
            for name in take:
                if name in chosen:
                    raise ValueError(
                        f"Duplicate plugin name: {name} "
                        f"({chosen[name].plugin_dir}, {in_root[name].plugin_dir}) "
                        f"— use 'include' to name which root it comes from")
                chosen[name] = in_root[name]

        # Keep what was asked for plus what it references, drop the rest.
        # Restored to discovery order (root order, then directory name): the
        # topological sort is only a partial order, so the order plugins are
        # registered in decides deep_merge precedence between independent ones.
        # Selection must narrow that sequence, never reshuffle it.
        keep = self._select(found, chosen)
        self.plugins = {name: keep[name] for name in found if name in keep}

        # Process plugins in dependency order
        self._sort_dependencies()
        self._check_requirements()
        self._check_optional()

        # Merge plugin data
        for name in self.sorted:
            plugin = self.plugins[name]
            for data in plugin.data:
                self.merge_dicts(data, name)

    def _check_requirements(self) -> None:
        """
        Check the third-party packages each plugin declares under `requires`.

            requires:
              python: ["andrep[playwright,sqlalchemy]"]

        The plugin declares, kitebase checks, the application installs: the
        virtual environment is the application's, and so is the choice of where
        a package comes from (a tag, a local checkout, an index). A plugin whose
        requirements are not met is still merged, but its Python is not
        imported: the error names the package, where an import would have
        stopped half-way through loading with a traceback.
        """
        for name in self.sorted:
            plugin = self.plugins[name]
            requires = plugin.config.get('requires') or {}
            path = f'plugins.{name}.requires'
            if not isinstance(requires, dict) or set(requires) - {'python'}:
                self.add_issue('error', 'requires-malformed', path,
                               "'requires' holds 'python': a list of packages", name)
                continue
            specs = requires.get('python') or []
            if not isinstance(specs, list) or not all(isinstance(x, str) for x in specs):
                self.add_issue('error', 'requires-malformed', f'{path}.python',
                               "'requires.python' is a list of packages, as pip writes them", name)
                continue
            for spec in specs:
                reason = unmet_requirement(spec)
                if reason:
                    plugin.unmet.append(spec)
                    self.add_issue(
                        'error', 'requirement-missing', f'{path}.python',
                        f"Plugin '{name}' requires {spec}: {reason}. The application "
                        f"installs it (uv add \"{spec}\"); until then the plugin's "
                        f"Python is not loaded", name)

    def _check_optional(self) -> None:
        """
        Mark the modules that exist only alongside a plugin the app may not load.

            optional:
              reports: [phonebook]    # imported only if the app loads reports

        The other plugin is not pulled in: the application chooses it. When it
        is loaded, it orders before this one like a dependency and the modules
        are imported as usual, so a failing import is an error like any other;
        when it is not, they stay dormant. A module named here that the plugin
        does not have is an error: a misspelt name would otherwise load the
        module unconditionally.
        """
        for name in self.sorted:
            plugin = self.plugins[name]
            optional = plugin.config.get('optional') or {}
            path = f'plugins.{name}.optional'
            if not isinstance(optional, dict):
                self.add_issue('error', 'optional-malformed', path,
                               "'optional' maps a plugin to a list of this plugin's modules", name)
                continue
            stems = {s.stem for s in plugin.sources}
            for other, modules in optional.items():
                if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
                    self.add_issue('error', 'optional-malformed', f'{path}.{other}',
                                   f"'optional.{other}' is a list of module names", name)
                    continue
                for module in modules:
                    if module not in stems:
                        self.add_issue('error', 'optional-unknown-module', f'{path}.{other}',
                                       f"Plugin '{name}' has no module '{module}.py'", name)
                    elif other not in self.plugins:
                        plugin.dormant.add(module)

    def _plugin_roots(self) -> List[Tuple[Path, Optional[List[str]]]]:
        """
        Normalise the `plugins:` config entries into (path, include) pairs.

        A root is either a bare path — take every plugin it holds — or a
        mapping that also names the plugins wanted from it:

            plugins:
              - path: ../../commons/plugins
                include: [common, users, partners]
              - plugins                              # short form = whole root

        Returns:
            List of (Path, include) pairs; include is None for a whole root

        Raises:
            ValueError: If an entry is malformed
        """
        roots: List[Tuple[Path, Optional[List[str]]]] = []
        for entry in self.config['plugins']:
            if isinstance(entry, dict):
                path = entry.get('path')
                if not path:
                    raise ValueError(f"Plugin root entry has no 'path': {entry}")
                include = entry.get('include')
                if include is not None and not isinstance(include, list):
                    raise ValueError(
                        f"'include' for plugin root {path} must be a list, "
                        f"got {type(include).__name__}")
                unknown_keys = set(entry) - {'path', 'include'}
                if unknown_keys:
                    raise ValueError(
                        f"Unknown keys in plugin root {path}: "
                        f"{', '.join(sorted(unknown_keys))}")
            else:
                path, include = entry, None
            roots.append((Path(path), include))
        return roots

    @staticmethod
    def _depends_on(plugin: 'Plugin') -> List[str]:
        """Names a plugin depends on, normalised to a list."""
        deps = plugin.config.get('depends_on', []) or []
        return [deps] if isinstance(deps, str) else list(deps)

    @staticmethod
    def _optional_present(plugin: 'Plugin', present: Any) -> List[str]:
        """The plugins of `optional` that are loaded: they order like dependencies."""
        optional = plugin.config.get('optional') or {}
        if not isinstance(optional, dict):
            return []   # reported by _check_optional()
        return [name for name in optional if name in present]

    @classmethod
    def _select(cls, found: Dict[str, List['Plugin']],
                chosen: Dict[str, 'Plugin']) -> Dict[str, 'Plugin']:
        """
        Keep the plugins asked for and everything they reference; drop the rest.

        Inclusion is positive on purpose: what a shared root gains over time
        stays inert until an application asks for it by name. An exclusion list
        would do the opposite — pulling an updated shared repository would hand
        every consumer the new plugin, and its tables, unasked.

        Dependencies are followed here rather than declared, so
        `include: [partners]` also brings `common`, and the list survives a
        plugin growing a new dependency. Following them over every root, rather
        than root by root, is what lets a shared plugin depend on one provided
        elsewhere. A referenced name nobody provides is left for
        _sort_dependencies(), which stays the single place that reports a
        missing dependency.

        Args:
            found: Every discovered plugin, by name — a list per name, since a
                   name may exist in more than one root
            chosen: Plugins asked for explicitly, already resolved to the root
                    that was asked

        Returns:
            The selected plugins, by name

        Raises:
            ValueError: If a dependency name is provided by more than one root
        """
        keep: Dict[str, Plugin] = {}
        pending = list(chosen)
        while pending:
            name = pending.pop()
            if name in keep:
                continue
            plugin = chosen.get(name)
            if plugin is None:
                # Reached as a dependency: nobody named a root for it, so it
                # must be unambiguous.
                matches = found.get(name)
                if not matches:
                    continue  # unprovided — _sort_dependencies() reports it
                if len(matches) > 1:
                    paths = ', '.join(str(p.plugin_dir) for p in matches)
                    raise ValueError(
                        f"Dependency '{name}' is provided by more than one "
                        f"root ({paths}) — include it explicitly from the one "
                        f"you mean")
                plugin = matches[0]
            keep[name] = plugin
            pending.extend(cls._depends_on(plugin))
        return keep

    def _sort_dependencies(self) -> None:
        """
        Sort plugins based on their dependencies using Kahn's topological sort algorithm.

        Raises:
            ValueError: If dependencies are missing or circular dependencies detected
        """
        # Create dependency graph
        dependencies: Dict[str, set] = {}
        for name, value in self.plugins.items():
            dependencies[name] = set(self._depends_on(value)) | \
                set(self._optional_present(value, self.plugins))

        # Validate dependencies
        all_items = set(dependencies.keys())
        for item, deps in dependencies.items():
            unknown_deps = deps - all_items
            if unknown_deps:
                raise ValueError(f"Not found dependence for {item}: {unknown_deps}")

        # Perform topological sort
        result = []
        no_deps = [k for k, v in dependencies.items() if not v]

        while no_deps:
            current = no_deps.pop(0)
            result.append(current)

            # Remove current node from all dependencies
            for item, deps in dependencies.items():
                if current in deps:
                    deps.remove(current)
                    if not deps:
                        no_deps.append(item)

        # Check for circular dependencies
        if len(result) != len(dependencies):
            remaining = set(dependencies.keys()) - set(result)
            raise ValueError(f"Circular dependence found between: {remaining}")

        self.sorted = result

    def merge_dicts(self, d: Dict[str, Any], plugin: str) -> Dict[str, Any]:
        """
        Entry point for merging a new dictionary into existing data.

        Args:
            d: New dictionary to merge
            plugin: Name of source plugin

        Returns:
            Merged dictionary
        """
        self.data = self._recursive_merge(self.data, d, plugin)
        return self.data

    def _recursive_merge(self,
                         base: Dict[str, Any],
                         new: Dict[str, Any],
                         plugin: str,
                         current_path: Optional[List[str]] = None) -> Dict[str, Any]:
        """
        Recursively merge dictionaries while preserving plugin information.

        Args:
            base: Base dictionary to merge into
            new: New dictionary to merge from
            plugin: Source plugin name
            current_path: Current path in the dictionary hierarchy

        Returns:
            Merged dictionary

        Raises:
            TypeError: If incompatible types are found during merge
        """
        if current_path is None:
            current_path = []

        result: Dict[str, Any] = {}

        # Copy base dictionary
        for key in base:
            result[key] = base[key]

        # Keys this contribution supersedes instead of refining. Merging and
        # starting over are both legitimate, and until this existed they were
        # indistinguishable: whatever the author meant, the machinery appended.
        replaced = new.get(REPLACE)
        if replaced is not None and not isinstance(replaced, list):
            raise TypeError(
                f"'{REPLACE}' takes a list of key names, got {type(replaced).__name__}"
                f" at '{self._build_key_path(current_path, REPLACE)}'")
        replaced = set(replaced or ())

        # Process new dictionary
        for key in new:
            if key == REPLACE:
                continue          # a directive, never data

            key_path = self._build_key_path(current_path, key)
            self._add_to_history(key_path, plugin)

            # `$remove` on a dict value: the list form has existed since smart
            # merge, and its absence here meant a section keyed by id — a menu
            # item, a page — could be redefined but never dropped, while the
            # directive itself travelled to the client as data.
            if isinstance(new[key], dict) and new[key].get(REMOVE) is True:
                result.pop(key, None)
                continue

            if key in replaced:
                result[key] = new[key]
                continue

            if key in base:
                v1, v2 = base[key], new[key]

                # Validate type compatibility
                if type(v1) is not type(v2):
                    raise TypeError(
                        f"Incompatible types for key '{key_path}' between existing and {plugin}: "
                        f"{type(v1).__name__} vs {type(v2).__name__}"
                    )

                if isinstance(v1, dict):
                    result[key] = self._recursive_merge(v1, v2, plugin, current_path + [key])
                    if '$plugin' in v1:
                        result[key]['$plugin'] = v1['$plugin']
                    else:
                        result[key]['$plugin'] = plugin

                elif isinstance(v1, list):
                    # Check if there's a custom merge handler for this path
                    handler = self._get_merge_handler(key_path)
                    if handler:
                        result[key] = handler(v1, v2, plugin)
                    else:
                        result[key] = self._merge_lists(v1, v2, plugin, key_path)
                else:
                    self.logger.warning(f"[{plugin}] Overlapping value for key '{key_path}': {v1} -> {v2}")
                    self.add_issue('info', 'merge-overlap', key_path,
                                   f"value overridden: {v1!r} -> {v2!r}", plugin)
                    result[key] = v2
            else:
                if isinstance(new[key], dict):
                    result[key] = self._recursive_merge({}, new[key], plugin, current_path + [key])
                    result[key]['$plugin'] = plugin
                elif isinstance(new[key], list):
                    result[key] = new[key]
                    for item in result[key]:
                        if isinstance(item, dict) and '$plugin' not in item:
                            item['$plugin'] = plugin
                else:
                    result[key] = new[key]

        return result

    def _merge_lists(self, base: list, new: list, plugin: str, key_path: str) -> list:
        """
        Merge two lists using identity-aware semantics when possible, plain append otherwise.

        Identity-aware merge (triggered when list items are dicts with a known identity key):
          - same identity           → deep-merge the item's properties
          - $remove: true           → drop the item from the result
          - $after: <id> / $before: <id>  → insert at the given position
          - new identity            → append at the end

        The $remove / $after / $before directives are consumed here and never
        appear in the resolved descriptor sent to the frontend.

        Plain-append fallback (string lists, unkeyed dicts):
          result = base + [item for item in new if item not in base]
        """
        id_key = identity_key(base) or identity_key(new)

        if id_key is None:
            # Plain sequence: extend without duplicates (original behaviour).
            #
            # Appending is right for a list of values and almost never what the
            # author meant for a list of *nodes*: without an identity there is no
            # way to say which one this contribution refines, so a second plugin
            # gets its section appended instead of merged — and nothing says so.
            # The warning fires only where two plugins actually meet on the same
            # list, which is the only place the ambiguity exists.
            if base and new:
                self.add_issue(
                    'warning', 'merge-unkeyed-list', key_path,
                    f"'{plugin}' contributes to a list whose items carry no identity "
                    f"({', '.join(IDENTITY_KEYS)}): the items are appended and cannot "
                    f"refine the ones already there. Give them an 'id' to make them addressable.",
                    plugin)
            merged = base + [item for item in new if item not in base]
            return merged


        # Build an ordered index of base items keyed by identity value.
        # Use a list of (identity, item) pairs to preserve insertion order.
        index: Dict[str, Any] = {}   # identity → item dict
        order: list = []             # identity values in base order

        for item in base:
            if isinstance(item, dict):
                identity = item.get(id_key)
                if identity is not None:
                    index[identity] = dict(item)
                    order.append(identity)
                else:
                    # A dict with no identity in an otherwise-identified list is
                    # positional and belongs to nobody — `- filler:` in a form
                    # column. It used to be dropped the moment a second plugin
                    # merged into the list: the layout lost a line break, and
                    # nothing said so.
                    order.append(item)
            else:
                # Scalar mixed into an otherwise-identified list — keep as-is
                order.append(item)

        # Deferred positional inserts: list of (anchor_id, position, item)
        deferred: list = []

        for item in new:
            if not isinstance(item, dict):
                if item not in order:
                    order.append(item)
                continue

            identity = item.get(id_key)
            remove   = item.get('$remove', False)
            after    = item.get('$after')
            before   = item.get('$before')

            # Strip merge directives from the item before storing
            clean = {k: v for k, v in item.items() if k not in ('$remove', '$after', '$before')}
            clean.setdefault('$plugin', plugin)

            if identity is None and not remove:
                # Positional, like the ones of the base: a `- filler:` a second
                # plugin adds to a form column. Indexed under None it came back
                # as a null the client could not draw, and a second one took
                # the place of the first.
                if after or before:
                    deferred.append((after, before, clean))
                else:
                    order.append(clean)
                continue

            if remove:
                if identity in index:
                    del index[identity]
                    order.remove(identity)
                continue

            if identity in index:
                # Deep-merge properties into existing item
                existing = index[identity]
                item_path = f'{key_path}[{identity}]'
                for k, v in clean.items():
                    if k == id_key:
                        continue
                    if isinstance(v, dict) and isinstance(existing.get(k), dict):
                        existing[k] = self._recursive_merge(existing[k], v, plugin, [item_path, k])
                    elif isinstance(v, list) and isinstance(existing.get(k), list):
                        # A list property goes back through the same door instead
                        # of being overwritten. Without this the merge stopped at
                        # the first list, which in a form layout is immediately:
                        # `layout → section.columns → column.fields` are lists all
                        # the way down, so refining a section meant losing the
                        # fields it already had.
                        existing[k] = self._merge_lists(existing[k], v, plugin, f'{item_path}.{k}')
                    else:
                        existing[k] = v
                existing['$plugin'] = plugin
            else:
                # New item
                index[identity] = clean
                if after or before:
                    deferred.append((after, before, identity))
                else:
                    order.append(identity)

        # Apply deferred positional inserts
        for (after, before, identity) in deferred:
            anchor = after or before
            if anchor in order:
                pos = order.index(anchor)
                order.insert(pos + 1 if after else pos, identity)
            else:
                self.logger.warning(
                    f"[{plugin}] Positional anchor '{anchor}' not found in '{key_path}', appending '{identity}'"
                )
                self.add_issue('warning', 'merge-anchor-missing', key_path,
                               f"positional anchor '{anchor}' not found, '{identity}' appended", plugin)
                order.append(identity)

        # Rebuild the ordered list
        result = []
        for entry in order:
            if isinstance(entry, str) and entry in index:
                result.append(index[entry])
            elif not isinstance(entry, str):
                result.append(entry)  # scalar passthrough
        return result

    def _add_to_history(self, key_path: str, plugin: str) -> None:
        """
        Track the history of key definitions by plugin.

        Args:
            key_path: Complete path to the key
            plugin: Plugin defining the key
        """
        if key_path not in self.history:
            self.history[key_path] = []
        self.history[key_path].append(plugin)

    def _build_key_path(self, current_path: List[str], key: str) -> str:
        """
        Build the complete path for a key in the dictionary hierarchy.

        Args:
            current_path: Current position in hierarchy
            key: Current key name

        Returns:
            Complete dot-notation path to key
        """
        if current_path:
            return f"{'.'.join(current_path)}.{key}"
        return key

    def export_pythonpath(self, windows: bool = os.name == 'nt') -> str:
        """
        Prepare a string for environment settings for linux/mac or windows.

        Args:
            windows: True for windows settings, False for Unix/Linux
                    (defaults to current OS)

        Returns:
            The string for environment script
        """
        env = ""
        for plugins_dir, _include in self._plugin_roots():
            abs_dir = str(self.resolve_path(plugins_dir))
            if windows:
                s = f'set PYTHONPATH="{abs_dir}";%PYTHONPATH%\n'
                env += s.replace("/", "\\")
            else:
                s = f'export PYTHONPATH="{abs_dir}:$PYTHONPATH"\n'
                env += s.replace("\\", "/")
        return env

    def get_timestamp(self) -> float:
        """
        Get the most recent timestamp among the inputs of what is generated.

        The plugins are one input; **the generator is the other**. A change to
        `source.py` or `db.py` changes the model produced from the very same
        YAML, so leaving the package out means a `git pull` that alters the
        generation leaves a stale `model.py` in place — with the new schema
        already in the database. The failure is confusing and silent, which is
        why the package counts.

        **The application config is the third.** It decides which plugin roots
        are read and which plugins are taken from them, so adding a shared root
        changes the model without touching a single plugin file — and a root
        cloned last week is older than the model generated yesterday. Left out,
        that edit regenerates nothing and the schema check answers "aligned"
        against a model that never saw the new tables.

        Returns:
            float: The timestamp of the most recent input: config, plugins, core
        """
        latest_timestamp = _core_timestamp()
        if self.config_file is not None and self.config_file.is_file():
            latest_timestamp = max(latest_timestamp, self.config_file.stat().st_mtime)
        for name, plugin in self.plugins.items():
            if plugin.timestamp > latest_timestamp:
                latest_timestamp = plugin.timestamp

        return latest_timestamp

    def get_formatted_timestamp(self) -> str:
        """
        Get the most recent timestamp from all plugins as a formatted date string.

        Returns:
            str: The formatted date of the most recent file
        """
        timestamp = self.get_timestamp()
        if timestamp > 0:
            return datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S')
        return "Unknown"

    def should_regenerate(self, filename: str) -> bool:
        """
        Determine if a file should be regenerated by comparing its timestamp
        with the most recent timestamp among all plugins.

        Args:
            filename: Path to the file to check

        Returns:
            bool: True if the file must be regenerated
        """
        # If file doesn't exist, it needs to be generated
        path = self.resolve_path(filename)
        if not path.exists():
            return True

        # Compare timestamps
        file_timestamp = path.stat().st_mtime
        plugins_timestamp = self.get_timestamp()
        return file_timestamp < plugins_timestamp

    def get(self, path: str) -> Any:
        """
        Get a value from plugins.data by dotted path.

        Args:
            path: Dot-notation path, e.g. "views.book_list_view"

        Returns:
            The value at that path, or None if not found
        """
        current = self.data
        for part in path.split('.'):
            if not isinstance(current, dict):
                return None
            current = current.get(part)
            if current is None:
                return None
        return current

    def resolve_refs(self, obj: Any, _seen: Optional[frozenset] = None,
                     plugin_context: Optional[str] = None) -> Any:
        """
        Recursively resolve all ``$ref`` fields in obj.

        A dict containing ``$ref: "section.key"`` is replaced by the object
        at that path in plugins.data, a dotted path from the root (views have
        flat ids, with no level per plugin). Any sibling keys are merged on
        top of the resolved value (allowing local overrides).

        Args:
            obj: Object to resolve (dict, list, or scalar)
            _seen: Internal set of already-visited ref paths (cycle detection)
            plugin_context: The plugin of the enclosing node, carried down the
                walk (no ref is qualified by it)

        Returns:
            Object with all refs resolved

        Raises:
            ValueError: If a circular ref is detected
        """
        if _seen is None:
            _seen = frozenset()

        if isinstance(obj, dict):
            current_plugin = obj.get('$plugin', plugin_context)

            if '$ref' in obj and isinstance(obj['$ref'], str):
                ref_path = obj['$ref']
                if ref_path in _seen:
                    raise ValueError(f"Circular ref detected: {ref_path}")
                target = self.get(ref_path)
                if target is None:
                    self.logger.warning(f"Unresolved ref: '{ref_path}'")
                    return obj
                target_plugin = target.get('$plugin', current_plugin) if isinstance(target, dict) else current_plugin
                resolved = self.resolve_refs(target, _seen | {ref_path}, target_plugin)
                # Merge sibling keys on top of the resolved object
                if isinstance(resolved, dict):
                    result = dict(resolved)
                    for k, v in obj.items():
                        if k != '$ref':
                            result[k] = self.resolve_refs(v, _seen | {ref_path}, current_plugin)
                    return result
                return resolved

            return {k: self.resolve_refs(v, _seen, current_plugin) for k, v in obj.items()}

        if isinstance(obj, list):
            return [self.resolve_refs(item, _seen, plugin_context) for item in obj]

        return obj

    def load_locale(self, locale: str) -> None:
        """
        Load translations for the given locale from the core library and all plugins.

        - Core: kitebase.locale.{locale}  (standard importlib)
        - Plugins: {plugin_dir}/locale/{locale}.py  (spec_from_file_location, no __init__ needed)

        Call after load_plugins(). Safe to call with locale='en' (no-op).
        """
        if locale == 'en':
            return

        # Core library translations
        try:
            importlib.import_module(f'kitebase.locale.{locale}')
        except ModuleNotFoundError:
            pass

        # Plugin translations in dependency order
        for name in self.sorted:
            plugin = self.plugins[name]
            locale_file = plugin.plugin_dir / 'locale' / f'{locale}.py'
            if not locale_file.exists():
                continue
            spec = importlib.util.spec_from_file_location(
                f'_kitebase_locale_{name}_{locale}', locale_file
            )
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)  # type: ignore[union-attr]
                self.logger.info(f'[i18n] Loaded {locale_file}')

    def load_all_locales(self) -> None:
        """
        Load every locale file found in the core library and all plugins.

        Scans kitebase/locale/*.py and {plugin_dir}/locale/*.py for each plugin,
        then calls load_locale() for each unique locale found.
        Replaces load_locale(single_locale) when multi-language support is needed.
        """
        core_locale_dir = Path(__file__).parent / 'locale'
        dirs: List[Path] = [core_locale_dir]
        for name in self.sorted:
            dirs.append(self.plugins[name].plugin_dir / 'locale')

        loaded: set = set()
        for d in dirs:
            if not d.exists():
                continue
            for f in sorted(d.glob('*.py')):
                if f.stem != '__init__' and f.stem not in loaded:
                    self.load_locale(f.stem)
                    loaded.add(f.stem)

    def load_modules(self) -> None:
        """Import the Python code of every plugin, in dependency order."""
        load_modules(self.get_sources())

    def get_sources(self, to_str: bool = False) -> List[Path]:
        """
        Get a list of all Python source files from all plugins.

        In dependency order: a plugin's code may import the code of the
        plugins it depends on, which is then already loaded.

        Args:
            to_str: if needed transform the Path object to string

        Returns:
            List[Path]: List of all Python source files
        """
        sources = []
        for name in self.sorted:
            sources.extend(self.plugins[name].loadable_sources())
        if to_str:
            return [str(s) for s in sources]
        return sources


class Plugin:
    """
    Represents a single plugin with its configuration and associated files.

    A plugin consists of:
    - Configuration file (config.yaml)
    - Data files (additional YAML files)
    - Python source files
    - Other resource files
    """

    def __init__(self, plugin_dir: Path) -> None:
        """
        Initialize a plugin from its directory.

        Args:
            plugin_dir: Path to plugin directory
        """
        # Load plugin configuration with defaults
        self.config: Dict[str, Any] = {
            "name": plugin_dir.name,
            "version": '0.0.1',
            "description": "",
            "author": "",
            "license": "",
            "depends_on": [],
        }

        with open(plugin_dir / "config.yaml", encoding='utf-8') as f:
            data = yaml.safe_load(f)
        deep_merge(self.config, data)

        self.name: str = self.config['name']
        self.plugin_dir: Path = plugin_dir

        # Initialize file lists and timestamp
        self.data: List[Dict[str, Any]] = []
        self.sources: List[Path] = []
        # Packages of `requires` that are not installed (see _check_requirements).
        self.unmet: List[str] = []
        # Modules of `optional` whose plugin is not loaded (see _check_optional).
        self.dormant: Set[str] = set()
        self.data_files: List[Path] = []
        self.files: List[Path] = []
        self.timestamp: float = 0  # Default timestamp

        # Categorize and load files
        for file in sorted(plugin_dir.iterdir()):
            if file.is_file():
                # Update timestamp if this file is newer
                file_timestamp = os.path.getmtime(file)
                if file_timestamp > self.timestamp:
                    self.timestamp = file_timestamp

                # Categorize file by type
                if file.suffix.lower() == '.py':
                    self.sources.append(file)
                elif file.suffix.lower() == '.yaml' and file.stem != 'config':
                    with open(file, encoding='utf-8') as f:
                        self.data.append(expand_shorthand(yaml.safe_load(f)))
                    self.data_files.append(file)
                else:
                    self.files.append(file)

    def loadable_sources(self) -> List[Path]:
        """The Python files to import: none while a requirement is missing
        (their imports would fail), and none of the dormant optional modules."""
        if self.unmet:
            return []
        return [s for s in self.sources if s.stem not in self.dormant]
