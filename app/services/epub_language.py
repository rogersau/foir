"""Language normalization, filtering, and EPUB content verification.

FOIR defaults EPUB downloads to English so foreign-language editions that share
an English title (for example a German translation of "Haunting Adeline" whose
``dc:title`` is still "Haunting Adeline") are filtered out before download and
rejected after download if a mirror or catalog mislabels them.

An operator can override the language in Settings (``epub_language``,
``zlib_cli_language``, ``libgen_language``) or set any of them to ``any`` /
``all`` / ``*`` to disable language filtering.
"""

from __future__ import annotations

from html.parser import HTMLParser
import io
import re
from typing import TYPE_CHECKING
import zipfile

from app.db import Database, get_effective_setting

if TYPE_CHECKING:
    from app.services.epub_validation import EpubValidation

ANY_LANGUAGE_VALUES: frozenset[str] = frozenset({"any", "all", "*"})
UNKNOWN_LANGUAGE_VALUES: frozenset[str] = frozenset(
    {"", "und", "mul", "zxx", "unknown", "none", "n/a", "na", "-"}
)

# Map ISO-639-1, ISO-639-2/3, English names, and native names -> ISO-639-1.
_LANGUAGE_ALIASES: dict[str, str] = {
    # English
    "en": "en",
    "eng": "en",
    "english": "en",
    # German
    "de": "de",
    "deu": "de",
    "ger": "de",
    "german": "de",
    "deutsch": "de",
    # French
    "fr": "fr",
    "fra": "fr",
    "fre": "fr",
    "french": "fr",
    "francais": "fr",
    "français": "fr",
    # Spanish
    "es": "es",
    "spa": "es",
    "spanish": "es",
    "espanol": "es",
    "español": "es",
    "castilian": "es",
    # Italian
    "it": "it",
    "ita": "it",
    "italian": "it",
    "italiano": "it",
    # Portuguese
    "pt": "pt",
    "por": "pt",
    "portuguese": "pt",
    "portugues": "pt",
    "português": "pt",
    # Dutch
    "nl": "nl",
    "nld": "nl",
    "dut": "nl",
    "dutch": "nl",
    "nederlands": "nl",
    # Hungarian
    "hu": "hu",
    "hun": "hu",
    "hungarian": "hu",
    "magyar": "hu",
    # Polish
    "pl": "pl",
    "pol": "pl",
    "polish": "pl",
    "polski": "pl",
    # Russian
    "ru": "ru",
    "rus": "ru",
    "russian": "ru",
    "русский": "ru",
    # Swedish
    "sv": "sv",
    "swe": "sv",
    "swedish": "sv",
    "svenska": "sv",
    # Danish
    "da": "da",
    "dan": "da",
    "danish": "da",
    "dansk": "da",
    # Norwegian
    "no": "no",
    "nb": "no",
    "nn": "no",
    "nor": "no",
    "nob": "no",
    "nno": "no",
    "norwegian": "no",
    "norsk": "no",
    # Turkish
    "tr": "tr",
    "tur": "tr",
    "turkish": "tr",
    "turkce": "tr",
    "türkçe": "tr",
    # Czech
    "cs": "cs",
    "ces": "cs",
    "cze": "cs",
    "czech": "cs",
    "cestina": "cs",
    "čeština": "cs",
    # Romanian
    "ro": "ro",
    "ron": "ro",
    "rum": "ro",
    "romanian": "ro",
    "romana": "ro",
    "română": "ro",
    # Finnish
    "fi": "fi",
    "fin": "fi",
    "finnish": "fi",
    "suomi": "fi",
    # Greek
    "el": "el",
    "ell": "el",
    "gre": "el",
    "greek": "el",
    # Ukrainian
    "uk": "uk",
    "ukr": "uk",
    "ukrainian": "uk",
    # Bulgarian
    "bg": "bg",
    "bul": "bg",
    "bulgarian": "bg",
    # Croatian / Serbian / Slovak / Slovenian
    "hr": "hr",
    "hrv": "hr",
    "croatian": "hr",
    "sr": "sr",
    "srp": "sr",
    "serbian": "sr",
    "sk": "sk",
    "slk": "sk",
    "slo": "sk",
    "slovak": "sk",
    "sl": "sl",
    "slv": "sl",
    "slovenian": "sl",
    # Asian / Middle Eastern
    "ja": "ja",
    "jpn": "ja",
    "japanese": "ja",
    "zh": "zh",
    "zho": "zh",
    "chi": "zh",
    "chinese": "zh",
    "ko": "ko",
    "kor": "ko",
    "korean": "ko",
    "ar": "ar",
    "ara": "ar",
    "arabic": "ar",
    "he": "he",
    "iw": "he",
    "heb": "he",
    "hebrew": "he",
    "hi": "hi",
    "hin": "hi",
    "hindi": "hi",
    "id": "id",
    "ind": "id",
    "indonesian": "id",
    "vi": "vi",
    "vie": "vi",
    "vietnamese": "vi",
}

