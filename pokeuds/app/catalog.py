"""What the app offers per game: which files it takes, what a run does, and the command it runs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..games import vc as vc_titles
from .settings import Settings


def _host_titles(generation: int) -> tuple[str, ...]:
    """The Virtual Console titles PokeUDS can stand in for when it hosts: English first, then the other languages."""
    found = [t for t in vc_titles.TITLES.values() if t.generation == generation]      # every language family
    return tuple(t.key for t in sorted(found, key=lambda t: (t.language != "en", t.language)))


def host_title_label(key: str) -> str:
    """"Red" or "Gold (German)", for the Trade page's "PokeUDS stands in for"."""
    title = vc_titles.TITLES.get(key)
    if title is None:
        return key.title()
    game = key.split("-")[0].title()
    return game if title.language == "en" else f"{game} ({vc_titles.LANGUAGES[title.language]})"


@dataclass(frozen=True)
class Entry:
    key: str
    name: str
    group: str
    console: str                 # what the 3DS runs, shown to the user
    extensions: tuple[str, ...]
    join_steps: str              # what the player does on the 3DS when it hosts and PokeUDS joins
    host_steps: str              # ... when PokeUDS hosts
    complete: bool               # the whole trade is implemented (VC) or only the session (3DS games)
    host_titles: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    max_queue: int = 6           # the most one session trades: a Game Boy party; a 3DS game's boxes and party
    can_join: bool = True        # PokeUDS can join the console's session (not a DS's: see DS_NO_JOIN)


# Why the Trade page grays out Joins for the DS games. In DS multiplayer the host polls its clients (a CMD) and each
# client's answer has to start a SIFS, about 11 microseconds, after the poll ends: the DS's Wi-Fi hardware sends it on
# its own. The board hears a poll only once it is over and handed to its software, far later than that, so a DS host
# would count PokeUDS missing on every poll. Hosting works: the DS answers in time, and the board sends the host's
# acknowledgement itself (esp32-uds-bridge's NiFi host mode).
DS_NO_JOIN = ("Joins is disabled because of hardware limitations. Because of how a real DS communicates, an ESP32 "
              "can't communicate fast enough to join a real DS, but it can approximate the connection well enough to "
              "complete a trade if the DS requests from PokeUDS.")
# Gen 5's: there the DS that walks up hosts, so PokeUDS calls the DS instead (games/ds/gen5trade.py).
DS5_NO_JOIN = ("Joins is disabled because of hardware limitations. Because of how a real DS communicates, an ESP32 "
               "can't communicate fast enough to join a real DS, but it can approximate the connection well enough "
               "to complete a trade when PokeUDS calls the DS.")
DS_KEYS = ("dppt_hgss", "bw_b2w2")
DS_NAME_LIMIT = 7              # a Gen 4 trainer name
# The Debug page's simulated DSes (pokeuds.radio.demo_ds): --radio demo:<game> runs a DS trade without the board.
DS_DEMOS = ("diamond", "pearl", "platinum", "heartgold", "soulsilver")
DS5_DEMOS = ("black", "white", "black2", "white2")


def is_ds_demo(spec: str, entry_key: str = "") -> bool:
    """The radio is a simulated DS (``demo:platinum``, ``demo:white``...), which only the DS games trade with; with
    ``entry_key``, one of that game's generation."""
    kind, _, game = spec.partition(":")
    demos = DS5_DEMOS if entry_key == "bw_b2w2" else DS_DEMOS if entry_key else DS_DEMOS + DS5_DEMOS
    return kind == "demo" and game.lower() in demos


