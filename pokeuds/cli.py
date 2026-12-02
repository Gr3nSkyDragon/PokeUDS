"""Command line: ``python -m pokeuds <command>``.

    probe    check that the radio answers
    scan     list UDS networks on the air (any 3DS game), with their decrypted node lists
    sniff    decrypt a session between two other consoles into a transcript
    analyze  summarize an Azahar log or a sniff transcript, and find Pokemon inside
    pkx      show a .pk6/.pk7 (or .ek6/.ek7) file
    vc       Virtual Console Gen 1/2: trade, show or convert a .pk1/.pk2
    trade    trade with a retail console (xy, oras, sm, usum), joining or hosting
    ds       a Gen 4 DS trade (Diamond, Pearl, Platinum, HeartGold, SoulSilver) in the Union Room, PokeUDS hosting
    board    ESP32 boards (S3, C3, C6, S2; alpha: classic): list, check, or install esp32-uds-bridge 2.1-uds (included)
    build    build a legal Pokemon with PKHeX (docs/pkhex.md)
    pkhex    PKHeX in a source tree: status, build
    plugins  installed plugins: list, install, remove, enable, disable; plugin run TOOL -- ARGS
    gift     Mystery Gift cards: list PKHeX's, show a .wc6/.wc7, make its Pokemon, build a custom card, and
             send one over local wireless (Gen 6/7 to a 3DS, Gen 4/5 to a DS)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import pkx, status
from .util import mac_str, parse_hex, parse_mac, random_mac

log = logging.getLogger(__name__)


def _add_radio(p: argparse.ArgumentParser) -> None:
    p.add_argument("--radio", default="esp32",
                   help="esp32[:PORT] (an ESP32 board, found by USB id) or ldnd[:PIPE] (USB adapter via ldnd.exe 0.0.5)")
    p.add_argument("--mac", type=parse_mac, help="MAC address to use on the air (default: random, locally administered)")
    p.add_argument("--channel", type=int, default=11, help="starting channel")


def _add_keys(p: argparse.ArgumentParser, required: bool = True) -> None:
    p.add_argument("--keys", required=False,
                   help="aes_keys.txt holding the keyslot 0x2D key (default: the app's Settings; not needed with --radio demo)")
    p.set_defaults(keys_required=required)


def _safe_output() -> None:
    """Printing a trainer's name never stops a trade: a console's name can be anything (full-width letters, music
    notes), and output sent to a file on Windows is cp1252, which raised on them mid-session. Output to a file or pipe
    is UTF-8; a console keeps its encoding and shows what it cannot as ``?``."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            if stream.isatty():
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def _settings_keys() -> str:
    from .app.settings import Settings

    try:
        return Settings.load().keys
    except Exception:  # pragma: no cover - a damaged settings file
        return ""


def _uds_key(path: str | None, radio: str = "") -> bytes | None:
    if radio.startswith("demo"):
        from .radio.demo import DEMO_KEY

        return DEMO_KEY            # the simulated console's; no console key is involved
    if not path:
        return None
    if not Path(path).expanduser().is_file():
        raise SystemExit(f"--keys {path}: no such file (give the full path to your aes_keys.txt, or set it in the app's "
                         "Settings)")
    from .keys import KeyFile

    return KeyFile.load(path).uds_key()


def _offer_file(path: str) -> str:
    """The offer file: as given, else the file of that name in the received folder or the bank (a bare name is read
    from the folder the command runs in, which is rarely where the Pokemon is)."""
    if Path(path).expanduser().is_file():
        return path
    from .app import bank
    from .app.settings import Settings

    if Path(moved := bank.current_path(Path(path).expanduser())).is_file():
        return moved                    # a bank record saved before the bank was sorted into generation folders
    settings = Settings.load()
    name = Path(path).name
    for folder in (settings.output, settings.bank or str(bank.default_folder())):
        candidate = Path(bank.current_path(Path(folder).expanduser() / name))     # in the bank: its generation folder
        if folder and candidate.is_file():
            print(f"using {candidate}", file=sys.stderr)
            return str(candidate)
    raise SystemExit(f"--offer {path}: no such file here ({Path.cwd()}), in the received folder or in the bank; give "
                     "its full path")


def cmd_probe(args) -> int:
    from .radio import open_radio

    # A radio that is not there or does not answer is the answer here, not a crash: its reason is the last line,
    # which the Trade page's Check shows.
    try:
        radio = open_radio(args.radio)
    except (RuntimeError, OSError) as exc:
        print(exc)
        return 1
    try:
        radio.start(args.channel, args.mac or random_mac())
        print(f"OK: {radio.describe()}")
    except (RuntimeError, OSError) as exc:      # TimeoutError is an OSError: the board stopped answering
        print(f"{radio.describe()} opened but did not start: {exc}")
        return 1
    finally:
        radio.close()
    return 0


def _print_beacon(b) -> None:
    info = b.info
    names = ", ".join(f"{n.network_node_id}:{n.name or '?'}" for n in (b.nodes or []) if not n.empty())
    print(f"{mac_str(b.host)} ch {b.channel:>2} rssi {b.rssi if b.rssi is not None else '?':>4}  "
          f"comm {info.wlan_comm_id:08X} id {info.id} attr 0x{info.attributes:04X} net {info.network_id:08X}  "
          f"nodes {info.total_nodes}/{info.max_nodes} [{names or ('undecryptable' if b.nodes is None else '-')}]  "
          f"appdata {len(info.application_data)} B{'' if b.sha1_valid else ' (bad SHA-1)'}")
    if info.application_data:
        print(f"    appdata {info.application_data.hex()}")


def cmd_scan(args) -> int:
    from .radio import open_radio
    from .uds import Station

    station = Station(open_radio(args.radio), args.mac or random_mac(), None)
    seen: dict = {}
    first: dict = {}
    began = time.monotonic()

    def heard(b):
        key = (b.host, b.info.network_id, b.info.total_nodes, b.info.application_data)
        if key not in seen:
            seen[key] = b
            first[key] = round(time.monotonic() - began, 3)
            _print_beacon(b)

    station.on_beacon = heard
    station.start(args.channel)
    try:
        print(f"scanning {args.seconds:.0f} s on channels 1, 6, 11 ...")
        station.scan(args.seconds, wlan_comm_id=args.comm_id)
    except KeyboardInterrupt:
        pass
    finally:
        station.close()
    if args.json:
        Path(args.json).write_text(json.dumps([
            {"host": mac_str(b.host), "channel": b.channel, "wlan_comm_id": b.info.wlan_comm_id, "id": b.info.id,
             "network_id": b.info.network_id, "total_nodes": b.info.total_nodes, "max_nodes": b.info.max_nodes,
             "update_counter": b.info.update_counter, "attributes": b.info.attributes, "first_heard_s": first[k],
             "application_data": b.info.application_data.hex(),
             "nodes": [{"node": n.network_node_id, "name": n.name, "fcs": n.friend_code_seed} for n in (b.nodes or [])]}
            for k, b in seen.items()], indent=2))
    print(f"{len({k[0] for k in seen})} host(s) heard")
    return 0


def _profile_passphrase(args) -> tuple[bytes, int | None]:
    if args.passphrase:
        return parse_hex(args.passphrase), args.comm_id
    if args.game:
        from .games import profile

        prof = profile.load(args.game, args.profile)
        if not prof.passphrase:
            raise SystemExit(f"{prof.source} has no passphrase_hex yet; pass --passphrase (docs/captures.md)")
        return prof.passphrase, args.comm_id or prof.wlan_comm_id
    raise SystemExit("give --passphrase HEX or --game GAME")


def cmd_sniff(args) -> int:
    from .capture.transcript import Message
    from .radio import open_radio
    from .uds.sniffer import Sniffer

    passphrase, comm_id = _profile_passphrase(args)
    radio = open_radio(args.radio)
    radio.start(args.channel, args.mac or random_mac())
    sniffer = Sniffer(radio, _uds_key(args.keys), passphrase, wlan_comm_id=comm_id)
    out = open(args.out, "w", encoding="utf-8") if args.out else None
    count = 0

    def network(b):
        print(f"network: ", end="")
        _print_beacon(b)
        radio.set_channel(b.channel)
        radio.watch(b.host)

    def packet(p):
        nonlocal count
        if p.kind == "securedata" and p.packet and not p.packet.management:
            msg = Message(count, p.time, p.role, p.packet.channel, p.packet.sequence, p.packet.src_node,
                          p.packet.dest_node, p.packet.payload, "pokeuds-sniff")
            count += 1
            print(f"{p.role:>6} ch {msg.channel} {msg.src_node}->{msg.dest_node} seq {msg.sequence:5} "
                  f"{len(msg.payload):4} B  {msg.payload[:24].hex()}")
            if out:
                out.write(json.dumps({**msg.to_json(), "retry": p.retry, "pn": p.pn}) + "\n")
                out.flush()
        elif p.kind.startswith("eapol"):
            print(f"{p.role:>6} {p.kind} from {mac_str(p.transmitter)}")

    sniffer.on_network = network
    print("sniffing; start the trade on both consoles (Ctrl+C to stop)")
    try:
        sniffer.run(packet, args.seconds)
    except KeyboardInterrupt:
        pass
    finally:
        radio.close()
        if out:
            out.close()
    print(f"{count} game messages, {sniffer.ccmp_failures} CCMP failures")
    return 0