# Explicit non-English edition markers in book titles/details.
# Deliberately scoped to parenthetical/bracketed tags or explicit "<lang> edition"
# phrases so legitimate English titles like "The French Lieutenant's Woman" pass.
_NON_ENGLISH_NAMES = (
    r"german|deutsch(?:e)?|french|fran[cç]ais(?:e)?|spanish|espa[nñ]ol(?:a)?|"
    r"italian|italiano|italiana|portuguese|portugu[eê]s(?:a)?|dutch|nederlands|"
    r"polish|polski|hungarian|magyar|russian|turkish|t[uü]rk[cç]e|swedish|svenska|"
    r"danish|dansk|norwegian|norsk|czech|[cč]e[sš]tina|romanian|rom[aâ]n[aă]|"
    r"finnish|greek|ukrainian|japanese|chinese|korean|arabic|hebrew"
)
_FOREIGN_EDITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"[\(\[\{{]\s*(?:{_NON_ENGLISH_NAMES})(?:\s+(?:edition|ausgabe|version|translation|[eé]dition|edici[oó]n|edizione|edi[cç][aã]o))?\s*[\)\]\}}]",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:{_NON_ENGLISH_NAMES})\s+(?:edition|ausgabe|translation)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:deutsche\s+ausgabe|[eé]dition\s+fran[cç]aise|edici[oó]n\s+en\s+espa[nñ]ol|"
        r"edizione\s+italiana|edi[cç][aã]o\s+(?:em\s+)?portugu[eê]s|magyar\s+kiad[aá]s)\b",
        re.IGNORECASE,
    ),
)

