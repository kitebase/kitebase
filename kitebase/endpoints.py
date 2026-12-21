import logging
import time
import uuid
import traceback as _traceback
from functools import wraps
from typing import Dict, Any, List, Optional, Callable, Set
import kitebase
import kitebase.context
import kitebase.notify
from kitebase.access import UNDECLARED, AccessDenied, check_endpoint
from kitebase.errors import Refusal
from kitebase.registry import Registry

# The endpoints of the process, by name
_ENDPOINTS: Registry[Callable] = Registry('endpoints', 'endpoint')
# What each endpoint declared with `access=`; absent means undeclared
_ACCESS: Dict[str, Optional[str]] = {}
# The operations that come back by themselves: one log line each would bury the rest
_QUIET: Set[str] = set()


# What prepares the parameters of every call, in the order registered
_PREPARE: List[Callable[[Dict[str, Any]], Dict[str, Any]]] = []


def prepare_parameters(func: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Callable:
    """Register a step every call's parameters pass through, after the access
    check and before the endpoint: it returns them, changed or not, or refuses
    the call by raising (kitebase.errors). The scope of a list is one
    (kitebase.pages.requalify)."""
    if func not in _PREPARE:
        _PREPARE.append(func)
    return func


def quiet_operations() -> Set[str]:
    """The operations declared `quiet`, for a filter of the server's access log."""
    return set(_QUIET)


def endpoint(name: str, access: Optional[str] = UNDECLARED, *,
             replace: bool = False, quiet: bool = False) -> Callable[[Callable], Callable]:
    """
    Decorator to register an endpoint function.

    All endpoints require authentication by convention — the @endpoint system
    is designed for authenticated Kitebase clients. For truly public routes
    (e.g. login, health check) use dedicated server routes instead.

    Args:
        name: The name of the endpoint for registration
        access: What calling it requires, checked by the dispatcher before it
                runs: a permission code (`reports.run`), `PER_TABLE` when the
                endpoint checks each table it touches itself, `AUTHENTICATED`
                when any logged-in user may call it. Undeclared, the guard
                decides: the open one lets it through, a real one need not.
        replace: Take the place of the endpoint another module registered
                under this name. Without it, a name already taken is an error:
                two plugins cannot answer the same call, and the one loaded
                last would win without anyone having chosen it.
        quiet: A call that comes back every few seconds by itself (a poll): its
                successes are logged at DEBUG, its refusals as any other.

    Returns:
        The decorated function with registration side effect
    """
    def decorator(func: Callable) -> Callable:
        _ENDPOINTS.add(name, func, replace=replace)
        _ACCESS[name] = access
        if quiet:
            _QUIET.add(name)
        else:
            _QUIET.discard(name)

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return func(*args, **kwargs)
        return wrapper
    return decorator


class FileResult:
    """
    What an endpoint returns when its answer is a file rather than data.

    It leaves through `{prefix}/download/{op}`, as the bytes themselves; the
    dispatcher answers JSON only and refuses it, so an endpoint is called by
    one route or the other, never both.

    Args:
        content:     the bytes of the file
        filename:    the name the browser saves it under
        mime:        its media type
        disposition: 'attachment' to save it, 'inline' to open it (a PDF to
                     preview)
    """
    def __init__(self, content: bytes, filename: str,
                 mime: str = 'application/octet-stream',
                 disposition: str = 'attachment') -> None:
        if disposition not in ('attachment', 'inline'):
            raise ValueError(f"disposition must be 'attachment' or 'inline', not {disposition!r}")
        self.content = content
        self.filename = filename
        self.mime = mime
        self.disposition = disposition


class CommandResult:
    """
    Class to represent the result of a command execution.

    This class provides a standardized format for command responses,
    including success/error status, data payload, and metadata.
    """
    def __init__(self,
                 status: str = "success",
                 data: Any = None,
                 message: Optional[str] = None,
                 request_id: Optional[str] = None,
                 code: int = 200,
                 error_type: Optional[str] = None,
                 traceback: Optional[str] = None,
                 flow: Optional[Dict[str, Any]] = None) -> None:
        """
        Initialize a command result.

        Args:
            status: The status of the result ("success" or "error")
            data: The payload: the result, or what a refusal has to say about it
            message: Error message (for error status)
            request_id: Unique identifier of the request
            code: Status code (similar to HTTP status codes)
            error_type: Exception class name (e.g. "ValueError")
            traceback: Full Python traceback string (always included for errors)
            flow: What the rules of a write had to say (kitebase.flow): a
                  question, lines for the person, actions for the client
        """
        self.status = status
        self.data = data
        self.message = message
        self.request_id = request_id
        self.code = code
        self.error_type = error_type
        self.traceback = traceback
        self.flow = flow
        self.timestamp = int(time.time())

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert the result to a dictionary.

        Returns:
            Dictionary representation of the command result
        """
        result = {
            "status": self.status,
            "code": self.code,
            "timestamp": self.timestamp,
        }

        if self.request_id:
            result["request_id"] = self.request_id

        if self.status == "success":
            result["data"] = self.data
            # A success may have something to say — an endpoint called from a
            # button reports what it did, and the envelope already has the field.
            if self.message:
                result["message"] = self.message
        else:
            result["message"] = self.message or "Unknown error"
            # A refusal can say what to fix: the field errors of a form, the
            # detail of a report. The client reads them from `data` either way.
            if self.data is not None:
                result["data"] = self.data
            if self.error_type:
                result["error_type"] = self.error_type
            if self.traceback:
                result["traceback"] = self.traceback

        # Either way: a question is a refusal, and an action follows a success.
        if self.flow:
            result["$flow"] = self.flow

        return result

    def to_json(self) -> str:
        """
        Convert the result to a JSON string.

        Returns:
            JSON string representation of the command result
        """
        import json
        return json.dumps(self.to_dict())

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'CommandResult':
        """
        Create a result from a dictionary.

        Args:
            data: Dictionary containing command result data

        Returns:
            A new CommandResult instance
        """
        return cls(status=data.get("status", "success"),
                   data=data.get("data"),
                   message=data.get("message"),
                   request_id=data.get("request_id"),
                   code=data.get("code", 200),
                   error_type=data.get("error_type"),
                   traceback=data.get("traceback"))

    @classmethod
    def from_json(cls, json_str: str) -> 'CommandResult':
        """
        Create a result from a JSON string.

        Args:
            json_str: JSON string containing command result data

        Returns:
            A new CommandResult instance
        """
        import json
        data = json.loads(json_str)
        return cls.from_dict(data)


_log = logging.getLogger('kitebase')


def _param_names(parameters: Any) -> str:
    """The shape of a request without its values: keys, and keys of `data`."""
    if not isinstance(parameters, dict):
        return type(parameters).__name__
    parts = []
    for key, value in parameters.items():
        if isinstance(value, dict):
            parts.append(f"{key}{{{','.join(map(str, value))}}}")
        elif isinstance(value, (list, tuple)):
            parts.append(f"{key}[{len(value)}]")
        else:
            parts.append(str(key))
    return ' '.join(parts)


class Command:
    """
    Class to represent a command to be processed.

    This class encapsulates all information needed to execute a command,
    including operation name, parameters, execution metadata, and authentication context.
    """
    def __init__(self,
                 operation: str,
                 parameters: Optional[Dict[str, Any]] = None,
                 request_id: Optional[str] = None,
                 context: Optional[Dict[str, Any]] = None,
                 version: str = "1.0") -> None:
        """
        Initialize a command.

        Args:
            operation: The name of the operation to execute
            parameters: Parameters to pass to the operation
            request_id: Unique identifier for the command (auto-generated if None)
            context: Execution context (tenant, user, permissions, etc.)
            version: API version string
        """
        self.operation = operation
        self.parameters = parameters or {}
        self.request_id = request_id or str(uuid.uuid4())
        # Empty rather than None: the dispatcher sets it on every command, and an
        # empty context is what clears the one left by the previous request.
        self.context = context or {}
        self.version = version

    @classmethod
    def from_json(cls, json_str: str) -> 'Command':
        """
        Create a command from a JSON string.

        Args:
            json_str: JSON string containing command data

        Returns:
            A new Command instance
        """
        import json
        data = json.loads(json_str)
        return cls.from_dict(data)

    def to_json(self) -> str:
        """
        Convert the command to a JSON string.

        Returns:
            JSON string representation of the command
        """
        import json
        return json.dumps(self.to_dict())

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Command':
        """
        Create a command from a dictionary.
        """
        return cls(operation=data.get("operation", ""),
                   parameters=data.get("parameters", {}),
                   request_id=data.get("request_id"),
                   context=data.get("context"),
                   version=data.get("version", "1.0"))

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert the command to a dictionary.
        """
        return {
            "operation": self.operation,
            "parameters": self.parameters,
            "request_id": self.request_id,
            "context": self.context,
            "version": self.version,
        }


# `context=` left unsaid in call(): the caller's own.
INHERIT: Any = object()


class CommandDispatcher:
    """
    Processes commands by routing them to registered endpoints.

    One command in, one result out, on the calling thread. Concurrency belongs
    to the web server (a thread per request); an operation that outlives a
    request belongs in a subprocess, where it can also be killed.
    """

    def __init__(self) -> None:
        """
        The endpoints are the registry of the process, read as it is at each
        call: the package's own (`auth`, `db`, `query`, `get_page` and the
        rest are decorated at import time) and those of the plugin modules.
        """
        self.endpoints: Dict[str, Callable] = _ENDPOINTS

    def _execute_command(self, command: Command) -> CommandResult:
        """
        Route a command to its endpoint and wrap whatever comes back.

        Args:
            command: The command to execute

        Returns:
            The result, always as a CommandResult. A refusal the endpoint
            raises (kitebase.errors) becomes its error envelope; anything else
            it raises becomes a 500 rather than escaping to the server.
        """
        # One line per request, and the traceback where it can be found again:
        # the client shows an error once and the dialog closes, the log is what
        # remains. Who listens is the application's choice (server_utils.
        # setup_logging); this only speaks. Parameter *names* at DEBUG, never
        # their values — a `db update` on a user carries the password.
        who = (command.context or {}).get('username') or '-'
        started = time.perf_counter()
        if _log.isEnabledFor(logging.DEBUG):
            _log.debug('%s by %s params=%s [%s]', command.operation, who,
                       _param_names(command.parameters), command.request_id)

        if command.operation not in self.endpoints:
            _log.warning("%s by %s: no such operation [%s]", command.operation, who,
                         command.request_id)
            return CommandResult(status="error",
                                 message=f"Operation '{command.operation}' not found",
                                 request_id=command.request_id,
                                 code=404)

        try:
            # Set the context before executing the function. Unconditional, and it
            # replaces the whole value: request threads are reused by the server's
            # pool, so anything left behind would be read by the next user.
            kitebase.context.replace(command.context)

            check_endpoint(command.operation, _ACCESS.get(command.operation, UNDECLARED))
            parameters = command.parameters
            for prepare in _PREPARE:
                parameters = prepare(parameters)
            # A work per request: what the endpoint says while it runs
            # (kitebase.notify) is kept under the request id, and closed here.
            with kitebase.notify.work(command.request_id):
                result_data = self.endpoints[command.operation](parameters)

            # An endpoint may either return its own envelope or a plain payload
            if isinstance(result_data, dict) and "status" in result_data:
                result = CommandResult(
                    status=result_data.get("status"),
                    data=result_data.get("data"),
                    message=result_data.get("message"),
                    request_id=command.request_id,
                    code=result_data.get("code", 200),
                    flow=result_data.get("$flow"),
                )
            else:
                result = CommandResult(
                    status="success",
                    data=result_data,
                    request_id=command.request_id
                )

        except Refusal as e:
            if isinstance(e, AccessDenied):
                _log.warning('%s by %s: denied %s [%s]', command.operation, who,
                             e.permission, command.request_id)
            else:
                _log.warning('%s by %s → %s %s: %s [%s]', command.operation, who,
                             type(e).__name__, e.code, e, command.request_id)
            return CommandResult(status="error", message=e.message, data=e.data,
                                 request_id=command.request_id, code=e.code,
                                 error_type=type(e).__name__)

        except Exception as e:
            _log.exception('%s by %s failed after %dms [%s]', command.operation, who,
                           (time.perf_counter() - started) * 1000, command.request_id)
            return CommandResult(
                status="error",
                message=str(e),
                request_id=command.request_id,
                code=500,
                error_type=type(e).__name__,
                traceback=_traceback.format_exc()
            )

        # An endpoint that refused (its own error envelope) is not a failure of
        # the server, but it is something the person who asked will report.
        level = logging.INFO if result.status == 'success' else logging.WARNING
        if level == logging.INFO and command.operation in _QUIET:
            level = logging.DEBUG
        _log.log(level, '%s by %s → %s %s in %dms [%s]', command.operation, who,
                 result.status, result.code, (time.perf_counter() - started) * 1000,
                 command.request_id)
        return result

    def call(self, operation: str, parameters: Optional[Dict[str, Any]] = None,
             context: Any = INHERIT) -> Dict[str, Any]:
        """
        Call an endpoint from the server's own code, and return its result.

        Through the same door as a request: the access check and the log line
        are the ones a client's call gets. It runs as whoever is asking now,
        the context of the caller, and leaves that context as it found it;
        `context=` names another one for the length of the call.

        Outside a request there is no caller: the endpoint runs with an empty
        context, and a guard decides what nobody may do.

        Args:
            operation: The name of the endpoint
            parameters: Its parameters
            context: The context to run it with, when not the caller's

        Returns:
            Dictionary with the command result
        """
        if context is INHERIT:
            context = kitebase.context.current()
        with kitebase.context.use(context):
            command = Command(operation, parameters, context=context)
            return self._execute_command(command).to_dict()

    def send(self, command_dict: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute a command and return its result: the entry of a request, which
        owns the context from here on. Server code calls `call()`.

        Args:
            command_dict: Dictionary representation of the command

        Returns:
            Dictionary with the command result
        """
        return self._execute_command(Command.from_dict(command_dict)).to_dict()