def cmd_analyze(args) -> int:
    from .capture import transcript

    messages, facts = transcript.load(args.capture)
    print(transcript.summarize(messages))
    if facts.passphrases:
        print("passphrase candidates (profiles/<game>.toml network.passphrase_hex):")
        for value in sorted(facts.passphrases):
            print(f"    {value}")
    if facts.wlan_comm_ids:
        print("wlan comm ids: " + ", ".join(f"0x{c:08X}" for c in sorted(facts.wlan_comm_ids)))
    for hosted in facts.hosting:
        print("hosted network: " + ", ".join(f"{k}={v}" for k, v in hosted.items()
                                             if k in ("wlanCommId", "id", "channel", "maxNodes", "applicationDataSize")))
    from .capture import nex as nexcap
    from .games.gen6 import wire as gen6wire

    decoded = nexcap.decode(messages)
    if decoded.packets:
        for line in nexcap.summarize(decoded, flow=args.flow):
            print(line)
    shown = set()
    for stamp, who, data in facts.beacons:
        player = gen6wire.parse_pss_beacon(data)
        key = (who, data)
        if key in shown:
            continue
        shown.add(key)
        if player is not None:
            # Idle beacons keep other values where a request names its partner, so only a request says who.
            state = f"asks {player.partner_id.hex()} for a trade" if player.request else f"partner field {player.partner_id.hex()}"
            print(f"PSS beacon ({who}, t={stamp}): {player.name}, PSS id {player.pss_id.hex()}, {state}")
        elif args.flow:
            print(f"beacon application data ({who}, t={stamp}): {data.hex()}")
    for record in transcript.find_pokemon(messages):
        s = record.summary
        m = messages[record.message]
        print(f"Pokemon in message {record.message} ({m.direction}, channel {m.channel}) at offset {record.offset}: "
              f"{record.size} B, species {s.species}, '{s.nickname}', OT '{s.ot_name}', PID {s.pid:08X}")
        if args.extract:
            folder = Path(args.extract)
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"msg{record.message}_{s.species:03d}_{s.pid:08X}.{pkx.guess_format(record.record).extension}"
            target.write_bytes(pkx.to_stored(record.record))
            print(f"    -> {target}")
    from .capture import vc as vccap

    streams = vccap.unit_streams(messages)
    for direction, stream in streams.items():
        print(f"VC game stream ({direction}): {len(stream)} Game Boy bytes, starting {bytes(stream[:16]).hex(' ')}")
    for found in vccap.find_parties(streams):
        print("    " + vccap.describe(found))
    if args.out:
        transcript.write_jsonl(messages, args.out)
        print(f"transcript written to {args.out}")
    return 0


def cmd_pkx(args) -> int:
    record = pkx.load(args.file)
    s = pkx.summary(record)
    from .games import VERSION_NAMES

    version = VERSION_NAMES.get(s.version, f"version {s.version}")
    print(f"species {s.species}  nickname '{s.nickname}'  OT '{s.ot_name}' {s.tid:05d}/{s.sid:05d}  "
          f"PID {s.pid:08X}  EC {s.encryption_constant:08X}  language {s.language}  from {version}"
          f"{'  shiny' if s.shiny else ''}{'  egg' if s.is_egg else ''}")
    print(f"checksum valid, {len(record)} bytes")
    return 0


def cmd_trade(args) -> int:
    from .games import get, profile
    from .games.trade import LocalTrade, ProtocolNotMapped
    from .radio import open_radio
    from .uds import Station

    game = get(args.game)
    from . import plugins

    online = _online_setup(args, game)
    offers = []
    args.offer = [_offer_file(p) for p in args.offer or []]
    for path in args.offer:                       # the trade queue, in order
        offer = pkx.load(path)
        try:
            offer = plugins.edit_offer(game.key, offer, game.key, game.record.extension)
        except ValueError as exc:
            raise SystemExit(str(exc))
        try:
            pkx.check_format(offer, game.record)
        except ValueError as exc:
            raise SystemExit(f"{path}: {exc}; {game.name} cannot receive it")
        offers.append(offer)
    offer = offers[0] if offers else b""
    if args.trades is None and not online and not args.touch_trade:
        args.trades = len(offers)
    prof = profile.load(game.key, args.profile)
    if missing := prof.missing():
        raise SystemExit(f"{prof.source} is missing {', '.join(missing)}; these come from captures "
                         "(docs/captures.md)")
    station = Station(open_radio(args.radio), args.mac or random_mac(), _uds_key(args.keys, args.radio), name=args.name)
    station.start(args.channel)
    status.emit("radio", description=station.radio.describe())
    if game.generation == 6:
        return _trade_gen6(args, station, game, prof, offer, offers[1:], online)
    if game.generation == 7:
        return _trade_gen7(args, station, game, prof, offer, offers[1:], online)
    trade = LocalTrade(station, game, prof, offer, Path(args.output))
    try:
        if args.role == "host":
            appdata = parse_hex(args.application_data) if args.application_data is not None else None
            trade.host(appdata)
            print(f"hosting {game.name} on channel {station.network.channel}; waiting {args.seconds:.0f} s "
                  "for the console to join")
            status.emit("hosting", game=game.key, channel=station.network.channel)
            trade.wait_for_partner(args.seconds)
            status.emit("partner-joined")
        else:
            status.emit("searching", game=game.key)
            trade.join(args.seconds)
            status.emit("joined", channel=station.radio.channel)
        print(f"connected as {station.role.value}, node {station.node_id}")
        status.emit("session", state="listening")
        trade.run(args.listen)
    except ProtocolNotMapped as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        status.emit("stopped", reason="protocol-not-mapped", message=str(exc))
        return 2
    except TimeoutError as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        status.emit("stopped", reason="timeout", message=str(exc))
        return 1
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
        return 130
    finally:
        station.close()
    return 0


def _gen6_trainer(game, offer: bytes, args):
    """The trainer PokeUDS shows in the PSS: --trainer/--tid/--sid, else the app's trainer, else the offer's OT.
    The PSS id and key are made once and kept in the app settings, so a console sees the same player each time."""
    from .app.settings import Settings
    from .games.gen6 import session, wire

    settings = Settings.load()
    trainer = dict(settings.trainer)
    pss = dict(settings.pss)
    if not pss.get("id") or not pss.get("key"):
        # Kept apart from the Builder's trainer, which is saved whole and would drop it.
        pss = {"id": trainer.get("pss_id") or os.urandom(8).hex(), "key": trainer.get("pss_key") or os.urandom(4).hex()}
        settings.pss = pss
        try:
            settings.save()
        except OSError as exc:
            log.warning("could not keep the PSS id in the settings: %s", exc)
    chosen = {"pss_id": pss["id"], "pss_key": pss["key"], "user_name": args.name}
    name = args.trainer or trainer.get("ot")
    if name:
        chosen["name"] = name
    for key in ("tid", "sid"):
        value = getattr(args, key, None)
        if value is None and trainer.get(key) is not None and (args.trainer is None or args.trainer == trainer.get("ot")):
            value = trainer[key]
        if value is not None:
            chosen[key] = value
    version = wire.VERSION_CODES["X" if game.key == "xy" else "Omega Ruby"]
    if offer and not pkx.checksum_valid(offer):
        offer = pkx.decrypt(offer)
    return session.trainer_from_offer(offer, version, chosen)


def _gen7_trainer(game, offer: bytes, args):
    """Who PokeUDS is in the Festival Plaza: --trainer/--tid/--sid, else the app's trainer, else the offer's OT. Its
    principal id and 8-byte id are made once and kept in the settings, so a console sees the same guest each time."""
    from .app.settings import Settings
    from .games.gen7 import wire

    settings = Settings.load()
    trainer = dict(settings.trainer)
    plaza = dict(settings.plaza)
    if not plaza.get("pid") or not plaza.get("id8"):
        fresh = wire.Trainer()
        plaza = {"pid": f"{fresh.principal_id:08x}", "id8": fresh.id8.hex()}
        settings.plaza = plaza
        try:
            settings.save()
        except OSError as exc:
            log.warning("could not keep the plaza id in the settings: %s", exc)
    if offer:
        s = pkx.summary(pkx.decrypt(offer) if not pkx.checksum_valid(offer) else offer)
        ot, own_tid, own_sid = s.ot_name, s.tid, s.sid
    else:                       # an online trade offers the partner's Pokemon: no OT of our own
        ot, own_tid, own_sid = "", int.from_bytes(os.urandom(2), "little"), int.from_bytes(os.urandom(2), "little")
    name = args.trainer or trainer.get("ot") or ot or "PokeUDS"
    same = args.trainer is None or args.trainer == trainer.get("ot")
    tid = args.tid if args.tid is not None else int(trainer["tid"]) if same and trainer.get("tid") is not None else own_tid
    sid = args.sid if args.sid is not None else int(trainer["sid"]) if same and trainer.get("sid") is not None else own_sid
    return wire.Trainer(name, tid & 0xFFFF, sid & 0xFFFF, int(plaza["pid"], 16), bytes.fromhex(plaza["id8"]),
                        wire.VERSION_CODES["Ultra Moon" if game.key == "usum" else "Moon"])


