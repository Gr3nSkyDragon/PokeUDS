"""A Virtual Console trade end to end: UDS, the Pia session, the Game Boy engine, the output folder.

Modes, by what each side runs:

| our offer | the 3DS runs | mode | on the wire | we save |
|---|---|---|---|---|
| .pk1 | Red/Blue/Yellow | ``gen1`` | Gen 1 | .pk1 |
| .pk2 | Gold/Silver/Crystal | ``gen2`` | Gen 2, with mail | .pk2 (+ .mail if it holds mail) |
| .pk1 | Gold/Silver/Crystal in the Time Capsule | ``timecapsule`` (we are Gen 1) | Gen 1 | .pk1 |
| .pk2 | Red/Blue/Yellow | ``timecapsule`` (we are Gen 2) | Gen 1 | .pk2 as a Gen 2 game converts it, and the .pk1 |

Online (``online``, ``pokeuds.vc.online``): no offer of PokeUDS's own; it plays the partner far away's console to this
one, and nothing is written, since what the 3DS receives is the partner's own Pokemon.

Languages: PokeUDS speaks the blocks of the console's language family (international, Japanese, Korean;
pokeuds.vc.link, Languages). A queued Pokemon from a game of another language is carried over as Lorenzooone's
PokemonGB_Online_Trades does it (``gbpk.Record.in_language``): its structs as they are, its names in the console's
language; mail stays behind when the families differ. Korean Gold and Silver have no Generation 1 game, so no Time
Capsule trade.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import gbpk, screen, status
from ..games import vc as titles
from . import gbtext
from ..uds import BROADCAST_NODE, Role as UdsRole, Station
from ..util import mac_str
from . import link, pia
from .session import Config, Role, Session, State

log = logging.getLogger(__name__)
MAX_QUEUE = 6                           # a Game Boy party: the most one Trade Center session can offer
OTHER_FAMILY_GRACE = 3.0                # s the scan goes on after hearing only a title it cannot join
_UNSAFE = re.compile(r"[^\w\-]+")


def choose_mode(offer: gbpk.Record, partner_generation: int) -> link.LinkMode:
    if offer.generation == partner_generation:
        return link.GEN1 if offer.generation == 1 else link.GEN2
    return link.TIME_CAPSULE


def wire_offer(offer: gbpk.Record, mode: link.LinkMode) -> gbpk.Record:
    """What goes on the cable for our offer: a Gen 2 Pokemon crosses the Time Capsule as Gen 1."""
    if mode is link.TIME_CAPSULE and offer.generation == 2:
        return gbpk.gen2_to_gen1(offer)
    return offer


def host_application_data() -> bytes:
    # 16 bytes shaped like a retail host's: eight per-session bytes, 01, seven zeros (retail Blue and Silver hosts,
    # pokeuds scan, 2026-11-13). What the eight bytes mean, and whether a joining VC checks them, is not known.
    return os.urandom(8) + b"\x01" + bytes(7)


def describe_network(info) -> str:
    """A host network's NetworkInfo for the log: what a joining VC may check, side by side for a retail host (a
    join) and PokeUDS's own (a host)."""
    return (f"comm id {info.wlan_comm_id:08X}, id {info.id}, attributes 0x{info.attributes:04X}, update counter "
            f"{info.update_counter}, nodes {info.total_nodes}/{info.max_nodes}, channel {info.channel}, "
            f"application data {info.application_data.hex() or 'none'}")


class UnsupportedTitle(TimeoutError):
    """The only Virtual Console host heard is of a language family PokeUDS does not trade with yet. A TimeoutError,
    as nothing joinable was found: the command line and the app report it the same way, with this reason."""


def save(record: gbpk.Record, folder: Path, *, game: str, trade: int, stamp: str, suffix: str = "",
         language: str = "") -> Path:
    """Write a received record. ``language`` (the title it came from, when known) is kept in the name as
    ``<game>-<language>``, which the bank reads back (pokeuds.app.bank.received_language)."""
    folder.mkdir(parents=True, exist_ok=True)
    nick = _UNSAFE.sub("", record.nickname_text())[:12] or "unnamed"
    if language:
        game = f"{game}-{language}"
    path = folder / f"{stamp}_{game}_trade{trade}_{record.dex:03d}_{nick}_{record.ot_id:05d}{suffix}.{record.extension}"
    path.write_bytes(record.to_file())
    return path