ENTRIES = (                    # the Trade page's order: Gen 6, Gen 7, the Virtual Console, then the DS

    Entry("xy", "X / Y", "Generation 6", "Pokemon X or Y", ("pk6",),
          "On the 3DS, open the PSS with local wireless on. PokeUDS trainer appears there: tap it and ask for a trade. PokeUDS answers and joins.",
          "On the 3DS, open the PSS with local wireless on. PokeUDS asks the first trainer it hears for a trade: accept it on the 3DS.",
          True, max_queue=31 * 30 + 6),
    Entry("oras", "Omega Ruby / Alpha Sapphire", "Generation 6", "Omega Ruby or Alpha Sapphire", ("pk6",),
          "On the 3DS, open the PSS with local wireless on. PokeUDS trainer appears there: tap it and ask for a trade. PokeUDS answers and joins.",
          "On the 3DS, open the PSS with local wireless on. PokeUDS asks the first trainer it hears for a trade: accept it on the 3DS.",
          True, max_queue=31 * 30 + 6),
    Entry("sm", "Sun / Moon", "Generation 7", "Sun or Moon", ("pk7",),
          "On the 3DS, open the Festival Plaza with local wireless on. PokeUDS appears among the guests: invite it to a Link Trade. PokeUDS accepts.",
          "On the 3DS, open the Festival Plaza with local wireless on. PokeUDS invites the first player it hears to a Link Trade: accept it on the 3DS.",
          True, max_queue=32 * 30 + 6),
    Entry("usum", "Ultra Sun / Ultra Moon", "Generation 7", "Ultra Sun or Ultra Moon", ("pk7",),
          "On the 3DS, open the Festival Plaza with local wireless on. PokeUDS appears among the guests: invite it to a Link Trade. PokeUDS accepts.",
          "On the 3DS, open the Festival Plaza with local wireless on. PokeUDS invites the first player it hears to a Link Trade: accept it on the 3DS.",
          True, max_queue=32 * 30 + 6),
    Entry("rby", "Red / Blue / Yellow", "Game Boy (Virtual Console)", "a Gen 1 VC game", ("pk1", "pk2"),
          "On the 3DS, choose Host in the VC link menu, then go to the Pokemon Center's Trade Center and sit at the table. PokeUDS joins.",
          'On the 3DS, choose Join in the VC link menu once PokeUDS is waiting, then go to the Trade Center and sit at the table.',
          True, _host_titles(1)),
    Entry("gsc", "Gold / Silver / Crystal", "Game Boy (Virtual Console)", "a Gen 2 VC game", ("pk2", "pk1"),
          "On the 3DS, choose Host in the VC link menu, then go to the Pokemon Center's Trade Center (or the Time Capsule for a .pk1) and sit at the table. PokeUDS joins.",
          'On the 3DS, choose Join in the VC link menu once PokeUDS is waiting, then go to the Trade Center (or the Time Capsule for a .pk1) and sit at the table.',
          True, _host_titles(2)),
    Entry("dppt_hgss", "DPPt / HGSS", "Nintendo DS", "a Gen 4 DS game (Diamond, Pearl, Platinum, HeartGold or SoulSilver)",
          ("pk4",), DS_NO_JOIN,
          "On the DS, go into the Union Room. PokeUDS's trainer appears there: "
          "talk to it and choose Trade.",
          True, can_join=False),
    Entry("bw_b2w2", "BW / B2W2", "Nintendo DS", "a Gen 5 DS game (Black, White, Black 2 or White 2)",
          ("pk5",), DS5_NO_JOIN,
          "On the DS, go into the Union Room and wait: PokeUDS's trainer calls your DS and asks it to trade, and the "
          "request shows up on the DS. Say yes. Don't walk up to PokeUDS's trainer yourself. A queue with fewer than "
          "three Pokemon is filled up with fodder. PokeUDS takes the first Pokemon your DS offers.",
          True, can_join=False),
)
BY_KEY = {e.key: e for e in ENTRIES}


@dataclass
class Offer:
    path: str
    summary: str
    problem: str = ""
    generation: int = 0
    dex: int = 0                 # for its sprite: species, form, shininess
    form: int = 0
    shiny: bool = False


def describe_offer(entry: Entry, path: str) -> Offer:
    """Load the file the user picked and say what it is, or why this game cannot take it."""
    offer = _describe_offer(entry, path)
    try:
        from .bank import parse

        parsed = parse(path)
        offer.dex, offer.form, offer.shiny = parsed.dex, parsed.form, parsed.shiny
    except (OSError, ValueError):
        pass
    return offer


def _describe_offer(entry: Entry, path: str) -> Offer:
    suffix = Path(path).suffix.lower().lstrip(".")
    try:
        if entry.key in DS_KEYS:
            from .. import species as names
            from .bank import parse

            generation = 4 if entry.key == "dppt_hgss" else 5
            if suffix not in entry.extensions:
                return Offer(path, Path(path).name, generation=generation,
                             problem=f"{entry.name} takes a .{entry.extensions[0]}, not a .{suffix or 'file without a suffix'}")
            try:
                record = parse(path)
            except ValueError as exc:            # its message names the file already
                return Offer(path, "", problem=str(exc), generation=generation)
            name = names.name(record.dex)
            nick = f" '{record.nickname}'" if record.nickname.upper() != name.upper() else ""
            return Offer(path, f"{name}{nick}, OT {record.ot}, ID {record.tid:05d}", generation=generation)
        if entry.key in ("rby", "gsc"):
            from .. import gbpk

            record = gbpk.load(path)
            offer = Offer(path, record.describe(), generation=record.generation)
            console_gen = 1 if entry.key == "rby" else 2
            if record.generation == 2 and console_gen == 1 and (problems := gbpk.gen1_compatible(record)):
                offer.problem = "Through the Time Capsule: " + "; ".join(problems)
            return offer
        from .. import pkx
        from ..games import get

        record = pkx.load(path)
        s = pkx.summary(record)
        from .. import species as names

        offer = Offer(path, f"{names.name(s.species)} '{s.nickname}', OT {s.ot_name}, PID {s.pid:08X}",
                      generation=get(entry.key).generation)
        try:
            pkx.check_format(record, get(entry.key).record)
        except ValueError as exc:
            offer.problem = str(exc)
        return offer
    except (OSError, ValueError) as exc:
        return Offer(path, "", problem=f"{Path(path).name}: {exc}" if suffix else str(exc))


