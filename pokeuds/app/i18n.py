"""The app's language: English, a built-in machine translation, or a language pack (a data-only plugin,
docs/plugins.md, Language packs).

Built-in languages are ``data/lang/<locale>.toml``, made from the template by ``scripts/translate_strings.py``
(machine translations, labelled as such in Settings); ``data/lang/languages.toml`` names them. A pack for the same
language (its locale, or its primary language: es-MX over es) is laid over the built-in one: its strings win, and
what it leaves out falls back to the machine translation, then to English.

The app's pages are written in English. A pack's ``strings.toml`` maps English text to its translation:

    "Choose a Pokemon to offer: from the bank, Build one, or a file" = "Elige un Pokemon para ofrecer: ..."
    "Built {value0} and kept it in the bank." = "Se creo {value0} y se guardo en el banco."

A key with ``{name}`` fields is a template: it matches text whose literal parts are the same, the fields
standing for anything, and the translation keeps the same fields (they may move). The template of every string
the app shows is ``pokeuds/app/data/strings.en.toml`` (scripts/extract_strings.py). Text a pack does not cover
stays English; so do logs, file names and what the command line prints.
"""

from __future__ import annotations

import functools
import re
import string
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

TEMPLATE = Path(__file__).with_name("data") / "strings.en.toml"
LANG = Path(__file__).with_name("data") / "lang"
BUILTIN = "builtin:"                 # a built-in language's choice in the settings: builtin:<locale>
OFFERED_SHARE = 0.9                  # a built-in language is offered once it covers this much of the app: one being
                                     # translated (scripts/translate_strings.py saves as it goes) stays out of Settings
MAX_STRINGS_BYTES = 4 << 20
FIELD = re.compile(r"\{(\w+)\}")
_QUOTED = r'"([^"\\\x00-\x1f\x7f]*(?:\\["\\n][^"\\\x00-\x1f\x7f]*)*)"'      # a TOML string whose only escapes are \" \\ \n
_LINE = re.compile(f"{_QUOTED} = {_QUOTED}")


def fields(text: str) -> list[str]:
    """The named fields of a template; ValueError on bad format syntax."""
    if "{" not in text and "}" not in text:
        return []
    names = []
    for literal, name, spec, conversion in string.Formatter().parse(text):
        if name is not None:
            if not name.isidentifier() or spec or conversion:
                raise ValueError(f"{text!r}: a field is a plain {{name}}")
            names.append(name)
    return names


class Template:
    """A string with fields, and its translation: it matches text whose literal parts are the same. Most text is for
    other templates, so the longest literal part is looked for first, and the pattern made when a text has it."""

    def __init__(self, key: str, translation: str) -> None:
        self.key, self.translation = key, translation
        literals = FIELD.split(key)[::2]
        self.literal = "".join(literals)
        self._needle = max(literals, key=len)

    @functools.cached_property
    def _pattern(self) -> re.Pattern:
        first, *rest = FIELD.split(self.key)           # literal, field, literal, field, literal...
        pattern, seen = re.escape(first), set()
        for name, literal in zip(rest[::2], rest[1::2]):
            pattern += (f"(?P={name})" if name in seen else f"(?P<{name}>.+?)") + re.escape(literal)
            seen.add(name)
        return re.compile(pattern, re.DOTALL)

    def match(self, text: str) -> dict[str, str] | None:
        """What the fields stand for in ``text``; None when it is not this template's."""
        if self._needle not in text or (m := self._pattern.fullmatch(text)) is None:
            return None
        return m.groupdict()


@dataclass
class Catalog:
    locale: str = ""
    name: str = "English"
    exact: dict[str, str] = field(default_factory=dict)
    templates: list[Template] = field(default_factory=list)      # longest literal text first
    font_family: str = ""
    machine: str = ""                  # a built-in machine translation: its tag, in the language (Settings shows it)

    def __post_init__(self) -> None:
        self._from_template = functools.lru_cache(maxsize=4096)(self._from_template)    # pages show the same text again

    def __bool__(self) -> bool:
        return bool(self.exact or self.templates)

    def tr(self, text: str) -> str:
        if not text or not self:
            return text
        if (hit := self.exact.get(text)) is not None:
            return hit
        if "{" in text or len(text) > 4096:
            return text
        return self._from_template(text)

    def _from_template(self, text: str) -> str:
        for template in self.templates:
            if (values := template.match(text)) is not None:
                return template.translation.format(**{name: self.tr(value) for name, value in values.items()})
        return text


def _table(text: str) -> dict:
    """What ``tomllib.loads`` gives, several times sooner for a file of one ``"text" = "translation"`` a line, as
    every strings file the scripts write is. Anything else in it, and tomllib reads the whole file."""
    out = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if (m := _LINE.fullmatch(line)) is None or (key := _unescaped(m[1])) in out:
            return tomllib.loads(text)
        out[key] = _unescaped(m[2])
    return out


def _unescaped(quoted: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], quoted) if "\\" in quoted else quoted