def _trade_gen7(args, station, game, prof, offer: bytes, queue: list[bytes], online: bool = False) -> int:
    from .games.gen6.session import TradeEnded
    from .games.gen7.trade import Gen7Trade

    trainer = _gen7_trainer(game, offer, args)
    queue = [pkx.decrypt(q) if not pkx.checksum_valid(q) else q for q in queue]
    source = _online_offers(args, game, trainer.name) if online else _touch_offers(args) if args.touch_trade else None
    trades = args.trades if args.trades is not None else 1
    trade = Gen7Trade(station, game, prof, offer, Path(args.output), trainer, trades=trades, partner=args.partner,
                      queue=queue, offers=source)
    try:
        trade.run(args.role, args.seconds)
    except (TimeoutError, TradeEnded) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        status.emit("stopped", reason="timeout" if isinstance(exc, TimeoutError) else "ended", message=str(exc))
        return 1 if not trade.saved else 0
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
        return 130
    finally:
        station.close()
        if source is not None:
            source.close()
    status.emit("stopped", reason="done")
    return 0


def _trade_gen6(args, station, game, prof, offer: bytes, queue: list[bytes], online: bool = False) -> int:
    from .games.gen6.trade import Gen6Trade
    from .games.gen6.session import TradeEnded

    trainer = _gen6_trainer(game, offer, args)
    queue = [pkx.decrypt(q) if not pkx.checksum_valid(q) else q for q in queue]
    source = _online_offers(args, game, trainer.name) if online else _touch_offers(args) if args.touch_trade else None
    trades = args.trades if args.trades is not None else 1
    trade = Gen6Trade(station, game, prof, offer, Path(args.output), trainer, trades=trades, partner=args.partner,
                      queue=queue, offers=source)
    try:
        trade.run(args.role, args.seconds)
    except (TimeoutError, TradeEnded) as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        status.emit("stopped", reason="timeout" if isinstance(exc, TimeoutError) else "ended", message=str(exc))
        return 1 if not trade.saved else 0
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
        return 130
    finally:
        station.close()
        if source is not None:
            source.close()
    status.emit("stopped", reason="done")
    return 0


def _online_setup(args, game) -> bool:
    """Whether this trade is online (--online, or --online-code), after checking it can be: a Generation 6 or 7 game,
    no --offer (the partner's Pokemon is what PokeUDS offers), and PKHeX to check it with."""
    from .online import trade as online

    if args.online_code is not None:
        args.online = True
    if args.touch_trade:
        if args.online:
            raise SystemExit("--touch-trade and --online do not go together: a Touch Trade is with the 3DS alone")
        if args.offer:
            raise SystemExit("--touch-trade offers back what the 3DS offers: leave out --offer")
        return False
    if not args.online:
        if not args.offer:
            raise SystemExit("--offer is needed (or --online, to offer a far-away player's Pokemon, or --touch-trade)")
        return False
    if game.key not in online.ROOMS:
        raise SystemExit(f"{game.name} has no online trades yet: X/Y, ORAS, Sun/Moon and USUM do (docs/online.md)")
    if args.offer:
        raise SystemExit("--online offers the partner's Pokemon to the console: leave out --offer")
    from . import pkhex

    if pkhex.helper_path() is None:
        raise SystemExit("an online trade checks the partner's Pokemon with PKHeX, which is not set up: "
                         + pkhex.status())
    return True


def _touch_offers(args):
    """A Touch Trade's offer source: the 3DS's own offer, offered back."""
    from .games.offers import Mirror

    print("touch trade: PokeUDS offers back whatever the 3DS offers; nothing is kept", flush=True)
    return Mirror(args.trades)


def _online_offers(args, game, name: str):
    """The partner, started, as the trade's offer source."""
    from .online import trade as online

    code = (args.online_code or "").strip()
    print(f"online: room {online.ROOMS[game.key]}, " + (f"code {code}" if code else "no code (anyone without one)"),
          flush=True)
    partner = online.partner(game.key, code, name=name, say=lambda text: print(text, flush=True))
    return online.Offers(partner, trades=args.trades)


def cmd_vc_show(args) -> int:
    from . import gbpk

    record = gbpk.load(args.file)
    print(f"Generation {record.generation}: {record.describe()}, moves {record.moves}"
          + (f", item {record.held_item:#04x}" if record.generation == 2 else ""))
    if record.generation == 2 and (problems := gbpk.gen1_compatible(record)):
        print("cannot go through the Time Capsule: " + "; ".join(problems))
    return 0


def cmd_vc_convert(args) -> int:
    from . import gbpk

    record = gbpk.load(args.file)
    out = gbpk.gen2_to_gen1(record) if record.generation == 2 else gbpk.gen1_to_gen2(record)
    target = Path(args.output) if args.output else Path(args.file).with_suffix("." + out.extension)
    target.write_bytes(out.to_file())
    print(f"{out.describe()} -> {target}")
    return 0


def cmd_ds_trade(args) -> int:
    """A DS Union Room trade. Gen 4: PokeUDS's trainer stands in the DS's Union Room, and the DS asks it for a trade.
    Gen 5: PokeUDS calls the DS and asks it."""
    from .app.settings import Settings
    from .games.ds import gen4trade
    from .radio import open_radio

    from .radio.demo_ds import GAMES as DEMO_GEN4, GEN5_GAMES as DEMO_GEN5

    gen5 = args.game == "bw_b2w2"
    demos = DEMO_GEN5 if gen5 else DEMO_GEN4
    kind, _, demo = args.radio.lower().partition(":")
    if kind != "esp32" and not (kind == "demo" and demo in demos):
        raise SystemExit("a DS trade needs the ESP32 board (esp32-uds-bridge with its NiFi host mode), or a "
                         f"simulated DS: --radio demo:{'|'.join(demos)}")
    from .games.ds.gen5trade import VERSIONS as GEN5_VERSIONS

    versions = list(GEN5_VERSIONS) if gen5 else ["diamond", "pearl", "platinum", "heartgold", "soulsilver"]
    args.as_game = args.as_game or ("black" if gen5 else "platinum")
    if args.as_game not in versions:
        raise SystemExit(f"--as {args.as_game}: {args.game} takes {', '.join(versions)}")
    if gen5:
        return _ds_trade_gen5(args)
    if args.online_code is not None:
        args.online = True
    if args.touch_trade and args.online:
        raise SystemExit("--touch-trade and --online do not go together: a Touch Trade is with the DS alone")
    if (args.online or args.touch_trade) and args.offer:
        what = "--online plays the partner's party" if args.online else "--touch-trade plays the DS's own party back"
        raise SystemExit(f"{what} to the DS: leave out --offer")
    offers = []
    for path in args.offer or []:
        try:
            offers.append(gen4trade.offer_record(_offer_file(path)))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"{path}: {exc}") from None
    if not offers and not args.online and not args.touch_trade:
        raise SystemExit("choose a .pk4 to offer (--offer), or trade with a player far away (--online), or "
                         "--touch-trade")
    remote = check = None
    if args.online:
        from . import pkhex
        from .games.ds import remote as ds_remote

        if pkhex.helper_path() is None:
            raise SystemExit("an online trade checks the partner's Pokemon with PKHeX, which is not set up: "
                             + pkhex.status())
        code = (args.online_code or "").strip()
        print(f"online: room {ds_remote.ROOMS[args.game]}, " + (f"code {code}" if code else "no code (anyone without one)"),
              flush=True)
    elif args.touch_trade:
        from .games.ds.remote import MirrorRemote

        remote = MirrorRemote()
        print("touch trade: the DS is shown its own party and PokeUDS picks what it picks; nothing is kept", flush=True)
    trainer = Settings.load().trainer or {}
    tid = args.tid if args.tid is not None else int(trainer.get("tid", 12345))
    sid = args.sid if args.sid is not None else int(trainer.get("sid", 54321))
    try:
        radio = open_radio(args.radio)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"error: {exc}") from None
    try:
        if args.online:
            remote = ds_remote.PartnerRemote(args.game, code, name=args.name[:7], say=lambda text: print(text, flush=True))
            check = ds_remote.checker(args.game)
        return gen4trade.run(radio, offers, output=args.output, name=args.name[:7], tid=tid, sid=sid,
                             female=args.female, look=args.look, game=args.as_game, channel=args.channel or 7,
                             remote=remote, check=check, touch=args.touch_trade)
    except ValueError as exc:                 # a name the games cannot spell, a look that is not a Union Room one
        raise SystemExit(f"error: {exc}") from None
    finally:
        radio.close()