def trade_mode(entry: Entry, offer: Offer) -> str:
    """How the trade will run, in words, for the VC games."""
    if entry.key == "rby":
        return "Gen 1 trade" if offer.generation == 1 else "Time Capsule: PokeUDS plays a Gen 2 game"
    if entry.key == "gsc":
        return "Gen 2 Trade Center, with mail" if offer.generation == 2 else "Time Capsule: PokeUDS plays a Gen 1 game"
    if entry.key == "bw_b2w2":
        return ("Union Room trade: PokeUDS calls the DS and asks; it offers three of the queue, and takes the DS's "
                "first offer")
    if entry.key in DS_KEYS:
        return "Union Room trade: PokeUDS hosts and the DS asks it for a trade"
    if entry.group == "Generation 6":
        return "PSS trade: PokeUDS offers right away and confirms as soon as the console does"
    if entry.complete:
        return "Festival Plaza Link Trade: PokeUDS offers right away and confirms as soon as the console does"
    return "Joins or hosts the session and records the console (the trade messages are not mapped yet)"


def profile_gaps(entry: Entry) -> list[str]:
    if entry.complete or entry.key in DS_KEYS:   # the DS games have no profile (a DS's link is not a UDS one)
        return []
    from ..games import profile

    return profile.load(entry.key).missing()


def online_ready(entry: Entry) -> bool:
    """Whether the game trades online and by Touch Trade (docs/online.md): the Virtual Console games, X/Y, ORAS,
    Sun/Moon, USUM and the DS games (for BW and B2W2 ``missing_for_start`` says they are not there yet)."""
    from ..online.trade import ROOMS

    return entry.key in ("rby", "gsc") or entry.key in DS_KEYS or (
        entry.key in ROOMS and (entry.group == "Generation 6" or entry.complete))


def command(entry: Entry, settings: Settings, *, offer: str | list[str], role: str, host_title: str = "",
            trades: int | None = None, verbose: bool = False, online: bool = False, touch: bool = False) -> list[str]:
    """The run for a trade; ``offer`` is one file or the trade queue in order (one trade each, unless ``trades``).
    ``online``: the partner's Pokemon is offered instead (no ``--offer``), in the settings' room code. ``touch``: a
    Touch Trade, the 3DS's own offer offered back (no ``--offer``)."""
    radio = settings.radio_spec()
    queue = [] if online or touch else [offer] if isinstance(offer, str) else list(offer)
    common = ["--radio", radio, *[x for path in queue for x in ("--offer", path)], "--output", settings.output,
              "--role", role, "--name", settings.trainer_name]
    if online:
        common += ["--online", *(["--online-code", settings.online_code.strip()] if settings.online_code.strip() else [])]
    elif touch:
        common += ["--touch-trade"]
    if settings.keys and not radio.startswith("demo"):
        common += ["--keys", settings.keys]
    args = (["-v"] if verbose else [])
    if entry.key in DS_KEYS:
        # PokeUDS hosts (the DS's Union Room) and offers the queue in order, or plays the partner's party (online)
        # or the DS's own (a Touch Trade); no console keys: a DS's link is open.
        code = settings.online_code.strip()
        mode = (["--online", *(["--online-code", code] if code else [])] if online else
                ["--touch-trade"] if touch else [])
        return args + ["ds", "trade", entry.key, "--radio", radio, *[x for path in queue for x in ("--offer", path)],
                       "--output", settings.output, "--name", (settings.trainer_name or "POKEUDS")[:DS_NAME_LIMIT],
                       *mode]
    if entry.key in ("rby", "gsc"):
        args += ["vc", "trade", *common, "--partner", "gen1" if entry.key == "rby" else "gen2"]
        if trades is not None:
            args += ["--trades", str(trades)]
        if role == "host":
            args += ["--as", host_title or entry.host_titles[0]]
        return args
    if (entry.group == "Generation 6" or entry.complete) and trades is not None:
        common += ["--trades", str(trades)]
    return args + ["trade", entry.key, *common]