# High-frequency function words for prose language verification.
_LANG_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "the", "and", "to", "of", "that", "was", "his", "her", "with", "had",
            "you", "she", "not", "but", "they", "from", "have", "this", "were",
            "would", "there", "their", "what", "been", "could", "said", "into",
            "when", "your", "about", "out", "him", "for", "are", "all", "one",
            "our", "who", "which", "will", "just", "like", "back", "over", "then",
            "them", "more", "only", "now", "than", "my", "we", "he", "it",
        }
    ),
    "de": frozenset(
        {
            "der", "die", "das", "und", "ich", "nicht", "sie", "ein", "eine",
            "mit", "sich", "auf", "für", "ist", "war", "dem", "den", "von", "zu",
            "es", "als", "auch", "noch", "nach", "wie", "oder", "aber", "wir",
            "ihm", "ihr", "mich", "mir", "dich", "dir", "schon", "wenn", "habe",
            "hatte", "dass", "über", "aus", "bei", "zum", "zur", "kein", "keine",
            "einen", "einem", "einer", "sind", "durch", "seine", "meine", "wieder",
        }
    ),
    "fr": frozenset(
        {
            "les", "des", "une", "que", "est", "dans", "pour", "pas", "qui",
            "sur", "avec", "plus", "mais", "par", "tout", "elle", "nous", "vous",
            "sont", "cette", "comme", "fait", "bien", "sans", "être", "avoir",
            "aussi", "leur", "très", "même", "était", "avait", "étaient", "aux",
            "ses", "ces", "ont", "peut", "lui", "moi", "toi", "son", "mon", "ton",
            "nos", "vos", "leurs", "dont", "suis", "chez", "sous", "quand",
        }
    ),
    "es": frozenset(
        {
            "que", "los", "las", "una", "por", "con", "para", "pero", "como",
            "más", "sobre", "entre", "está", "estaba", "había", "todo", "toda",
            "todos", "eran", "desde", "hacia", "hasta", "cuando", "donde",
            "porque", "también", "muy", "sin", "sus", "ella", "ellos", "nosotros",
            "del", "uno", "unos", "unas", "este", "esta", "estos", "estas", "eso",
            "esa", "ese", "era", "fue", "son", "ser", "hay", "nos", "les", "pero",
        }
    ),
    "it": frozenset(
        {
            "che", "non", "per", "una", "con", "sono", "della", "delle", "degli",
            "nella", "questo", "questa", "come", "anche", "tutto", "tutti",
            "aveva", "era", "suoi", "loro", "dal", "alla", "sulla", "più",
            "essere", "stato", "molto", "perché", "quando", "sempre", "gli",
            "nel", "dei", "del", "sul", "tra", "fra", "mio", "mia", "suo", "sua",
            "noi", "voi", "lui", "lei", "cui", "dove", "dopo", "prima", "ancora",
        }
    ),
    "pt": frozenset(
        {
            "que", "não", "com", "uma", "para", "por", "mais", "como", "mas",
            "foi", "pelo", "pela", "das", "dos", "são", "tem", "seu", "sua",
            "seus", "suas", "era", "estava", "tinha", "tudo", "muito", "também",
            "quando", "onde", "porque", "sobre", "sem", "depois", "antes",
            "entre", "ainda", "isso", "esse", "essa", "este", "esta", "ela",
            "ele", "eles", "elas", "nós", "você", "vocês", "nos", "lhe", "deles",
        }
    ),
    "nl": frozenset(
        {
            "het", "een", "van", "niet", "dat", "met", "zijn", "voor", "maar",
            "zich", "ook", "haar", "nog", "naar", "uit", "dan", "wel", "mijn",
            "wat", "had", "was", "deze", "geen", "tot", "door", "bij", "over",
            "waar", "toen", "werd", "hij", "zij", "wij", "jullie", "hun", "ons",
            "onze", "alle", "veel", "meer", "heeft", "hebben", "kan", "kunnen",
            "zou", "zouden", "als", "aan", "omdat", "want",
        }
    ),
    "hu": frozenset(
        {
            "hogy", "nem", "egy", "meg", "volt", "van", "csak", "már", "még",
            "mint", "vagy", "azt", "ezt", "aki", "ami", "pedig", "mert", "amikor",
            "akkor", "nagyon", "minden", "sem", "nincs", "kell", "lehet", "voltak",
            "vagyok", "ezért", "azért", "után", "előtt", "alatt", "felett",
            "között", "felé", "ellen", "nélkül", "szerint", "egyik", "másik",
            "ilyen", "olyan", "valami", "semmi", "mindenki", "senki", "mégis",
        }
    ),
    "pl": frozenset(
        {
            "nie", "się", "jest", "jak", "ale", "tylko", "przez", "jako", "jego",
            "jej", "tego", "tym", "tak", "czy", "już", "może", "był", "była",
            "było", "były", "bardzo", "przed", "kiedy", "gdzie", "który", "która",
            "które", "wszystko", "jeszcze", "sobie", "mnie", "mój", "moja",
            "nasz", "ich", "dla", "nad", "pod", "bez", "oraz", "więc", "jednak",
        }
    ),
    "sv": frozenset(
        {
            "och", "att", "det", "som", "för", "med", "inte", "den", "han", "hon",
            "var", "jag", "till", "sig", "har", "från", "men", "ett", "hade",
            "eller", "kan", "ska", "skulle", "efter", "över", "under", "utan",
            "mellan", "deras", "hennes", "hans", "mina", "dina", "vara", "blev",
            "blir", "bara", "när", "där", "här", "också", "sedan", "mycket",
        }
    ),
    "da": frozenset(
        {
            "og", "det", "att", "som", "ikke", "med", "for", "til", "han", "hun",
            "var", "jeg", "sig", "har", "fra", "men", "havde", "eller", "kan",
            "skal", "skulle", "efter", "over", "under", "uden", "mellem", "deres",
            "hendes", "hans", "være", "blev", "bliver", "bare", "når", "hvor",
            "også", "meget", "denne", "dette", "disse", "nogle", "noget",
        }
    ),
    "tr": frozenset(
        {
            "bir", "ve", "bu", "için", "ile", "ama", "çok", "daha", "gibi",
            "kadar", "olan", "olarak", "ben", "sen", "biz", "siz", "onlar",
            "değil", "var", "yok", "sonra", "önce", "şimdi", "zaman", "her",
            "hiç", "bile", "çünkü", "ancak", "fakat", "eğer", "nasıl", "neden",
            "nerede", "kim", "beni", "bana", "seni", "sana", "onu", "ona",
        }
    ),
    "ro": frozenset(
        {
            "care", "este", "sunt", "pentru", "dar", "sau", "fost", "mai", "din",
            "într", "prin", "după", "până", "când", "unde", "cum", "dacă",
            "doar", "încă", "foarte", "mult", "toate", "toți", "aceasta", "acest",
            "aceste", "acești", "lui", "lor", "mea", "meu", "tău", "său", "noastră",
            "avea", "erau", "era", "spus", "însă", "așa", "nimic", "ceva",
        }
    ),
    "cs": frozenset(
        {
            "jsem", "jsou", "byl", "byla", "bylo", "byly", "ale", "jako", "jen",
            "jeho", "její", "toho", "tom", "tak", "nebo", "už", "může", "velmi",
            "před", "když", "kde", "který", "která", "které", "všechno", "ještě",
            "sobě", "mně", "můj", "moje", "náš", "jejich", "pro", "nad", "pod",
            "bez", "však", "proto", "než", "kdyby", "aby", "jsme", "jste",
        }
    ),
}