def parse(raw: bytes, where: str = "strings.toml") -> dict[str, str]:
    """A pack's strings, checked: text values only, and each translation with exactly its key's fields."""
    if len(raw) > MAX_STRINGS_BYTES:
        raise ValueError(f"{where} is larger than {MAX_STRINGS_BYTES >> 20} MB")
    try:
        table = _table(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{where}: {exc}") from None
    out = {}
    for key, value in table.items():
        if not isinstance(value, str):
            raise ValueError(f"{where}: {key!r} is not text")
        try:
            want, got = sorted(fields(key)), sorted(fields(value))
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from None
        if want != got:
            raise ValueError(f"{where}: {key!r} has the fields {want or 'none'}, its translation {got or 'none'}")
        out[key] = value
    return out


def _strings(path: Path) -> dict[str, str]:
    """A shipped strings file, read again only when it has changed."""
    about = path.stat()
    return _read(path, about.st_mtime_ns, about.st_size)


@functools.lru_cache(maxsize=32)
def _read(path: Path, *_as_it_was: int) -> dict[str, str]:
    return parse(path.read_bytes(), str(path))


def build(strings: dict[str, str], locale: str = "", name: str = "", font_family: str = "", machine: str = "") -> Catalog:
    exact, templates = {}, []
    for key, value in strings.items():
        if fields(key):
            templates.append(Template(key, value))
        else:
            exact[key] = value
    templates = [t for t in templates if sum(c.isalpha() for c in t.literal) >= 3]      # else it would match anything
    templates.sort(key=lambda t: len(t.literal), reverse=True)
    return Catalog(locale, name or locale, exact, templates, font_family, machine)


# -- the built-in languages -------------------------------------------------------------------------

@dataclass
class BuiltIn:
    locale: str
    name: str                          # in its own language: 日本語, Français...
    path: Path
    tag: str = ""                      # "machine translation" in the language itself: 機械翻訳, Traduction automatique

    @property
    def id(self) -> str:
        return BUILTIN + self.locale

    def strings(self) -> dict[str, str]:
        return _strings(self.path)

    def label(self) -> str:
        """The name and the machine-translation tag, both in the language itself: "Français · Traduction automatique"."""
        return f"{self.name} · {self.tag}" if self.tag else self.name


def languages() -> dict[str, dict]:
    """``data/lang/languages.toml``: every language the app is translated into, generated or not, by locale."""
    try:
        return tomllib.loads((LANG / "languages.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def built_in(only: list[str] | None = None) -> list[BuiltIn]:
    """The built-in languages this copy of the app carries: those in ``languages.toml`` whose strings cover at least
    ``OFFERED_SHARE`` of the app (a file that is missing, broken or still being made is not offered). With ``only``,
    just those locales are read."""
    wanted = template()
    out = []
    for locale, meta in languages().items():
        if not isinstance(meta, dict) or (only is not None and locale not in only):
            continue
        language = BuiltIn(locale, str(meta.get("name", locale)), LANG / f"{locale}.toml", str(meta.get("tag", "")))
        try:
            strings = language.strings()
        except (OSError, ValueError):
            continue
        covered = sum(key in strings for key in wanted) if wanted else len(strings)
        if strings and covered >= OFFERED_SHARE * len(wanted):
            out.append(language)
    return out


def built_in_for(locale: str) -> BuiltIn | None:
    """The built-in language a pack for ``locale`` is laid over: the same locale, else its primary language."""
    same, primary = locale.lower(), locale.split("-")[0].lower()
    found = {b.locale.lower(): b for b in built_in([x for x in languages() if x.lower() in (same, primary)])}
    return found.get(same) or found.get(primary)


# -- the packs and the choice -----------------------------------------------------------------------

@dataclass
class Pack:
    id: str
    name: str
    locale: str
    folder: Path
    strings: str = "strings.toml"
    font_family: str = ""


def packs() -> list[Pack]:
    """Language packs that are on and accepted (POKEUDS_PLUGINS folders included)."""
    from .. import plugins

    out = []
    for p in plugins.discover():
        if not (p.enabled and p.consented) or p.error:
            continue
        try:
            manifest = plugins.read_manifest((p.folder / "plugin.toml").read_bytes())
        except (OSError, ValueError):
            continue
        if manifest.get("locale"):
            out.append(Pack(p.id, p.name, str(manifest["locale"]), p.folder, str(manifest.get("strings", "strings.toml")),
                            str(manifest.get("font_family", ""))[:100]))
    return out


_current = Catalog()


def current() -> Catalog:
    return _current


def select(choice: str) -> Catalog:
    """Use a language: "" for English, ``builtin:<locale>`` for a built-in one, else a pack by its plugin id, laid
    over the built-in language it is for. One that is gone or broken falls back to English."""
    global _current
    _current = Catalog()
    if choice.startswith(BUILTIN):
        for language in built_in([choice[len(BUILTIN):]]):
            _current = build(language.strings(), language.locale, language.name, machine=language.tag or language.name)
    elif choice:
        for pack in packs():
            if pack.id == choice:
                try:
                    strings = parse((pack.folder / pack.strings).read_bytes(), f"{pack.id}: {pack.strings}")
                except (OSError, ValueError):
                    break
                if (under := built_in_for(pack.locale)) is not None:
                    strings = {**under.strings(), **strings}
                _current = build(strings, pack.locale, pack.name, pack.font_family)
                break
    return _current


def tr(text: str) -> str:
    return _current.tr(text)


def template() -> dict[str, str]:
    """Every string the app shows, English to English (the pack template)."""
    try:
        return _strings(TEMPLATE)
    except OSError:
        return {}