def _ds_trade_gen5(args) -> int:
    """A Gen 5 Union Room trade: PokeUDS calls the first DS it hears and asks it (games/ds/gen5trade.py)."""
    from .app.settings import Settings
    from .games.ds import gen5trade
    from .radio import open_radio

    if args.online or args.online_code is not None or args.touch_trade:
        raise SystemExit("BW / B2W2 trade from PokeUDS's queue for now: online and Touch Trade come later")
    offers = []
    for path in args.offer or []:
        try:
            offers.append(gen5trade.offer_record(_offer_file(path)))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"{path}: {exc}") from None
    if not offers:
        raise SystemExit("choose a .pk5 to offer (--offer); repeat it to queue more (three are offered at a time)")
    trainer = Settings.load().trainer or {}
    tid = args.tid if args.tid is not None else int(trainer.get("tid", 12345))
    sid = args.sid if args.sid is not None else int(trainer.get("sid", 54321))
    try:
        radio = open_radio(args.radio)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"error: {exc}") from None
    try:
        return gen5trade.run(radio, offers, output=args.output, name=args.name[:gen5trade.NAME_LIMIT], tid=tid,
                             sid=sid, version=args.as_game, channel=args.channel or gen5trade.CHANNEL)
    except ValueError as exc:                 # a name the game cannot show
        raise SystemExit(f"error: {exc}") from None
    finally:
        radio.close()


def cmd_vc_trade(args) -> int:
    from . import gbpk
    from .games import vc as titles
    from .radio import open_radio
    from .uds import Station
    from .vc.trade import VcTrade

    from . import plugins
    from .vc.trade import MAX_QUEUE

    if args.online_code is not None:
        args.online = True
    if args.touch_trade and args.online:
        raise SystemExit("--touch-trade and --online do not go together: a Touch Trade is with the 3DS alone")
    if (args.online or args.touch_trade) and args.offer:
        what = "--online plays the partner's Pokemon" if args.online else "--touch-trade plays the 3DS's own party back"
        raise SystemExit(f"{what} to the console: leave out --offer")
    if not args.online and not args.touch_trade and not args.offer:
        raise SystemExit("--offer is needed (or --online, to trade with a player far away, or --touch-trade)")
    args.offer = args.offer or []
    if len(args.offer) > MAX_QUEUE:
        raise SystemExit(f"a Game Boy party holds {MAX_QUEUE} Pokemon: queue at most {MAX_QUEUE} per session")
    from .app.bank import language_of
    from .vc import gbtext, link

    offers, mails, languages = [], [], []
    args.offer = [_offer_file(p) for p in args.offer]
    for path in args.offer:                       # the trade queue, in order
        language = language_of(path)              # a record does not say; the bank or its size does
        family = gbtext.family_of(language) if language else None
        offer = gbpk.load(path, family)
        edit_game = {"gen1": "rby", "gen2": "gsc"}.get(args.partner or "", "rby" if offer.generation == 1 else "gsc")
        try:
            raw = plugins.edit_offer(edit_game, offer.to_file(), "rby" if offer.generation == 1 else "gsc", offer.extension)
        except ValueError as exc:
            raise SystemExit(str(exc))
        offer = gbpk.Record.from_file(raw, offer.family)
        mail_file = Path(path).with_suffix(".mail")
        offers.append(offer)
        languages.append(language)
        size = link.LAYOUTS[offer.family].mail
        mails.append(mail_file.read_bytes()[:size] if offer.generation == 2 and mail_file.exists() else b"")
    if any(o.generation != offers[0].generation for o in offers):
        raise SystemExit("a Virtual Console queue is all .pk1 or all .pk2 (they trade in different rooms)")
    offer, mail = (offers[0], mails[0]) if offers else (None, b"")
    if args.role == "host" and not args.as_title:
        raise SystemExit("hosting needs --as TITLE (the VC title PokeUDS stands in for)")
    if not args.keys and not args.radio.startswith("demo"):
        raise SystemExit("--keys aes_keys.txt is needed (the keyslot 0x2D key)")
    station = Station(open_radio(args.radio), args.mac or random_mac(), _uds_key(args.keys, args.radio), name=args.name)
    station.start(titles.CHANNEL if args.role == "host" else args.channel)
    status.emit("radio", description=station.radio.describe())
    remote = None
    if args.online:
        from .vc.online import PartnerRemote

        code = (args.online_code or "").strip()
        print("online: " + (f"code {code}" if code else "no code (anyone without one)")
              + "; the room is set when the 3DS chooses one", flush=True)
        # The language family is the console's, known once it is joined or hosted for: set in VcTrade._open.
        remote = PartnerRemote(code=code, name=args.name, say=lambda text: print(text, flush=True))
    elif args.touch_trade:
        from .vc.online import MirrorRemote

        print("touch trade: the 3DS is shown its own party and PokeUDS picks what it picks; nothing is kept",
              flush=True)
        remote = MirrorRemote()
    trade = VcTrade(station, offer, Path(args.output), trades=args.trades, trainer_name=args.name, offer_mail=mail,
                    queue=offers[1:], queue_mail=mails[1:], languages=languages, online=remote)
    try:
        if args.role == "host":
            title = titles.TITLES[args.as_title]
            partner = {"gen1": 1, "gen2": 2}.get(args.partner, title.generation)
            print(f"hosting as {title.name}; choose Join in the 3DS's VC link menu")
            status.emit("hosting", game=title.key, channel=titles.CHANNEL)
            trade.host(title, partner, args.seconds)
            status.emit("partner-joined")
        else:
            partner = {"gen1": 1, "gen2": 2}.get(args.partner)
            print("looking for a VC host; choose Host in the 3DS's VC link menu")
            status.emit("searching", game="vc")
            trade.join(args.seconds, partner)
            status.emit("joined", channel=station.radio.channel)
        if args.touch_trade:
            print("connected: walk to the Trade Center (or the Time Capsule) table and trade the Pokemon to evolve")
        elif remote is not None:
            print("connected: walk to the Trade Center (or the Time Capsule) table; your partner does the same")
        else:
            print(f"connected: {trade.mode.key} trade, offering {offer.describe()}; walk to the Trade Center table")
            status.emit("mode", mode=trade.mode.key)
        trade.run(args.run_seconds)
        status.emit("stopped", reason="session-ended")
    except (TimeoutError, ValueError) as exc:     # no host heard, or one this queue cannot trade with
        print(f"stopped: {exc}", file=sys.stderr)
        status.emit("stopped", reason="timeout", message=str(exc))
        return 1
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
        stopped = True
    else:
        stopped = False
    finally:
        if trade.session:
            trade.session.leave(0)
        station.close()
        if remote is not None:
            remote.close()
    print(f"{len(trade.saved)} file(s) written to {args.output}")
    return 130 if stopped else 0


TOUCH_HELP = ("trade evolutions: PokeUDS offers back whatever the 3DS offers, in the same trade, so the 3DS receives "
              "its own Pokemon and evolves it if a trade evolves it; nothing is kept (no --offer)")


def _vc_host_titles() -> list[str]:
    from .games import vc as titles

    return list(titles.HOSTABLE)


def _expected_flash_error(exc: BaseException) -> bool:
    """An error flashing can meet on a working install (esptool's, the serial port's, the image's): its message is the
    whole story. Anything else (a RecursionError in the packaged Mac app, say) also gets its traceback printed."""
    try:
        import esptool
        import serial

        expected: tuple[type[BaseException], ...] = (esptool.FatalError, serial.SerialException, OSError)
    except ImportError:
        expected = (OSError,)
    return isinstance(exc, expected)


def cmd_board(args) -> int:
    from .app import board

    if args.board_command == "list":
        found = board.ports()
        for port in found:
            print(port.label())
        status.emit("boards", ports=[{"device": p.device, "description": p.description, "native": p.native} for p in found])
        if not found:
            print("No ESP32 found (Espressif USB 303A:1001 or 303A:4001, or a CP210x/CH340 UART bridge).")
        return 0
    if args.board_command == "check":
        port = args.port or next((p.device for p in board.ports() if not p.rom), None)
        if not port:
            print("No ESP32 found. Plug an S2, S3, C3 or C6 board in by its native USB port, or a classic ESP32 by its "
                  "USB port, or pass --port.")
            return 1
        print(f"Asking the board on {port} for its firmware")
        try:
            found = board.identify(port)
        except RuntimeError as exc:
            print(exc)
            return 1
        advice = board.advice(found)
        build = board.describe(found)
        print(f"esp32-uds-bridge {found.firmware} ({build}) on {found.port}, MAC {found.mac}")
        if advice:
            print(f"{advice} Install it with `pokeuds board flash`.")
        status.emit("board", port=found.port, firmware=found.firmware, build=found.build, mac=found.mac,
                    update=board.FIRMWARE if advice else "", advice=advice, described=build,
                    optional=advice.startswith("Optional"))
        return 0
    if args.board_command == "flash":
        image = Path(args.firmware) if args.firmware else None      # None: the bundled image for the chip found
        port = args.port or next((p.device for p in board.ports()), None)
        if not port:
            print("No board found. If it is plugged in, hold BOOT while plugging it in, then release it.")
            return 1
        try:
            board.flash(port, image)
        except Exception as exc:           # esptool.FatalError, a serial error, a bad image
            print(f"Flashing failed: {exc}")
            if not _expected_flash_error(exc):     # anything else is a bug: keep where it came from for the report
                import traceback

                traceback.print_exc(file=sys.stdout)
            print("If the board is not detected, hold BOOT while plugging it in, then release it, and try again.")
            return 1
        return 0
    return 2


