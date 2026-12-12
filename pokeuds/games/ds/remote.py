"""Who PokeUDS plays to a DS in the trade room, when it is not PokeUDS's own queue: the DS itself (a Touch Trade) or a
player far away (an online trade). docs/online.md, The DS games.

A Gen 4 trade room swaps whole parties before anyone picks, as a Game Boy cable trade does, so both work as the
Virtual Console's do (``pokeuds.vc.online``): what the DS sends (its party, its pick, its answer, its quit) goes to a
``Remote``, and what PokeUDS's trainer does in the room comes from the remote's partner (``gen4trade.Session``):

- **the party**: the partner's whole party is PokeUDS's party in the room, each Pokemon checked first (``checker``);
  one that fails is left out, and the partner is told why.
- **the pick**: once the partner picks, PokeUDS's cursor goes to that Pokemon and says it chose.
- **the answer**: PokeUDS says yes once the DS and the partner both have; a no from either sends both back to choose.
- **quit**: either leaving the room makes the other leave it too.

Blocks (each round of trades, one per completed trade): ``party`` (the trade room's 1424-byte party struct, as the DS
sent it), ``pick`` ([n, slot]: the DS's n-th pick this round, in its own party), ``answer`` ([n, status]: 3 yes or
4 no, to pick n) and ``quit`` ([1]).

A Gen 5 trade room (BW, B2W2; ``gen5trade.Session``) does not swap parties: each side puts three Pokemon on offer and
picks one of the other's. So there the partner's three offers are PokeUDS's, and the Pokemon PokeUDS picks is the one
of the DS's offers that the partner's DS picked. Its blocks (``SIZES5``): ``offers`` (three 220-byte encrypted party
records, zeros where the DS offers nothing), ``choice`` ([1] trade, [2] leave the room), ``pick`` ([n, slot]: the
DS's n-th pick this round, one of the partner's offers, 0-2), ``answer`` ([n, phase]: 0x0D yes or 0x0E no, to pick n)
and ``quit`` ([1]).
"""

from __future__ import annotations

import logging
from typing import Protocol

from ... import pk45, status

log = logging.getLogger(__name__)

PARTY_STRUCT = 8 + 6 * 236
SIZES = {"party": PARTY_STRUCT, "pick": 2, "answer": 2, "quit": 1}
GEN5_RECORD = 220
SIZES5 = {"offers": 3 * GEN5_RECORD, "choice": 1, "pick": 2, "answer": 2, "quit": 1}
# The relay room per game: the DS games that trade with each other locally meet there.
ROOMS = {"dppt_hgss": "gen4", "bw_b2w2": "gen5"}
BLOCKS = {"dppt_hgss": SIZES, "bw_b2w2": SIZES5}
GENERATIONS = {"dppt_hgss": 4, "bw_b2w2": 5}


class Remote(Protocol):
    """The partner in the trade room, as ``gen4trade.Session`` sees it."""

    def ready(self) -> bool:
        """A partner is there to trade with (the Union Room's trade proposal waits for one)."""

    def send(self, key: str, data: bytes) -> None:
        """What the DS sent this round: ``party``, ``pick``, ``answer`` or ``quit``."""

    def get(self, key: str) -> bytes | None:
        """What the partner sent under ``key`` this round, or None."""

    def next_round(self) -> None:
        """A trade completed: what either side sends next belongs to the next one."""

    def refuse(self, reason: str) -> None:
        """Tell the partner some of its Pokemon will not be shown to this DS, and why."""

    def gone(self) -> str:
        """Why the partner is no longer there, or ""."""

    def close(self, reason: str = "") -> None:
        ...

    # Optional: ``offered(what)``, what the partner offers now ("" once it no longer does), for the app's session
    # panel (``PartnerRemote``).


