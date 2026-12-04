"""Run both apps in one uvicorn process: private on :8000, share links on :8001.

One server with two listening sockets; requests are routed by the port they arrived on,
so the public port can never reach the API, the index or the docs.
"""

from __future__ import annotations

import socket

import uvicorn

from .main import app, public_app

PRIVATE_PORT = 8000
PUBLIC_PORT = 8001


async def dispatch(scope, receive, send):
    server = scope.get("server")
    target = public_app if server and server[1] == PUBLIC_PORT else app
    await target(scope, receive, send)


def main() -> None:
    ports = (PRIVATE_PORT, PUBLIC_PORT)
    config = uvicorn.Config(
        dispatch,
        proxy_headers=True,
        forwarded_allow_ips="*",
        server_header=False,
        lifespan="off",
    )
    print(f"[open-sites] listening on {', '.join(map(str, ports))}", flush=True)
    uvicorn.Server(config).run(sockets=[socket.create_server(("0.0.0.0", p)) for p in ports])


if __name__ == "__main__":
    main()
