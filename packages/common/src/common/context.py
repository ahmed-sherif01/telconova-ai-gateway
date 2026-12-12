from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
client_var: ContextVar[str | None] = ContextVar("client", default=None)


def get_request_id() -> str | None:
    return request_id_var.get()


def get_client() -> str | None:
    return client_var.get()