class MirrorRemote:
    """``Remote`` for a Touch Trade: the partner is the DS itself. Its party comes back as PokeUDS's, its pick as
    PokeUDS's pick and its answer as PokeUDS's answer, so it trades each Pokemon for itself and a trade evolution
    (Kadabra, Machoke, Graveler, Haunter; the held-item ones, Onix with a Metal Coat and the like) happens on the DS.
    Nothing is kept, and no relay is used."""

    def __init__(self) -> None:
        self.box: dict[tuple[int, str], bytes] = {}
        self.round = 0

    def ready(self) -> bool:
        return True

    def send(self, key: str, data: bytes) -> None:
        self.box[(self.round, key)] = bytes(data)

    def get(self, key: str) -> bytes | None:
        return self.box.get((self.round, key))

    def next_round(self) -> None:
        self.round += 1
        self.box = {k: v for k, v in self.box.items() if k[0] >= self.round}

    def refuse(self, reason: str) -> None:
        log.warning("touch trade: the DS's own party fails the checks: %s", reason)

    def gone(self) -> str:
        return ""

    def close(self, reason: str = "") -> None:
        pass


class PartnerRemote:
    """``Remote`` over the relays: a ``link.Partner`` in the game's room (``ROOMS``), started at once, since the room
    is known before the DS comes (``partner_factory(room, sizes)`` in tests)."""

    def __init__(self, game: str = "dppt_hgss", code: str = "", name: str = "", say=None, partner_factory=None) -> None:
        room, sizes = ROOMS[game], dict(BLOCKS[game])
        if partner_factory is not None:
            self.partner = partner_factory(room, sizes)
            return
        from ... import __version__
        from ...online.link import Partner

        self.partner = Partner(room, code, name=name, app=__version__, say=say, shared_sizes=sizes)
        self.partner.start()

    def ready(self) -> bool:
        return self.partner.paired

    def send(self, key: str, data: bytes) -> None:
        self.partner.share(key, data)

    def get(self, key: str) -> bytes | None:
        with self.partner.lock:
            return self.partner.theirs().shared.get(key)

    def next_round(self) -> None:
        self.partner.done()

    def refuse(self, reason: str) -> None:
        self.partner.refuse(reason)

    def offered(self, what: str) -> None:
        """What the partner's DS offers now, or "": an ``online`` status event (the session panel's "Their DS
        offers ...")."""
        p = self.partner
        name = p.peer_name or "the partner"
        status.emit("online", state=p.state, partner=p.peer_name, offer=what,
                    **({"text": f"{name} offers {what}"} if what else {}))

    def gone(self) -> str:
        if self.partner.state in ("lost", "closed"):
            return self.partner.ended or "the partner left"
        return ""

    def close(self, reason: str = "the trade ended") -> None:
        self.partner.close(reason)


def checker(game: str = "dppt_hgss"):
    """-> check(record) -> (the reason it is refused or None, what it is), for each of an online partner's Pokemon
    (the encrypted party record the games send: 236 bytes in Gen 4, 220 in Gen 5). As for the 3DS games
    (``pokeuds.online.trade.checker``): a record PKHeX cannot read is refused, as is one holding something the games
    never released; any other legality flag reaches the player with the record."""
    gen = GENERATIONS[game]

    def check(record: bytes):
        try:
            data = pk45.plain(record, gen)
        except ValueError as exc:
            return f"it is not a Generation {gen} Pokemon ({exc})", ""
        if len(data) != pk45.PARTY_SIZES[gen]:
            return "it is not a party Pokemon", ""
        s = pk45.summary(data, gen)
        if not 1 <= s.species <= pk45.MAX_SPECIES[gen]:
            return f"species {s.species} is not in the Generation {gen} games", ""
        from ... import pkhex, species

        try:
            built = pkhex.shared().check(game, data[:pk45.STORED_SIZE])
        except pkhex.HelperMissing:
            return "PKHeX is not set up in the receiver's PokeUDS, so it cannot check a Pokemon", ""
        except (ValueError, RuntimeError, OSError) as exc:
            return f"PKHeX could not read it ({exc})", ""
        what = f"{s.nickname or species.name(s.species)} Lv {s.level} [species {s.species}{' shiny' if s.shiny else ''}]"
        report = [line.strip() for line in str(built.report).splitlines() if line.strip()]
        unreleased = [line for line in report if "unreleased" in line.lower()]
        if unreleased:
            return f"PKHeX finds something the games never released ({unreleased[0]})", ""
        if not built.legal:
            what += f" (PKHeX flags it: {report[0] if report else 'not legal'})"
        return None, what
    return check
