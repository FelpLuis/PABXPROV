"""Cliente assíncrono mínimo para o Asterisk Manager Interface (AMI).

- Reconecta automaticamente.
- send_action() aguarda a resposta pelo ActionID.
- send_list_action() coleta os eventos de listas (EventList: start ... Complete).
- Handlers de eventos registrados via on_event().
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger("pabx.ami")

Message = dict[str, Any]
Handler = Callable[[Message], Awaitable[None] | None]


def parse_message(raw: str) -> Message:
    msg: Message = {}
    for line in raw.split("\r\n"):
        if ": " in line:
            k, v = line.split(": ", 1)
        elif line.endswith(":"):
            k, v = line[:-1], ""
        else:
            continue
        if k in msg:  # chaves repetidas (ex.: Variable) viram lista
            if not isinstance(msg[k], list):
                msg[k] = [msg[k]]
            msg[k].append(v)
        else:
            msg[k] = v
    return msg


def build_message(action: str, fields: list[tuple[str, Any]]) -> bytes:
    lines = [f"Action: {action}"]
    for k, v in fields:
        if v is None:
            continue
        clean = str(v).replace("\r", " ").replace("\n", " ")
        lines.append(f"{k}: {clean}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


class AMIClient:
    def __init__(self, host: str, port: int, username: str, secret: str):
        self.host, self.port, self.username, self.secret = host, port, username, secret
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._ids = itertools.count(1)
        self._pending: dict[str, asyncio.Future] = {}
        self._lists: dict[str, list[Message]] = {}
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._connected = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._closing = False
        self.loop: asyncio.AbstractEventLoop | None = None

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def on_event(self, name: str, handler: Handler) -> None:
        """name='*' recebe todos os eventos."""
        self._handlers[name].append(handler)

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run(), name="ami")

    async def stop(self) -> None:
        self._closing = True
        if self._writer:
            self._writer.close()
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        delay = 1
        while not self._closing:
            try:
                await self._connect()
                delay = 1
                await self._read_loop()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("AMI desconectado: %s (reconectando em %ss)", exc, delay)
            self._connected.clear()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("AMI desconectado"))
            self._pending.clear()
            self._lists.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _connect(self) -> None:
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=10
        )
        banner = await self._reader.readline()
        log.info("AMI conectado: %s", banner.decode().strip())
        self._writer.write(
            build_message("Login", [("Username", self.username), ("Secret", self.secret), ("ActionID", "login")])
        )
        await self._writer.drain()
        raw = await self._reader.readuntil(b"\r\n\r\n")
        resp = parse_message(raw.decode(errors="replace"))
        if resp.get("Response") != "Success":
            raise ConnectionError(f"Falha no login AMI: {resp.get('Message')}")
        self._connected.set()

    async def _read_loop(self) -> None:
        assert self._reader
        while True:
            raw = await self._reader.readuntil(b"\r\n\r\n")
            msg = parse_message(raw.decode(errors="replace"))
            await self._dispatch(msg)

    async def _dispatch(self, msg: Message) -> None:
        action_id = msg.get("ActionID")
        if "Response" in msg and action_id in self._pending:
            if msg.get("EventList") == "start":
                self._lists[action_id] = []
                self._lists[action_id].append(msg)
                return
            fut = self._pending.pop(action_id)
            if not fut.done():
                fut.set_result(msg)
            return
        if "Event" in msg:
            if action_id in self._lists:
                self._lists[action_id].append(msg)
                if msg.get("EventList") == "Complete":
                    events = self._lists.pop(action_id)
                    fut = self._pending.pop(action_id, None)
                    if fut and not fut.done():
                        fut.set_result(events)
                return
            for handler in self._handlers.get(msg["Event"], []) + self._handlers.get("*", []):
                try:
                    result = handler(msg)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:  # noqa: BLE001
                    log.exception("Erro no handler do evento %s", msg.get("Event"))

    async def send_action(self, action: str, fields: list[tuple[str, Any]] | None = None, timeout: float = 10) -> Message:
        await asyncio.wait_for(self._connected.wait(), timeout=timeout)
        action_id = f"pabx-{next(self._ids)}"
        fut = asyncio.get_running_loop().create_future()
        self._pending[action_id] = fut
        assert self._writer
        self._writer.write(build_message(action, [*(fields or []), ("ActionID", action_id)]))
        await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(action_id, None)

    async def send_list_action(
        self, action: str, fields: list[tuple[str, Any]] | None = None, timeout: float = 10
    ) -> list[Message]:
        """Retorna os eventos da lista (sem a resposta inicial nem o evento Complete)."""
        result = await self.send_action(action, fields, timeout)
        if isinstance(result, dict):  # erro ou lista vazia sem EventList
            if result.get("Response") == "Error":
                raise RuntimeError(result.get("Message", "Erro AMI"))
            return []
        return [m for m in result if "Event" in m and m.get("EventList") != "Complete"]

    async def command(self, cli: str) -> str:
        resp = await self.send_action("Command", [("Command", cli)])
        out = resp.get("Output", "")
        return "\n".join(out) if isinstance(out, list) else out

    async def reload(self, module: str | None = None) -> Message:
        return await self.send_action("Reload", [("Module", module)] if module else [])

    def run_sync(self, coro: Awaitable, timeout: float = 15):
        """Executa uma corrotina no loop do AMI a partir de uma thread (rotas síncronas)."""
        if not self.loop:
            raise ConnectionError("AMI não iniciado")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


_client: AMIClient | None = None


def get_ami() -> AMIClient | None:
    return _client


def set_ami(client: AMIClient | None) -> None:
    global _client
    _client = client