@dataclass
class VcTrade:
    station: Station
    offer: gbpk.Record | None           # as the user gave it (.pk1 or .pk2): the first in the queue; None online
    output: Path
    trades: int | None = None           # default: one per queued Pokemon
    trainer_name: str = "POKEUDS"
    offer_mail: bytes = b""
    queue: list[gbpk.Record] = field(default_factory=list)       # the Pokemon offered after it, same format
    queue_mail: list[bytes] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)          # each offer's game language, in queue order ("" unknown)
    saved: list[Path] = field(default_factory=list)
    mode: link.LinkMode | None = None
    session: Session | None = None
    engine: link.TradeEngine | None = None
    partner_generation: int | None = None
    partner_title: titles.VcTitle | None = None     # the title joined; unknown when PokeUDS hosts
    host_title: titles.VcTitle | None = None        # the title PokeUDS stands in for when it hosts
    online: object | None = None        # a partner far away (``online.PartnerRemote``) instead of an offer
    _stamp: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S"))

    # -- the UDS part ---------------------------------------------------------------------------

    def join(self, seconds: float = 60.0, generation: int | None = None) -> None:
        """Find a VC host (of ``generation``, or either) whose language family PokeUDS speaks, and join it as
        node 2. A host of another family (a Japanese or Korean title) is never joined: its blocks differ, and the
        trade would be corrupted. Heard alone, it is named in the error (UnsupportedTitle)."""
        wanted = [generation] if generation else [1, 2]
        other_since: list[float] = []

        def title(beacon):
            return titles.title_of(beacon.info.wlan_comm_id)

        def fits(beacon) -> bool:
            t = title(beacon)
            return t is not None and t.generation in wanted and not self._why_not(t)

        def stop(beacon) -> bool:
            if fits(beacon):
                return True
            t = title(beacon)
            if t is not None and t.generation in wanted and not other_since:
                other_since.append(time.monotonic())        # a title we cannot join: a little longer for one we can
            return bool(other_since) and time.monotonic() - other_since[0] > OTHER_FAMILY_GRACE

        found = self.station.scan(seconds, until=stop)
        hosts = [b for b in found if fits(b)]
        if not hosts:
            others = [t for b in found if (t := title(b)) is not None and t.generation in wanted]
            if others:
                raise UnsupportedTitle(self._why_not(others[0]))
            raise TimeoutError("no Virtual Console host heard; choose the host option in the VC link menu")
        target = max(hosts, key=lambda b: b.rssi if b.rssi is not None else -100)
        self.partner_title = title = titles.title_of(target.info.wlan_comm_id)
        self.partner_generation = title.generation
        log.info("joining %s (%s) on channel %d%s", title.name, mac_str(target.host), target.channel,
                 "" if title.measured else "; its comm id is derived, not measured")
        log.info("its network: %s", describe_network(target.info))
        self.station.connect(target, titles.PASSPHRASE)
        self._open(Role.JOINER, target.info.application_data)

    def host(self, title: titles.VcTitle, partner_generation: int, seconds: float = 120.0) -> None:
        """Open a network as ``title`` and wait for the 3DS to join (traded on hardware; see session.py)."""
        if why := self._why_not(title):
            raise ValueError(why)
        appdata = host_application_data()
        self.host_title = title
        network = self.station.host(wlan_comm_id=title.comm_id, passphrase=titles.PASSPHRASE, channel=titles.CHANNEL,
                                    max_nodes=2, application_data=appdata, id_=titles.NETWORK_ID,
                                    attributes=titles.NETWORK_ATTRIBUTES)
        log.info("our network: %s", describe_network(network))
        self.partner_generation = partner_generation
        deadline = time.monotonic() + seconds
        while not any(p.connected for p in self.station.peers.values()):
            if time.monotonic() > deadline:
                raise TimeoutError(f"no console joined within {seconds:.0f} s")
            time.sleep(0.05)
        self._open(Role.HOST, appdata)

    @property
    def language(self) -> str:
        """The console's game language: the title joined or hosted as."""
        title = self.partner_title or self.host_title
        return title.language if title else "en"

    def _offers(self) -> tuple[list[gbpk.Record], list[bytes]]:
        """The queue in the console's language, with the mail that can go with it."""
        target = self.language
        family = gbtext.family_of(target)
        offers = [self.offer, *self.queue]
        mails = ([self.offer_mail, *self.queue_mail] + [b""] * len(offers))[:len(offers)]
        languages = (list(self.languages) + [""] * len(offers))[:len(offers)]
        out, out_mail = [], []
        for record, mail, language in zip(offers, mails, languages):
            source = language or {"jp": "jp", "kr": "kr"}.get(record.family, "en")
            moved = record.in_language(source, target)
            if moved is not record:
                log.info("%s is from a %s game: offered with %s names", record.describe(),
                         titles.LANGUAGES.get(source, source), titles.LANGUAGES.get(target, target))
            if mail and gbtext.family_of(source) != family:
                log.info("its mail stays behind: %s and %s games write mail differently",
                         titles.LANGUAGES.get(source, source), titles.LANGUAGES.get(target, target))
                mail = b""
            out.append(moved)
            out_mail.append(mail)
        return out, out_mail

    def _why_not(self, title: titles.VcTitle) -> str:
        """Why this queue cannot trade with ``title``; "" when it can."""
        if not title.supported:
            return titles.why_not(title)
        if title.family == "kr" and self.offer is not None and self.offer.generation == 1:
            return (f"{title.name} is heard, but Korean Gold and Silver have no Generation 1 game to meet in the Time "
                    "Capsule: offer a .pk2 to trade in their Trade Center.")
        return ""

    def _open(self, role: Role, application_data: bytes) -> None:
        self._held: list[int] = []           # the console's units not answered yet (an online block waits)
        self._unsent: list[int] = []         # answers the session could not take yet
        if self.online is not None:
            from .online import OnlineEngine

            family = gbtext.family_of(self.language)
            if hasattr(self.online, "family"):
                self.online.family = family          # its relay room is the console's language family's
            self.engine = OnlineEngine(self.partner_generation, self.online, family=family,
                                       on_trade=self._on_online_trade)
            self._open_session(role, application_data)
            log.info("VC online trade, %s: PokeUDS plays the partner's console", role.value)
            return
        self.mode = choose_mode(self.offer, self.partner_generation)
        if len([self.offer, *self.queue]) > MAX_QUEUE:
            raise ValueError(f"a Game Boy party holds {MAX_QUEUE} Pokemon: queue at most {MAX_QUEUE} for one session")
        if any(m.generation != self.offer.generation for m in self.queue):
            raise ValueError("a Virtual Console queue is all .pk1 or all .pk2 (they trade in different rooms)")
        family = gbtext.family_of(self.language)
        offers, mails = self._offers()
        party = link.Party(gbtext.trainer_name(self.trainer_name, self.language), self.offer.ot_id,
                           [wire_offer(m, self.mode) for m in offers],
                           mails if self.mode is link.GEN2 else [])
        self.engine = link.TradeEngine(self.mode, party, trades=self.trades, on_trade=self._on_trade, family=family)
        self._screen_offers = offers
        screen.offer(self._screen_game(), lambda: screen.of_gb(offers[0]))
        self._open_session(role, application_data)
        log.info("VC %s trade, %s, offering %s", self.mode.key, role.value,
                 ", then ".join(m.describe() for m in party.mons))

    def _open_session(self, role: Role, application_data: bytes) -> None:
        peer_node = 1 if role is Role.JOINER else 2
        # As host, every frame goes on the air as a broadcast, the ones for node 2 too, as a retail VC host's do (a
        # sniff of two retail consoles, 2026-10-04); as joiner, unicast to the host, which retail hosts take.
        on_air_broadcast = role is Role.HOST

        def send(frame: bytes, broadcast: bool) -> None:
            try:
                self.station.send(BROADCAST_NODE if broadcast else peer_node, pia.UDS_CHANNEL, frame,
                                  broadcast=broadcast or on_air_broadcast)
            except Exception as exc:
                log.debug("UDS send failed: %s", exc)

        self.session = Session(role, send, Config(name=self.trainer_name, application_data=application_data))
        self._role = role
        self._first_sent = False

    # -- the game part --------------------------------------------------------------------------

    def _screen_game(self) -> str:
        return {link.GEN1: "rby", link.GEN2: "gsc"}.get(self.mode, "timecapsule")

    def _on_trade(self, trade: link.Trade) -> None:
        n = len(self.engine.trades)
        game = self._screen_game()
        # Both said yes: the console's animation starts now. The next in the queue is on show once it is over.
        screen.traded(game, lambda: screen.of_gb(trade.received))
        offers = getattr(self, "_screen_offers", [])
        if n < len(offers) and self.engine.trades_left > 0:
            screen.offer(game, lambda r=offers[n]: screen.of_gb(r))
        language = self.language
        received = trade.received
        if self.mode is link.TIME_CAPSULE and self.offer.generation == 2:
            # We play a Gen 2 game: keep what arrived and what a Gen 2 game would make of it.
            self.saved.append(save(received, self.output, game=game, trade=n, stamp=self._stamp, language=language))
            received = gbpk.gen1_to_gen2(received)
        path = save(received, self.output, game=game, trade=n, stamp=self._stamp, language=language)
        self.saved.append(path)
        if trade.received_mail:
            mail = path.with_suffix(".mail")
            mail.write_bytes(trade.received_mail)
            self.saved.append(mail)
        print(f"[done] trade {n} complete: {received.describe()} -> {path}")
        status.emit("received", trade=n, path=str(path), summary=received.describe(), sent=trade.sent.describe(),
                    files=[str(f) for f in self.saved])

    def _on_online_trade(self, trade: link.Trade) -> None:
        """Online, the 3DS traded with the partner's console: nothing to keep, the partner's Pokemon is theirs."""
        n = len(self.engine.trades)
        summary = f"{trade.received.describe()} from {trade.partner_name}, for {trade.sent.describe()}"
        print(f"[done] trade {n} complete: {summary}")
        status.emit("received", trade=n, path="", summary=summary, sent=trade.sent.describe(), files=[])

    def run(self, seconds: float | None = None) -> None:
        """Drive the session until it closes, the trades are done and the partner leaves, or ``seconds`` pass."""
        clock0 = time.monotonic()
        now = lambda: int((time.monotonic() - clock0) * 1000)
        self.session.start(now())
        deadline = None if seconds is None else time.monotonic() + seconds
        while self.session.state is not State.CLOSED and self.station.role in (UdsRole.HOST, UdsRole.CLIENT):
            if deadline and time.monotonic() > deadline:
                break
            packet = self.station.recv(pia.UDS_CHANNEL, timeout=0.005)
            while packet is not None:
                self.session.receive(now(), packet.payload)
                packet = self.station.recv(pia.UDS_CHANNEL, timeout=0)
            self.step(now())
        if self.session.state is State.CLOSED:
            log.info("the VC session closed")
        log.info("VC session: %s; UDS: %s", self.session.counts(), self.station.stats_text())

    def step(self, now: int) -> None:
        session, engine = self.session, self.engine
        session.poll(now)
        self._report(session, engine)
        if self._role is Role.HOST and not self._first_sent and session.ready_to_start:
            # The host's first unit, EF, before the joiner's: its Start, which takes the joiner from the link menu
            # to the room. Only once the joiner has acked our system data, as the VC host does.
            self._first_sent = session.queue_unit(0xEF)
            if self._first_sent:
                log.info("VC session: sent the host's first game unit (EF): the console should leave the link menu")
        self._held += session.pop_units()
        while self._unsent and session.queue_unit(self._unsent[0]):
            self._unsent.pop(0)
        while self._held and not self._unsent:                 # joiner: unit k; host: unit k+1
            unit = self._held[0]
            reply = engine.respond(unit, self._held[1:]) if self.online is not None else engine.respond(unit)
            if reply is None:
                break                                          # held: the partner's block is not here yet
            self._held.pop(0)
            if not session.queue_unit(reply):
                self._unsent.append(reply)
        session.flush(now)

    def _report(self, session: Session, engine: link.TradeEngine) -> None:
        if session.state is not getattr(self, "_last_state", None):
            self._last_state = session.state
            status.emit("session", state=session.state.value)
        phase = engine.phase()
        if phase != getattr(self, "_last_phase", None):
            self._last_phase = phase
            status.emit("phase", phase=phase)
        if self.online is not None and engine.mode is not None and engine.mode is not self.mode:
            self.mode = engine.mode
            status.emit("mode", mode=self.mode.key)
        notes = getattr(self, "_notes", 0)
        for text in engine.log[notes:]:
            status.emit("note", text=text)
        self._notes = len(engine.log)