_SKIP_FRONTMATTER_TOKENS = (
    "toc",
    "nav",
    "cover",
    "copyright",
    "colophon",
    "titlepage",
    "title-page",
    "title_page",
    "halftitle",
    "imprint",
    "legal",
)


def is_any_language(raw: str | None) -> bool:
    return (raw or "").strip().lower() in ANY_LANGUAGE_VALUES


def normalize_language_code(raw: str | None) -> str:
    """Normalize a language name or BCP-47 / ISO-639 tag to a 2-letter code.

    Returns ``""`` for empty, unknown, or undetermined values (e.g. ``und``).
    """
    text = (raw or "").strip().lower()
    if not text or text in UNKNOWN_LANGUAGE_VALUES or text in ANY_LANGUAGE_VALUES:
        return ""
    # Strip trailing parentheticals or regional detail, e.g. "English (US)"
    cleaned = re.split(r"[\(\[,;/]", text, maxsplit=1)[0].strip()
    if cleaned in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[cleaned]
    # BCP-47 primary subtag: "en-US" / "en_GB" / "de-AT"
    primary = re.split(r"[-_\s]+", cleaned, maxsplit=1)[0].strip()
    if primary in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[primary]
    if primary in UNKNOWN_LANGUAGE_VALUES:
        return ""
    return primary


