"""Run one app on two ports: plain HTTP for agents and tools, HTTPS for browsers (microphones need it). One process, so everyone shares one room."""
import asyncio
import os
import signal

import uvicorn

from .app import app


async def main():
    host, common = os.environ.get("CC_HOST", "127.0.0.1"), {"log_level": "warning", "ws_max_size": 262144}
    configs = [uvicorn.Config(app, host=host, port=int(os.environ.get("CC_PORT", "8094")), **common)]
    if os.environ.get("CC_TLS_CERT"):
        configs.append(uvicorn.Config(app, host=host, port=int(os.environ["CC_TLS_PORT"]), ssl_certfile=os.environ["CC_TLS_CERT"],
                                      ssl_keyfile=os.environ["CC_TLS_KEY"], lifespan="off", **common))
    servers = [uvicorn.Server(c) for c in configs]
    loop = asyncio.get_running_loop()

    def stop():
        for s in servers:
            s.should_exit = True

    for s in servers:
        s.install_signal_handlers = lambda: None  # older uvicorn
        s.capture_signals = __import__("contextlib").nullcontext  # one handler below stops both
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop)
    done, _ = await asyncio.wait([asyncio.create_task(s.serve()) for s in servers], return_when=asyncio.FIRST_COMPLETED)
    stop()  # if one port could not open, do not limp along on the other
    for t in done:
        t.result()
    if not all(s.started for s in servers):
        raise SystemExit("a port could not be opened")


if __name__ == "__main__":
    asyncio.run(main())