def queue_problems(entry: Entry, queue: list[Offer]) -> list[str]:
    """What is wrong with the trade queue as a whole (each offer's own problem aside)."""
    problems = []
    if len(queue) > entry.max_queue:
        problems.append(f"{entry.name} trades at most {entry.max_queue} Pokemon in one session"
                        + (" (a Game Boy party)" if entry.key in ("rby", "gsc") else "")
                        + f": the queue holds {len(queue)}")
    if entry.key in ("rby", "gsc") and len({o.generation for o in queue if not o.problem}) > 1:
        problems.append("A Virtual Console queue is all .pk1 or all .pk2: they trade in different rooms")
    return problems


def ds_name_problem(name: str, entry_key: str = "dppt_hgss") -> str:
    """Why the DS games cannot show the trainer's name (Settings), or "": they show the first 7 letters, in their own
    character set (Gen 5's: UTF-16)."""
    from .. import pk45

    try:
        if entry_key == "bw_b2w2":
            from ..games.ds.gen5trade import encode_name

            encode_name((name or "POKEUDS")[:DS_NAME_LIMIT], 16)
        else:
            pk45.encode_g4((name or "POKEUDS")[:DS_NAME_LIMIT], DS_NAME_LIMIT + 1)
    except ValueError:
        return f"The DS games cannot show the trainer name {name!r}: choose another in Settings"
    return ""


def missing_for_start(entry: Entry, settings: Settings, offer: Offer | list[Offer] | None,
                      online: bool = False, touch: bool = False) -> list[str]:
    """Everything that stops a run from starting, in the words the app shows. ``offer``: one, or the queue; none is
    needed ``online``, where the partner's Pokemon is offered and PKHeX checks it, or in a Touch Trade (``touch``)."""
    problems = []
    if entry.key in DS_KEYS:
        # A DS's link is not encrypted, so the console keys (a 3DS's) do not matter here.
        queue = [] if offer is None else [offer] if isinstance(offer, Offer) else list(offer)
        if not entry.complete:
            problems.append(f"PokeUDS cannot trade in {entry.name} yet: the DS Union Room trade is not implemented")
            return problems + [o.problem for o in queue if o.problem] + queue_problems(entry, queue)
        spec = settings.radio_spec()
        if not spec.startswith("esp32") and not is_ds_demo(spec, entry.key):
            problems.append("A DS trade needs the ESP32 board: turn the USB Wi-Fi adapter or plugin radio off on the "
                            "Plugins page (or choose a simulated DS of this generation on the Debug page)")
        if entry.key == "bw_b2w2" and (online or touch):
            problems.append("BW / B2W2 trade from PokeUDS's queue for now: online and Touch Trade come later. Turn "
                            "the switch off")
        elif online:
            from .. import pkhex

            if pkhex.helper_path() is None:
                problems.append("An online trade checks the partner's Pokemon with PKHeX, which is not set up (Settings)")
        elif not touch:
            if not queue:
                problems.append("Choose a Pokemon to offer: from the bank, Build one, or a file")
            problems += [o.problem for o in queue if o.problem] + queue_problems(entry, queue)
            if entry.key == "bw_b2w2" and queue and len({Path(o.path) for o in queue}) < 3:
                from .. import pkhex

                if pkhex.helper_path() is None:
                    problems.append("BW / B2W2 offer three Pokemon: queue three, or set up PKHeX (Settings) so "
                                    "PokeUDS can make up the rest with fodder")
        if why := ds_name_problem(settings.trainer_name, entry.key):
            problems.append(why)
        return problems
    if is_ds_demo(settings.radio_spec()):
        problems.append("The simulated DS trades only in the DS games: choose a simulated 3DS on the Debug page, or "
                        "turn the demo radio off there")
    if not settings.radio_spec().startswith("demo") and (keys := settings.keys_problem()):
        problems.append(f"Console keys: {keys} (Settings)")
    if online or touch:
        from .. import pkhex

        if online and entry.key not in ("rby", "gsc") and pkhex.helper_path() is None:
            problems.append("An online trade checks the partner's Pokemon with PKHeX, which is not set up (Settings)")
        for gap in profile_gaps(entry):
            problems.append(f"profiles/{entry.key}.toml has no {gap.split('.')[-1]} yet (needs captures)")
        return problems
    queue = [] if offer is None else [offer] if isinstance(offer, Offer) else list(offer)
    if not queue:
        problems.append("Choose a Pokemon to offer: from the bank, Build one, or a file")
    for one in queue:
        if one.problem:
            problems.append(one.problem)
    problems += queue_problems(entry, queue)
    for gap in profile_gaps(entry):
        problems.append(f"profiles/{entry.key}.toml has no {gap.split('.')[-1]} yet (needs captures)")
    return problems