def effective_epub_language(db: Database, source_id: str = "") -> str:
    """Return the configured language filter for downloads, or ``""`` if disabled.

    Defaults to ``"english"`` unless explicitly overridden to another language
    or disabled with ``"any"`` / ``"all"`` / ``"*"``.
    """
    raw = ""
    if source_id == "zlib_cli":
        raw = str(get_effective_setting(db, "zlib_cli_language") or "").strip()
    elif source_id == "libgen":
        raw = str(get_effective_setting(db, "libgen_language") or "").strip()
    if not raw:
        raw = str(get_effective_setting(db, "epub_language") or "").strip()
    if not raw:
        return "english"
    if is_any_language(raw):
        return ""
    return raw


def language_matches(
    candidate_lang: str | None,
    desired_lang: str | None,
    *,
    allow_unknown: bool = False,
) -> bool:
    """True when ``candidate_lang`` satisfies ``desired_lang``."""
    want_raw = (desired_lang or "").strip()
    if not want_raw or is_any_language(want_raw):
        return True
    want = normalize_language_code(want_raw)
    if not want:
        return True
    have = normalize_language_code(candidate_lang)
    if not have:
        return allow_unknown
    return have == want


def has_foreign_edition_marker(text: str | None, desired_lang: str | None = "english") -> bool:
    """True when a title/details string explicitly advertises a non-English edition."""
    want = normalize_language_code(desired_lang)
    if want != "en":
        return False
    sample = (text or "").strip()
    if not sample:
        return False
    return any(pat.search(sample) for pat in _FOREIGN_EDITION_PATTERNS)


class _BodyTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in ("script", "style", "head", "title"):
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style", "head", "title") and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self.parts.append(data)


def _classify_non_latin_script(text: str) -> str:
    """Return a non-English language/script tag if >35% of letters are non-Latin."""
    latin = 0
    scripts: dict[str, int] = {
        "ru": 0,  # Cyrillic
        "el": 0,  # Greek
        "ar": 0,  # Arabic
        "he": 0,  # Hebrew
        "zh": 0,  # CJK ideographs
        "ja": 0,  # Hiragana/Katakana
        "ko": 0,  # Hangul
        "hi": 0,  # Devanagari
    }
    other_non_latin = 0
    for ch in text:
        if not ch.isalpha():
            continue
        code = ord(ch)
        if code <= 0x024F or (0x1E00 <= code <= 0x1EFF):
            latin += 1
        elif 0x0400 <= code <= 0x052F:
            scripts["ru"] += 1
        elif 0x0370 <= code <= 0x03FF:
            scripts["el"] += 1
        elif 0x0600 <= code <= 0x06FF:
            scripts["ar"] += 1
        elif 0x0590 <= code <= 0x05FF:
            scripts["he"] += 1
        elif 0x3040 <= code <= 0x30FF:
            scripts["ja"] += 1
        elif 0xAC00 <= code <= 0xD7AF:
            scripts["ko"] += 1
        elif 0x4E00 <= code <= 0x9FFF:
            scripts["zh"] += 1
        elif 0x0900 <= code <= 0x097F:
            scripts["hi"] += 1
        else:
            other_non_latin += 1

    non_latin = sum(scripts.values()) + other_non_latin
    total = latin + non_latin
    if total < 200 or (non_latin / total) <= 0.35:
        return ""
    if scripts["ja"] >= 40:
        return "ja"
    best_script, best_count = max(scripts.items(), key=lambda kv: kv[1])
    return best_script if best_count > 0 else "non-latin"