def cmd_build(args) -> int:
    from . import pkhex
    from .app import bank as bank_mod
    from .app import builder

    helper = pkhex.shared()
    lists = helper.lists(args.game)

    def pick(kind: str, value: str | None) -> int | None:
        """A number, or a name from the game's list (case and spacing ignored)."""
        if value is None:
            return None
        if value.isdigit():
            return int(value)
        key = value.replace(" ", "").replace("-", "").lower()
        for number, name in lists[kind]:
            if name.replace(" ", "").replace("-", "").lower() == key:
                return number
        raise SystemExit(f"no {kind[:-1] if kind != 'species' else kind} called {value!r} in {args.game}")

    wish = builder.Wish(args.game, pick("species", args.species), args.level, args.shiny, pick("natures", args.nature),
                        args.gender or "", args.ability or "", pick("items", args.item), pick("balls", args.ball),
                        [pick("moves", m) for m in args.moves or []], args.nickname or "")
    wish.language = args.language
    trainer = builder.Trainer(args.ot, args.tid, args.sid, args.female)
    try:
        built = builder.build(wish, trainer, helper, fix=args.fix)
    except ValueError as exc:
        print(f"PKHeX could not build it: {exc}" + ("" if args.fix else "\n(--fix builds the closest legal one instead)"))
        return 1
    s = built.summary
    for line in built.fixes:
        print(f"repaired: {line}")
    for line in built.changes:
        print(f"changed: {line}")
    print(f"{s['species_name']} Lv {s['level']}{' (shiny)' if s['shiny'] else ''}, {'legal' if built.legal else 'NOT legal'}"
          f", from {built.encounter or '?'}; moves {', '.join(m for m in s['moves'] if m)}")
    if args.out:
        out = Path(args.out)
        if out.is_dir() or not out.suffix:
            out = out / f"{s['species']:03d}_{s['species_name']}.{built.extension}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(built.data if built.extension in ("pk1", "pk2") else pkx.to_stored(built.data))
        print(f"Saved {out}")
    if args.bank or not args.out:
        entry = builder.keep(built, bank_mod.Bank(), wish)
        print(f"Kept in the bank as {entry.id}")
    return 0 if built.legal else 1


def _gift_line(card: dict) -> str:
    quantity = int(card.get("quantity") or 1)
    what = (f"{card.get('species_name', '?')} Lv {card.get('level', '?')}, shiny {card.get('shiny', '?')}"
            + (f", OT {card['ot']}" if card.get("ot") else ", your OT") if card["kind"] in ("pokemon", "egg") else
            f"{card.get('gives') or card.get('item') or card['kind']}" + (f" x{quantity}" if quantity > 1 else ""))
    return f"{card['key']:<18} {card.get('date') or '----------':<10} {card['kind']:<7} {card['title'][:36]:<36} {what}"


def cmd_gift(args) -> int:
    from . import pkhex
    from .app import bank as bank_mod

    helper = pkhex.shared()
    trainer = {"ot": args.ot, "tid": args.tid, "sid": args.sid} if hasattr(args, "ot") else {}
    if args.gift_command == "list":
        found = 0
        for card in helper.gifts(args.game):
            if args.search and args.search.lower() not in json.dumps(card, ensure_ascii=False).lower():
                continue
            print(_gift_line(card))
            found += 1
        print(f"{found} card(s)")
        return 0
    if args.gift_command == "edit":
        from .app import giftfile

        source = Path(args.source)
        fields = (helper.card_fields(args.game, data=source.read_bytes()) if source.exists()
                  else helper.card_fields(args.game, key=args.source))
        out = giftfile.save(args.save, giftfile.GiftProject(args.game, giftfile.unreceived(fields), fields.get("title", "")))
        print(f"Saved the card's fields as {out}: change them (in the app's Gifts page, or the JSON), then "
              f"`pokeuds gift card {args.game} --project {out.name} --out card.wc{giftfile.generation(args.game)}`")
        return 0
    if args.gift_command == "card":
        if args.project:
            from .app import giftfile

            project = giftfile.load(args.project)
            for problem in project.problems:
                print(f"note: {problem}")
            if project.game != args.game:
                print(f"{args.project} is a gift for {project.game}, not {args.game}")
                return 1
            gift = helper.card(args.game, trainer=trainer, **project.fields)
        else:
            gift = helper.card(args.game, trainer=trainer, kind=args.kind, card_id=args.card_id, title=args.title,
                               species=args.species, level=args.level, shiny=args.shiny, item=args.item,
                               quantity=args.quantity, versions=args.versions, nickname=args.nickname,
                               **({"ot": args.card_ot, "tid": args.tid, "sid": args.sid} if args.card_ot else {}))
    elif args.source.lower().endswith((".wc6", ".wc7", ".wc6full", ".wc7full")) or Path(args.source).exists():
        gift = helper.gift(args.game, data=Path(args.source).read_bytes(), trainer=trainer)
    else:
        gift = helper.gift(args.game, key=args.source, trainer=trainer)
    print(_gift_line(gift.card))
    print(f"for {', '.join(gift.card['games'])}" + (" (a custom card)" if gift.custom else ""))
    if args.gift_command == "card" or getattr(args, "save_card", None):
        target = Path(args.out if args.gift_command == "card" else args.save_card)
        full = target.suffix.lower().endswith("full")
        target.write_bytes(gift.full_data if full else gift.card_data)
        print(f"Saved the card as {target}" + (" (784-byte full file)" if full else ""))
    p = gift.pokemon
    if p is None:
        print("An item card: only a Mystery Gift can deliver it, not a trade.")
        return 0
    s = p.summary
    print(f"gives {s['species_name']} Lv {s['level']}{' (shiny)' if s['shiny'] else ''}, OT {s['ot_name']} {s.get('shown_id', s['tid'])}, "
          f"{'legal' if p.legal else 'NOT legal: ' + p.report.splitlines()[0]}")
    if args.gift_command == "show":
        return 0
    if getattr(args, "pokemon_out", None):
        path = Path(args.pokemon_out)
        path.write_bytes(pkx.to_stored(p.data))
        print(f"Saved its Pokemon as {path}")
    if getattr(args, "bank", False) or (args.gift_command == "make" and not getattr(args, "pokemon_out", None)):
        entry, _ = bank_mod.Bank().deposit(pkx.to_stored(p.data), p.extension, source="gift",
                                           note=gift.card["title"], extra={"card_id": gift.card["card_id"]})
        print(f"Kept in the bank as {entry.id}")
    return 0


def _full_file(game: str, source: str) -> bytes:
    """Full files to distribute: the file as given when it is whole 784-byte full files (one .wc6full, or an event's
    several back to back), else the PKHeX helper's full file of a card (key, .wc6)."""
    path = Path(source)
    if path.is_file() and path.stat().st_size and path.stat().st_size % 784 == 0:
        return path.read_bytes()
    from . import pkhex

    helper = pkhex.shared()
    gift = helper.gift(game, data=path.read_bytes()) if path.is_file() else helper.gift(game, key=source)
    print(_gift_line(gift.card))
    return gift.full_data


def _ds_gift_file(game: str, source: str) -> bytes:
    """A DS game's gift as its Wi-Fi file (Gen 4 .myg, 936 bytes; Gen 5 .bin, 720): the file as given when it is
    one, else the PKHeX helper's of a card (key, .pcd, .pgf)."""
    from .games.ds import delivery

    size = delivery.GEN4_FILE_SIZE if delivery.generation(game) == 4 else delivery.GEN5_FILE_SIZE
    path = Path(source)
    if path.is_file() and path.stat().st_size == size:
        return path.read_bytes()
    from . import pkhex

    helper = pkhex.shared()
    try:
        gift = helper.gift(game, data=path.read_bytes()) if path.is_file() else helper.gift(game, key=source)
    except ValueError as exc:                       # no such card or file: PKHeX says which
        raise SystemExit(f"error: {exc}") from None
    print(_gift_line(gift.card))
    if len(gift.wifi_data) != size:
        raise SystemExit(f"PKHeX made no {size}-byte gift file of this card for {game}")
    return gift.wifi_data


