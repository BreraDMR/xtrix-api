"""SMS text in the GSM 7-bit alphabet where the language allows it (W67, R24).

A text with one character outside the alphabet goes as Unicode: 70 characters a part instead of 160, so a usual
Czech reminder costs two parts. Czech, Slovak and Polish read fine without the diacritics the alphabet lacks
(ä, ö, ü, ß, é and a few others are in it and stay); typographic quotes, dashes and the ellipsis become plain ones.
Scripts with no Latin spelling here (Cyrillic, Greek beyond the alphabet) stay as they are and go as Unicode;
in a text that is Latin otherwise, emoji and other symbols are left out.
"""
import math
import re
import unicodedata

# GSM 03.38: the basic table and the extension table (an extended character takes two places)
GSM_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM_EXTENDED = frozenset("^{}\\[~]|€\f")

# characters NFKD does not take apart into a letter and a mark
_SPELLED = {
    "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ħ": "h", "Ħ": "H", "ı": "i", "œ": "oe", "Œ": "OE",
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "«": '"', "»": '"', "‹": "'", "›": "'", "–": "-", "—": "-", "‒": "-", "−": "-", "‐": "-", "‑": "-",
    "•": "-", "\t": " ",
}


_SPACES = re.compile(r" {2,}")
_SPACE_BEFORE = re.compile(r" ([!?.,:;])")


def _gsm(char: str) -> bool:
    return char in GSM_BASIC or char in GSM_EXTENDED


def is_gsm7(text: str) -> bool:
    return all(_gsm(char) for char in text)


def plain_latin(text: str) -> str:
    """The text with every character outside the GSM alphabet spelled inside it where there is a way."""
    out = []
    for char in text:
        if _gsm(char):
            out.append(char)
            continue
        spelled = _SPELLED.get(char)
        if spelled is None:
            base = "".join(part for part in unicodedata.normalize("NFKD", char) if not unicodedata.combining(part))
            spelled = base if base and is_gsm7(base) else char
        out.append(spelled)
    text = "".join(out)
    left = [char for char in text if not _gsm(char)]
    if left and not any(unicodedata.category(char)[0] in "LMN" for char in left):
        # only symbols (an emoji) kept the text in Unicode - twice the parts; letters (Cyrillic) would keep it anyway
        text = _SPACES.sub(" ", "".join(char for char in text if _gsm(char))).strip(" ")
        text = _SPACE_BEFORE.sub(r"\1", text)
    return text


def sms_parts(text: str, unicode: bool = False) -> tuple[str, int]:
    """("gsm7" or "unicode", parts) as the networks bill them: 160/153 places, or 70/67 UTF-16 units.

    `unicode` - the text is sent as Unicode even though it would fit the 7-bit alphabet.
    """
    if not unicode and is_gsm7(text):
        size = sum(2 if char in GSM_EXTENDED else 1 for char in text)
        single, multi, encoding = 160, 153, "gsm7"
    else:
        size = len(text.encode("utf-16-le")) // 2
        single, multi, encoding = 70, 67, "unicode"
    if size == 0:
        return encoding, 0
    return encoding, 1 if size <= single else math.ceil(size / multi)
