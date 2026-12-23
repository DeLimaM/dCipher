# Package `web/http`

The only package that knows the HTTP server. It imports no other package.

## Serving a request

```mermaid
%% uml classes TB: HttpService ServiceHandler Router Route Access web/http/server.py | Request Response
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class HttpService
    class ServiceHandler {
        -log: Callable[[str], None] | None
        +serving(name, routes, access, log) Callable[..., ServiceHandler]$
        +log_message()
    }
    class Router {
        +check_method(method: str)
        +find(method, path) tuple[Route, tuple[str, ...]]
    }
    class Route {
        +method: str
        +pattern: str
        +handler: Callable[[Request], Response]
        +scope: str | None
        +match(path: str) tuple[str, ...] | None
    }
    class Access {
        +networks: tuple[Network, ...]
        +hosts: frozenset[str]
        +tokens: dict[str, frozenset[str]]
        +client_allowed(address: str) bool
        +host_allowed(host: str) bool
        +scopes(authorization: str) frozenset[str]
    }
    class web_http_server["http::server"] {
        <<module>>
        +write_response(handler, request, response)
    }
    class Request
    class Response
    HttpService ..> ServiceHandler : «use»
    ServiceHandler --> "1" Router : -router
    ServiceHandler --> "1" Access : -access
    ServiceHandler ..> web_http_server : «use»
    ServiceHandler ..> Request : «create»
    ServiceHandler ..> Response : «use»
    Router --> "*" Route : -routes
```

## Request, response, refusal

```mermaid
%% uml classes TB: Request Response ResponseCache HttpError Disconnected web/http/messages.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Request {
        +method: str
        +path: str
        +params: tuple[str, ...]
        +query: dict[str, list[str]]
        +headers: Message
        +client: str
        +started: float
        +stream: BinaryIO
        +body_read: bool
        +arg(name: str, default: str | None) str
        +int_arg(name, default, minimum) int
        +length(limit: int) int
        +body(limit: int) bytes
        +if_none_match() set[str]
        +accepts_gzip() bool
    }
    class Response {
        +body: bytes
        +status: HTTPStatus
        +content_type: str
        +etag: str
        +gz: bytes | None
        +headers: dict[str, str]
        +json(value, status, etag) Self$
        +text(body, etag, headers) Self$
        +hashed(body, content_type, level) Self$
        +revalidated_json(request, value) Self$
        +size() int
    }
    class ResponseCache {
        +max_bytes: int
        +fetch(key, compute) Response
    }
    class HttpError {
        +status: HTTPStatus
        +message: str
    }
    class Disconnected
    class web_http_messages["http::messages"] {
        <<module>>
        +content_tag(body: bytes) str
        +parse_networks(specs) tuple[Network, ...]
    }
    Request ..> HttpError : «create»
    Request ..> Disconnected : «use»
    Response ..> web_http_messages : «use»
    ResponseCache *--> "*" Response : -entries
```

Checks, in order: client address, `Host`, method, route, token.