def _open_gift_radio(spec: str):
    """The radio a gift goes out on. A board that is not there ends the run with its reason (which board to choose
    instead), not a traceback, as `probe` does."""
    from .radio import open_radio

    try:
        return open_radio(spec)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"error: {exc}") from None


def cmd_gift_distribute_ds(args) -> int:
    """Send a Gen 4 or Gen 5 gift over DS local wireless: beacons carrying it in fragments, sent one by one."""
    from .games.ds import delivery

    if args.radio.startswith("demo"):
        print("error: the demo radio has no DS to send to; use --radio esp32 (or ldnd)")
        return 1
    gen = delivery.generation(args.game)
    data = _ds_gift_file(args.game, args.source)
    language = args.language
    if language is None:
        # Gen 5: the language the file was made for (the card's own, where it has one); Gen 4: English.
        language = data[0x2CB] if gen == 5 and data[0x2CB] in delivery.LANGUAGES.values() else "ENG"
    dist = delivery.prepare(gen, data, language)
    channel = args.channel or delivery.CHANNEL
    radio = _open_gift_radio(args.radio)
    try:
        radio.start(channel, delivery.MAC)
        status.emit("radio", description=radio.describe())
        print(f"distributing a Gen {gen} gift for {delivery.LANGUAGE_NAMES[dist.language]} "
              f"{delivery.GAME_NAMES[args.game]} in {len(dist.fragments)} beacon fragments (GGID {dist.ggid:08X}) "
              f"on channel {channel}, one every {dist.interval * 1000:.0f} ms, for {args.seconds:.0f} s: on the DS, "
              "Mystery Gift > Receive Gift > the wireless option (not Wi-Fi)")
        status.emit("distributing", generation=gen, fragments=len(dist.fragments), channel=channel,
                    language=dist.language)
        sent = 0
        try:
            sent = delivery.send(radio, dist, args.seconds, channel=channel)
        except KeyboardInterrupt:
            pass
    finally:
        radio.close()
    print(f"stopped distributing ({sent} beacons sent)" if sent else "stopped distributing")
    return 0


def cmd_gift_distribute(args) -> int:
    """Send a Gen 6 or Gen 7 gift as an official distribution does: beacons on the game's comm id, the gift in
    fragments. A DS game's (Gen 4/5) goes over DS local wireless instead (cmd_gift_distribute_ds)."""
    from .games import get, profile
    from .games.ds import delivery as ds_delivery
    from .uds import Station

    if args.game in ds_delivery.GAMES:
        return cmd_gift_distribute_ds(args)
    args.channel = args.channel or 11
    game = get(args.game)
    if game.generation == 6:
        from .games.gen6 import delivery
    else:
        from .games.gen7 import delivery

    full = _full_file(args.game, args.source)
    if game.generation == 7:
        explicit = getattr(args, "gen7_key", None)
        if explicit:
            delivery.use_key_file(explicit)
        elif getattr(args, "keys", None):
            # The key may sit next to aes_keys.txt, written by scripts/extract_gen7_key.py or the Settings page.
            folder = Path(args.keys).parent
            for name in ("rsa_d_key.txt", "gen7_delivery_key.txt"):
                if delivery.use_key_file(folder / name):
                    break
    parts = delivery.fragments(full)
    prof = profile.load(args.game, None)
    station = Station(_open_gift_radio(args.radio), args.mac or random_mac(), _uds_key(args.keys, args.radio),
                      name=args.name)
    station.start(args.channel)
    status.emit("radio", description=station.radio.describe())
    station.host(wlan_comm_id=prof.wlan_comm_id, passphrase=prof.passphrase, channel=args.channel,
                 max_nodes=delivery.MAX_NODES, application_data=parts[0], id_=delivery.NETWORK_ID8)
    print(f"distributing card {delivery.card_id(full)} in {len(parts)} beacon fragment(s) on channel {args.channel} "
          f"(comm id {prof.wlan_comm_id:08X}) for {args.seconds:.0f} s: on the 3DS, Mystery Gift > Receive Gift > "
          "Get via Local Wireless")
    if game.generation == 7:
        print("note: PokeUDS keeps the card's own date and full-file CRC and signs the compressed message with the "
              "distributor's OPSSR key, so the game recovers and accepts it (docs/mystery_gift.md).")
    status.emit("distributing", card_id=delivery.card_id(full), fragments=len(parts), channel=args.channel)
    deadline = time.monotonic() + args.seconds
    i = 0
    try:
        while time.monotonic() < deadline:
            time.sleep(args.dwell)
            i = (i + 1) % len(parts)
            if len(parts) > 1:
                station.set_application_data(parts[i])
    except KeyboardInterrupt:
        pass
    finally:
        station.close()
    print("stopped distributing")
    return 0


def cmd_plugins(args) -> int:
    from . import plugins
    from .app import plugin_store as store

    if args.plugins_command == "list":
        found = plugins.registry().plugins
        for p in found:
            state = "error" if p.error else ("on" if p.enabled else "off")
            print(f"{p.id} {p.version} [{state}]{' (POKEUDS_PLUGINS)' if p.development else ''}: {p.name}")
            for line in p.adds():
                print(f"    adds {line}")
            if p.error:
                print(f"    {p.error}")
        if not found:
            print(f"No plugins in {plugins.plugins_dir()}")
        return 0
    if args.plugins_command == "install":
        package = store.read(args.file)
        print(f"{package.name} {package.version} by {package.author or 'unknown'} ({store.size_text(package.size)})")
        print(f"  {store.TRUST_TEXT[store.trust(package)]}" + (f" (key {store.fingerprint(package.key)})" if package.key else ""))
        for finding in package.findings or ["Nothing the scan flags (it is a hint, not a review)"]:
            print(f"  - {finding}")
        print("A plugin runs as Python inside PokeUDS with full access to your files, console keys, the network and "
              "the radio.")
        if not args.yes:
            print("Run again with --yes to install it.")
            return 1
        print(f"Installed in {store.install(package, origin=str(args.file))}")
        return 0
    if args.plugins_command == "remove":
        store.remove(args.id, data=args.data)
        print(f"Removed {args.id}" + (" and its saved data" if args.data else ""))
        return 0
    if args.plugins_command in ("enable", "disable"):
        plugins.set_enabled(args.id, args.plugins_command == "enable")
        print(f"{args.id} is {'on' if args.plugins_command == 'enable' else 'off'}")
        return 0
    return 2


def cmd_pkhex(args) -> int:
    from . import pkhex

    if args.pkhex_command == "status":
        print(pkhex.status())
        sdks = pkhex.dotnet_sdks()
        print(f".NET SDKs: {', '.join(sdks) or 'none'}; this computer is {pkhex.runtime_id()}")
        return 0 if pkhex.helper_path() else 1
    if args.pkhex_command == "build":
        try:
            done = pkhex.build_helper()
        except pkhex.HelperMissing as exc:
            print(exc)
            return 1
        if done.returncode != 0:
            print("dotnet build failed:\n" + pkhex.build_problem(done))
            return 1
        print(pkhex.status())
        return 0
    return 2


def cmd_plugin_run(args) -> int:
    from . import plugins

    argv = list(args.args)
    if argv[:1] == ["--"]:
        argv = argv[1:]
    return plugins.run_tool(args.tool, argv)