def detect_epub_text_language(data: bytes, *, min_words: int = 150) -> str:
    """Detect the primary language of an EPUB's prose body text.

    Returns a canonical 2-letter code (e.g. ``"en"``, ``"de"``, ``"fr"``) only
    when the text sample is large enough and unambiguously matches a language;
    otherwise returns ``""``. Never raises.
    """
    if not data:
        return ""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return ""

    chunks: list[str] = []
    total_chars = 0
    try:
        with zf:
            html_infos = [
                info
                for info in zf.infolist()
                if not info.is_dir()
                and info.filename.lower().endswith((".xhtml", ".html", ".htm"))
                and info.file_size > 0
            ]
            if not html_infos:
                return ""
            # Prefer story chapters over frontmatter, largest first.
            story_infos = [
                info
                for info in html_infos
                if not any(tok in info.filename.lower() for tok in _SKIP_FRONTMATTER_TOKENS)
            ]
            ordered = sorted(
                story_infos or html_infos,
                key=lambda info: info.file_size,
                reverse=True,
            )
            for info in ordered[:5]:
                try:
                    raw = zf.read(info.filename).decode("utf-8", "ignore")
                except Exception:
                    continue
                parser = _BodyTextExtractor()
                try:
                    parser.feed(raw)
                    parser.close()
                except Exception:
                    pass
                text = " ".join(parser.parts)
                if text:
                    chunks.append(text)
                    total_chars += len(text)
                    if total_chars >= 20_000:
                        break
    except Exception:
        return ""

    sample = " ".join(chunks)[:25_000]
    if not sample.strip():
        return ""

    script_lang = _classify_non_latin_script(sample)
    if script_lang:
        return script_lang

    words = re.findall(r"[^\W\d_]+", sample.lower(), flags=re.UNICODE)
    total_words = len(words)
    if total_words < min_words:
        return ""

    rates: dict[str, float] = {
        lang: sum(1 for w in words if w in stopwords) / total_words
        for lang, stopwords in _LANG_STOPWORDS.items()
    }
    ranked = sorted(rates.items(), key=lambda kv: kv[1], reverse=True)
    best_lang, best_rate = ranked[0]
    second_rate = ranked[1][1] if len(ranked) > 1 else 0.0
    en_rate = rates["en"]

    if best_lang == "en":
        if en_rate >= 0.12 and en_rate >= second_rate * 1.4:
            return "en"
        return ""

    # Strong non-English signal (well separated from English).
    if best_rate >= 0.08 and best_rate >= en_rate * 1.8:
        return best_lang
    if en_rate < 0.03 and best_rate >= 0.05:
        return best_lang
    return ""


def epub_matches_language(
    validation: EpubValidation,
    data: bytes,
    desired_lang: str | None,
) -> tuple[bool, str, str]:
    """Verify that a validated EPUB matches ``desired_lang``.

    Checks, in order:
    1. OPF ``dc:language`` metadata (rejects explicit non-matching tags like ``de`` or ``fr``),
    2. EPUB ``dc:title`` for explicit foreign-edition markers (e.g. ``(German Edition)``),
    3. Body prose language detection (catches untagged or mis-tagged foreign EPUBs).

    Returns ``(ok, detected_language, rejection_reason)``.
    """
    want_raw = (desired_lang or "").strip()
    if not want_raw or is_any_language(want_raw):
        return True, validation.language, ""

    want_code = normalize_language_code(want_raw)
    if not want_code:
        return True, validation.language, ""

    # 1. Check OPF dc:language values.
    declared = [lang for lang in (validation.languages or ([validation.language] if validation.language else [])) if lang]
    known_declared = [normalize_language_code(lang) for lang in declared]
    known_declared = [code for code in known_declared if code]
    if known_declared and want_code not in known_declared:
        primary = validation.language or declared[0]
        return (
            False,
            primary,
            f"EPUB dc:language is '{primary}', expected '{want_raw}'.",
        )

    # 2. Check OPF dc:title for explicit foreign-edition tags.
    if has_foreign_edition_marker(validation.title, want_raw):
        return (
            False,
            validation.language or "foreign",
            f"EPUB title indicates a non-{want_raw} edition ('{validation.title}').",
        )

    # 3. Check actual body prose (catches untagged or mis-tagged foreign EPUBs).
    prose_lang = detect_epub_text_language(data)
    if prose_lang and prose_lang != want_code:
        return (
            False,
            prose_lang,
            f"EPUB body text appears to be '{prose_lang}', expected '{want_raw}'.",
        )

    return True, validation.language or prose_lang, ""
