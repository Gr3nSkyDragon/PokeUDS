"""The app in a window, for the tests: a real Flet session, so that its pages are drawn, compared and sent as in the app,
over a connection that counts what it is sent in place of the window's. The other page tests build their pages with no
window at all (``App(None)``), which shows neither what reaches it nor what fails on the way."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable, Iterator

import flet as ft
import msgpack
from flet.controls.base_control import BaseControl
from flet.controls.context import _context_page, context
from flet.messaging.connection import Connection
from flet.messaging.protocol import (Message, MessageAction, RegisterClientResponseBody,
                                     configure_encode_object_for_msgpack)
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub

from gui import shell


class Wire(Connection):
    """Packs each message as Flet's server does, which is also what tells Flet that a control has been sent."""

    def __init__(self) -> None:
        super().__init__()
        self.loop, self.executor = asyncio.get_running_loop(), ThreadPoolExecutor()
        self.pubsubhub = PubSubHub(loop=self.loop, executor=self.executor)
        self.page_url = "http://127.0.0.1/"
        self.sent = 0           # bytes

    def send_message(self, message: Message) -> None:
        self.sent += len(msgpack.packb([message.action, message.body],
                                       default=configure_encode_object_for_msgpack(BaseControl)))


class Window:
    """What a player does with the app: open a page, click, and look at what is there."""

    def __init__(self, width: int = 1280, height: int = 820, platform: str = "linux") -> None:
        self.wire = Wire()
        self.session = Session(self.wire)
        self.page = self.session.page
        self.session.apply_page_patch({"width": width, "height": height, "web": True, "route": "/", "platform": platform})
        self.wire.send_message(Message(MessageAction.REGISTER_CLIENT, RegisterClientResponseBody(
            session_id=self.session.id, page_patch=self.session.get_page_patch(), error="")))

    async def do(self, action: Callable[[], object]) -> int:
        """Run ``action`` as Flet runs an event's handler. -> the bytes it sent the window"""
        before = self.wire.sent
        _context_page.set(self.page)
        context.reset_auto_update()
        action()
        await self.session.after_event(self.page)
        return self.wire.sent - before

    async def open(self, key: str) -> int:
        """Open a page as its entry in the rail does. -> the bytes it sent"""
        return await self.do(lambda: self.shell.navigate(key))

    async def click(self, control: ft.Control) -> int:
        """-> the bytes it sent"""
        before = self.wire.sent
        await self.session.dispatch_event(control._i, "click", None)
        return self.wire.sent - before

    def controls(self, root: ft.Control | None = None) -> Iterator[ft.Control]:
        """Every control in ``root`` (the whole window), from the top down."""
        control = root or self.page
        yield control
        for field in dataclasses.fields(control):
            value = None if field.metadata.get("skip") else getattr(control, field.name, None)
            for child in value if isinstance(value, list) else (value,):
                if isinstance(child, BaseControl) and child is not control:
                    yield from self.controls(child)

    def texts(self, root: ft.Control | None = None) -> str:
        """The words on show, a line each."""
        return "\n".join(str(words) for control in self.controls(root) for name in ("value", "label", "content")
                         if isinstance(words := getattr(control, name, None), str))

    def button(self, words: str) -> ft.Control:
        return next(c for c in self.controls() if getattr(c, "content", None) == words and getattr(c, "on_click", None))

    async def until(self, seen: Callable[[], object], seconds: float = 10.0) -> None:
        """Wait for what a worker thread brings."""
        end = self.wire.loop.time() + seconds
        while not seen():
            assert self.wire.loop.time() < end, "it did not come"
            await asyncio.sleep(0.01)


class _Errors(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.seen: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.seen.append(logging.Formatter().format(record))


def in_window(use: Callable[[Window], Awaitable[None]], **kind) -> None:
    """Start the app in a window (``kind``: what ``Window`` takes) and ``use`` it. What fails in an event's handler or a worker's answer, which Flet only
    logs, fails the test."""
    async def run() -> None:
        window = Window(**kind)
        await window.do(lambda: setattr(window, "shell", shell.open_app(window.page)))
        await use(window)
        await asyncio.sleep(0)

    errors = _Errors()
    logging.getLogger().addHandler(errors)
    try:
        asyncio.run(run())
    finally:
        logging.getLogger().removeHandler(errors)
    assert not errors.seen, "\n".join(errors.seen)