GAME_KEYS = ["xy", "oras", "sm", "usum"]
DS_GAME_KEYS = ["dp", "pt", "hgss", "bw", "b2w2"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pokeuds", description="3DS local wireless (UDS) trading toolkit")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("probe", help="check that the radio answers")
    _add_radio(p)
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("scan", help="list UDS networks on the air")
    _add_radio(p)
    p.add_argument("--seconds", type=float, default=20.0)
    p.add_argument("--comm-id", type=lambda s: int(s, 0), help="only this game's networks")
    p.add_argument("--json", help="also write what was heard to this file")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("sniff", help="decrypt another pair of consoles' session")
    _add_radio(p)
    _add_keys(p)
    p.add_argument("--game", choices=GAME_KEYS, help="take the passphrase and comm id from the game profile")
    p.add_argument("--profile", help="profile file (default profiles/<game>[.local].toml)")
    p.add_argument("--passphrase", help="the game's UDS passphrase as hex")
    p.add_argument("--comm-id", type=lambda s: int(s, 0))
    p.add_argument("--seconds", type=float)
    p.add_argument("--out", help="write game messages as JSON lines (for `pokeuds analyze`)")
    p.set_defaults(func=cmd_sniff)

    p = sub.add_parser("analyze", help="summarize a capture and find Pokemon records in it")
    p.add_argument("capture", help="an Azahar log (azahar_uds) or a `pokeuds sniff --out` file")
    p.add_argument("--out", help="write the parsed transcript as JSON lines")
    p.add_argument("--extract", help="write every Pokemon found as .pk6/.pk7 into this folder")
    p.add_argument("--flow", action="store_true",
                   help="Gen 6/7: list every Net-Z and gflnet message, and every beacon's application data")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("pkx", aliases=["pk6", "pk7"], help="show a .pk6/.pk7 (or .ek6/.ek7) file")
    p.add_argument("file")
    p.set_defaults(func=cmd_pkx)

    vc = sub.add_parser("vc", help="Virtual Console Gen 1/2 (Red, Blue, Yellow, Gold, Silver, Crystal)")
    vsub = vc.add_subparsers(dest="vc_command", required=True)
    p = vsub.add_parser("trade", help="trade through the VC link menu (Gen 1, Gen 2, or the Time Capsule)")
    _add_radio(p)
    _add_keys(p, required=False)
    p.add_argument("--offer", action="append",
                   help=".pk1 or .pk2 to send (a .pk2 may have a .mail beside it); repeat it to queue up to six, "
                        "traded in order (needed unless --online)")
    p.add_argument("--output", default="received", help="folder for the Pokemon received (default: received/)")
    p.add_argument("--role", choices=["join", "host"], default="join",
                   help="join the 3DS's network (default; the 3DS chooses Host) or host one")
    p.add_argument("--as", dest="as_title", choices=_vc_host_titles(), metavar="TITLE",
                   help="as host: the title PokeUDS stands in for (its comm id): red, blue, yellow, gold, silver, "
                        "crystal, or one in another language as GAME-LANGUAGE (red-de, gold-fr, crystal-it, green-jp, "
                        "gold-jp, silver-kr; de, fr, es, it, jp, kr)")
    p.add_argument("--partner", choices=["gen1", "gen2"],
                   help="the 3DS's generation; join finds it from the beacon, host defaults to --as's")
    p.add_argument("--trades", type=int, help="how many trades before PokeUDS chooses Cancel (default: one per --offer)")
    p.add_argument("--name", default="POKEUDS", help="trainer name the 3DS sees (Game Boy text, up to 7; a Japanese "
                                                     "game, which has no Latin letters, sees its own default name)")
    p.add_argument("--seconds", type=float, default=120.0, help="how long to wait for the 3DS")
    p.add_argument("--run-seconds", type=float, help="stop after this long (default: when the session ends)")
    p.add_argument("--online", action="store_true",
                   help="trade with a player far away through public relays: PokeUDS plays their console to this one "
                        "(the room the 3DS chooses decides Gen 1, Gen 2 or the Time Capsule; docs/online.md)")
    p.add_argument("--online-code", metavar="CODE",
                   help="with --online (and implies it): the room both players type; without one, PokeUDS meets "
                        "anyone else trading the same games online without a code")
    p.add_argument("--touch-trade", action="store_true", help=TOUCH_HELP)
    p.set_defaults(func=cmd_vc_trade)
    p = vsub.add_parser("show", help="show a .pk1/.pk2 file")
    p.add_argument("file")
    p.set_defaults(func=cmd_vc_show)
    p = vsub.add_parser("convert", help="convert .pk1 <-> .pk2 as the Time Capsule does")
    p.add_argument("file")
    p.add_argument("--output")
    p.set_defaults(func=cmd_vc_convert)

    ds = sub.add_parser("ds", help="Nintendo DS games: a Gen 4 or Gen 5 Union Room trade, PokeUDS hosting")
    dsub = ds.add_subparsers(dest="ds_command", required=True)
    p = dsub.add_parser("trade", help="trade in a Union Room. Gen 4 (dppt_hgss): PokeUDS's trainer stands there and "
                                      "the DS asks it for a trade (pokeuds/games/ds/gen4trade.py). Gen 5 (bw_b2w2): "
                                      "PokeUDS calls the DS and asks it (gen5trade.py)")
    p.add_argument("game", choices=["dppt_hgss", "bw_b2w2"])
    p.add_argument("--radio", default="esp32", help="esp32[:PORT]: the board, with esp32-uds-bridge's NiFi host mode; "
                                                    "demo:platinum (diamond, pearl, heartgold, soulsilver; for "
                                                    "bw_b2w2 black, white, black2, white2): a simulated DS")
    p.add_argument("--online", action="store_true",
                   help="trade with a player far away: their DS's party is PokeUDS's in the trade room and yours "
                        "theirs, each side saying yes only once both DSes have (docs/online.md)")
    p.add_argument("--online-code", metavar="CODE",
                   help="with --online (and implies it): the room both players type; without one, PokeUDS meets "
                        "anyone else trading the same games online without a code")
    p.add_argument("--touch-trade", action="store_true",
                   help="trade evolutions: PokeUDS shows the DS its own party and picks what it picks, so the DS "
                        "receives its own Pokemon and evolves it if a trade evolves it; nothing is kept (no --offer)")
    p.add_argument("--channel", type=int, choices=(1, 7, 13),
                   help="the Union Room's channel (default 7 for Gen 4, 13 for Gen 5)")
    p.add_argument("--offer", action="append", help="the .pk4 (.pk5) to offer; repeat it to queue more, one per trade "
                                                    "(Gen 5 offers three at a time)")
    p.add_argument("--output", default="received", help="folder for the Pokemon received (default: received/)")
    p.add_argument("--name", default="POKEUDS", help="the trainer's name in the Union Room (up to 7 letters)")
    p.add_argument("--tid", type=int, help="the trainer ID (default: the app's trainer)")
    p.add_argument("--sid", type=int, help="the secret ID (default: the app's trainer)")
    p.add_argument("--female", action="store_true", help="a female trainer (default: male)")
    p.add_argument("--look", type=int, help="the trainer class shown (default Psychic, or Ace Trainer with --female)")
    p.add_argument("--as", dest="as_game",
                   help="the game PokeUDS's trainer says it plays: diamond, pearl, platinum (default), heartgold, "
                        "soulsilver; for bw_b2w2 black (default), white, black2, white2")
    p.set_defaults(func=cmd_ds_trade)

    bd = sub.add_parser("board", help="ESP32 boards and their esp32-uds-bridge firmware")
    bsub = bd.add_subparsers(dest="board_command", required=True)
    bsub.add_parser("list", help="list attached boards").set_defaults(func=cmd_board)
    p = bsub.add_parser("check", help="read a board's firmware version and build")
    p.add_argument("--port")
    p.set_defaults(func=cmd_board)
    p = bsub.add_parser("flash", help="install esp32-uds-bridge 2.1-uds (included with PokeUDS) for the chip found, at 0x0")
    p.add_argument("--port")
    p.add_argument("--firmware", help="another merged .bin for the board's chip instead (for developers)")
    p.set_defaults(func=cmd_board)

    p = sub.add_parser("build", help="build a legal Pokemon with PKHeX")
    p.add_argument("game", choices=["rby", "gsc", "xy", "oras", "sm", "usum"])
    p.add_argument("species", help="National Dex number or name")
    p.add_argument("--level", type=int, default=50)
    p.add_argument("--shiny", action="store_true")
    p.add_argument("--nature", help="name or 0-24 (Gen 6/7)")
    p.add_argument("--gender", choices=["male", "female"])
    p.add_argument("--ability", choices=["1", "2", "hidden"])
    p.add_argument("--item", help="held item, name or number (Gen 2 on)")
    p.add_argument("--ball", help="name or number (Gen 6/7)")
    p.add_argument("--moves", nargs="+", help="up to four, names or numbers (default: what it knows at that level)")
    p.add_argument("--nickname")
    p.add_argument("--language", default="en", choices=["en", "jp", "fr", "it", "de", "es", "kr", "zh-hans", "zh-hant"],
                   help="the game language it comes from (default en); Gen 1/2 Japanese and Korean need a kana or Hangul OT")
    p.add_argument("--ot", default="POKEUDS")
    p.add_argument("--tid", type=int, default=12345)
    p.add_argument("--sid", type=int, default=54321)
    p.add_argument("--female", action="store_true", help="a female OT (Gen 2 on)")
    p.add_argument("--out", help="write the record to this file or folder")
    p.add_argument("--bank", action="store_true", help="also keep it in the bank (the default without --out)")
    p.add_argument("--fix", action="store_true",
                   help="when no legal Pokemon has everything asked for, build the closest one and say what changed")
    p.set_defaults(func=cmd_build)

    gf = sub.add_parser("gift", help="Mystery Gift cards, and sending them to a 3DS or DS (docs/mystery_gift.md)")
    gsub = gf.add_subparsers(dest="gift_command", required=True)

    def _gift_trainer(p) -> None:
        p.add_argument("--ot", default="POKEUDS", help="the receiver: OT of a card that gives your own Pokemon")
        p.add_argument("--tid", type=int, default=12345)
        p.add_argument("--sid", type=int, default=54321)

    p = gsub.add_parser("list", help="the official cards PKHeX knows for a game: Pokemon, items and Gen 4's key items")
    p.add_argument("game", choices=GAME_KEYS + DS_GAME_KEYS)
    p.add_argument("--search", help="only cards mentioning this (title, species, item, OT)")
    p.set_defaults(func=cmd_gift)
    for name, text in (("show", "show a card (official key, .wc6/.wc7 or full file) and what it gives"),
                       ("make", "make a card's Pokemon for the trainer, for a trade (default: into the bank)")):
        p = gsub.add_parser(name, help=text)
        p.add_argument("game", choices=GAME_KEYS)
        p.add_argument("source", help="a key from `gift list`, or a .wc6/.wc7/.wc6full/.wc7full file")
        _gift_trainer(p)
        p.add_argument("--save-card", help="write the card to this file (.wc6/.wc7, or .wc6full/.wc7full for 784 bytes)")
        if name == "make":
            p.add_argument("--pokemon-out", help="write the Pokemon to this .pk6/.pk7")
            p.add_argument("--bank", action="store_true", help="also keep it in the bank")
        p.set_defaults(func=cmd_gift)
    p = gsub.add_parser("edit", help="turn a card (official key or .wc6/.wc7/full file) into a .udsgift to change")
    p.add_argument("game", choices=GAME_KEYS)
    p.add_argument("source", help="a key from `gift list`, or a card file")
    p.add_argument("--save", required=True, help="the .udsgift to write")
    p.set_defaults(func=cmd_gift)
    p = gsub.add_parser("distribute", help="send a Gen 4-7 gift over local wireless, as an official distribution does "
                        "(the 3DS: Mystery Gift > Get via Local Wireless; the DS: Receive Gift, the wireless option)")
    p.add_argument("game", choices=GAME_KEYS + DS_GAME_KEYS,
                   help="the receiving game (X/Y and ORAS share X/Y's comm id; Sun/Moon and USUM share Sun/Moon's; "
                        "dp, pt, hgss, bw and b2w2 go over DS local wireless)")
    p.add_argument("source", help="a .wc6full/.wc7full (784 bytes, or several back to back), a card, or a key from "
                                  "`gift list`; for a DS game a .myg (936 bytes) or .bin (720), a .pcd/.pgf, or a key")
    _add_radio(p)
    p.set_defaults(channel=None)        # 11 for the 3DS games, 7 for the DS's
    p.add_argument("--language", help="DS games: the receiving cartridge's language, ENG, JPN, FRE, ITA, GER, SPA or "
                                      "KOR (default: a Gen 5 card's own, else ENG)")
    _add_keys(p)
    p.add_argument("--name", default="PokeUDS", help="the name in the beacon's node list")
    p.add_argument("--seconds", type=float, default=600.0)
    p.add_argument("--dwell", type=float, default=0.25, help="seconds each fragment stays in the beacon")
    p.add_argument("--gen7-key", help="Gen 7: an rsa_d_key.txt with the distributor's OPSSR signing key")
    p.set_defaults(func=cmd_gift_distribute)
    p = gsub.add_parser("card", help="build a custom card (its Pokemon matches no real event: PKHeX flags it)")
    p.add_argument("game", choices=GAME_KEYS)
    p.add_argument("--out", required=True, help="the card file: .wc6/.wc7, or .wc6full/.wc7full")
    p.add_argument("--project", help="a .udsgift (from the app or `gift edit`): every field; the flags below are ignored")
    p.add_argument("--kind", choices=["pokemon", "egg", "item", "bp", "beans"], default="pokemon",
                   help="egg: a Pokemon egg, set as official event eggs (level 1, from a Pokemon Center)")
    p.add_argument("--card-id", type=int, default=2000)
    p.add_argument("--title", default="PokeUDS gift")
    p.add_argument("--species", type=int)
    p.add_argument("--level", type=int, default=10)
    p.add_argument("--shiny", choices=["random", "always", "never"], default="random")
    p.add_argument("--nickname")
    p.add_argument("--item", type=int, help="item id (item card), or the bean kind")
    p.add_argument("--quantity", type=int, default=1)
    p.add_argument("--versions", type=int, default=0, help="RestrictVersion bits: 1 X/Sun, 2 Y/Moon, 4 AS/US, 8 OR/UM; 0 all")
    p.add_argument("--card-ot", default="", help="the card's own OT (default: the receiver is the OT)")
    _gift_trainer(p)
    p.set_defaults(func=cmd_gift)

    ph = sub.add_parser("pkhex", help="PKHeX, for a source tree: whether it is here, or build it")
    phsub = ph.add_subparsers(dest="pkhex_command", required=True)
    phsub.add_parser("status", help="where PKHeX is, or what is missing").set_defaults(func=cmd_pkhex)
    phsub.add_parser("build", help="dotnet build it (needs the .NET 10 SDK)").set_defaults(func=cmd_pkhex)

    pl = sub.add_parser("plugins", help="installed plugins (docs/plugins.md)")
    psub = pl.add_subparsers(dest="plugins_command", required=True)
    psub.add_parser("list", help="plugins, what they add and why one failed").set_defaults(func=cmd_plugins)
    p = psub.add_parser("install", help="install a .udsplugin after showing what it does")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true", help="accept: it runs with full access")
    p.set_defaults(func=cmd_plugins)
    p = psub.add_parser("remove", help="remove a plugin")
    p.add_argument("id")
    p.add_argument("--data", action="store_true", help="also delete its saved data")
    p.set_defaults(func=cmd_plugins)
    for name in ("enable", "disable"):
        p = psub.add_parser(name, help=f"turn a plugin {'on' if name == 'enable' else 'off'}")
        p.add_argument("id")
        p.set_defaults(func=cmd_plugins)
    p = sub.add_parser("plugin", help="run a plugin's tool: pokeuds plugin run TOOL -- ARGS")
    pr = p.add_subparsers(dest="plugin_command", required=True)
    p = pr.add_parser("run", help="run a plugin tool's script")
    p.add_argument("tool")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_plugin_run)

    p = sub.add_parser("trade", help="trade with a retail console")
    p.add_argument("game", choices=GAME_KEYS)
    _add_radio(p)
    _add_keys(p)
    p.add_argument("--offer", action="append",
                   help="the .pk6 (X/Y, ORAS) or .pk7 (SM, USUM) to send; repeat it to queue more, traded in order "
                        "(needed unless --online)")
    p.add_argument("--output", default="received", help="folder for the Pokemon received (default: received/)")
    p.add_argument("--role", choices=["join", "host"], default="join",
                   help="join the console's network (default) or host one for it to join")
    p.add_argument("--application-data", metavar="HEX",
                   help="as host: beacon application data, overriding the profile's application_data_hex")
    p.add_argument("--name", default="PokeUDS", help="the Mii name other consoles see")
    p.add_argument("--profile", help="profile file (default profiles/<game>[.local].toml)")
    p.add_argument("--seconds", type=float, default=60.0,
                   help="how long to look for the console (join) or wait for it to join (host)")
    p.add_argument("--listen", type=float, default=20.0, help="Gen 7: how long to record the console once connected")
    p.add_argument("--trades", type=int, help="Gen 6/7: trades before PokeUDS leaves the trade screen "
                                               "(default: one per --offer; more go round the queue again)")
    p.add_argument("--partner", help="Gen 6/7, --role host: the trainer to ask in the PSS or Festival Plaza (default: the first heard)")
    p.add_argument("--trainer", help="Gen 6/7: the trainer name shown in the PSS or plaza (default: the app's trainer, else the offer's OT)")
    p.add_argument("--tid", type=int, help="Gen 6/7: trainer ID shown on the trade screen")
    p.add_argument("--sid", type=int, help="Gen 6/7: secret ID")
    p.add_argument("--online", action="store_true",
                   help="Gen 6/7: trade with a player far away through public relays: their console's Pokemon is "
                        "offered to this one, and each side says yes only once both consoles have (docs/online.md)")
    p.add_argument("--online-code", metavar="CODE",
                   help="with --online (and implies it): the room both players type; without one, PokeUDS meets "
                        "anyone else trading the same games online without a code")
    p.add_argument("--touch-trade", action="store_true", help="Gen 6/7: " + TOUCH_HELP)
    p.set_defaults(func=cmd_trade)

    args = parser.parse_args(argv)
    _safe_output()
    if hasattr(args, "keys_required") and not args.keys and not getattr(args, "radio", "").startswith("demo"):
        args.keys = _settings_keys()           # the app's keys file, when --keys is left out
        # A DS game's gift goes in plain beacons: no console key is involved.
        if not args.keys and args.keys_required and getattr(args, "game", None) not in DS_GAME_KEYS:
            parser.error("--keys aes_keys.txt is needed (or set the keys file in the app's Settings)")
    logging.basicConfig(level=logging.WARNING - 10 * min(args.verbose, 2),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if status.enabled() and os.environ.get("POKEUDS_MANAGED"):
        status.watch_stdin_for_stop()
    try:
        return args.func(args)
    except SystemExit as exc:
        if exc.code not in (None, 0) and not isinstance(exc.code, int):
            status.emit("error", message=str(exc.code))
        raise
    except KeyboardInterrupt:
        status.emit("stopped", reason="user")
        return 130
    except Exception as exc:
        status.emit("error", message=f"{type(exc).__name__}: {exc}")
        raise


if __name__ == "__main__":
    sys.exit(main())
