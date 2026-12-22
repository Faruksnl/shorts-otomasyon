"""Seslendirme öncesi Türkçe metin düzeltmeleri: sayıları yazıya çevirir.
Çok dilli sesler rakamları bazen İngilizce ya da duraksayarak okuyor;
yazıyla verince Türkçe ve akıcı okunuyor."""
import re

ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
SCALES = [(10**9, "milyar"), (10**6, "milyon"), (1000, "bin")]


def _below_1000(n: int) -> str:
    parts = []
    h, r = divmod(n, 100)
    if h:
        parts.append(("" if h == 1 else ONES[h] + " ") + "yüz")
    t, o = divmod(r, 10)
    if t:
        parts.append(TENS[t])
    if o:
        parts.append(ONES[o])
    return " ".join(parts)


def cardinal(n: int) -> str:
    if n == 0:
        return "sıfır"
    words = []
    for value, name in SCALES:
        q, n = divmod(n, value)
        if q:
            words.append(name if (value == 1000 and q == 1) else f"{cardinal(q)} {name}")
    if n:
        words.append(_below_1000(n))
    return " ".join(words)


def ordinal(n: int) -> str:
    w = cardinal(n)
    last = w[-1]
    vowels = "aeıioöuü"
    last_vowel = next((c for c in reversed(w) if c in vowels), "e")
    suffix = {"a": "ıncı", "ı": "ıncı", "e": "inci", "i": "inci",
              "o": "uncu", "u": "uncu", "ö": "üncü", "ü": "üncü"}[last_vowel]
    if last in vowels:
        suffix = suffix[1:]
    return w + suffix


def numbers_to_words(text: str) -> str:
    # yüzde işareti: %40 -> yüzde kırk
    text = re.sub(r"%\s?(\d+)", lambda m: "yüzde " + cardinal(int(m.group(1))), text)
    # sıra sayıları: "100. golü" -> "yüzüncü golü" (noktadan sonra küçük harfle devam ediyorsa)
    text = re.sub(r"\b(\d{1,9})\.(?=\s+[a-zçğıöşü])",
                  lambda m: ordinal(int(m.group(1))), text)
    # binlik ayraçlı sayılar: 1.000 -> 1000
    text = re.sub(r"\b(\d{1,3}(?:\.\d{3})+)\b", lambda m: m.group(1).replace(".", ""), text)
    # ondalık: 2,5 -> iki virgül beş
    text = re.sub(r"\b(\d+),(\d+)\b",
                  lambda m: f"{cardinal(int(m.group(1)))} virgül {cardinal(int(m.group(2)))}", text)
    # ek almış sayılar: 2022'de -> iki bin yirmi ikide
    text = re.sub(r"\b(\d{1,9})['’]([a-zçğıöşü]+)",
                  lambda m: cardinal(int(m.group(1))) + m.group(2), text)
    # kalan tüm sayılar
    text = re.sub(r"\b\d{1,9}\b", lambda m: cardinal(int(m.group(0))), text)
    return text
