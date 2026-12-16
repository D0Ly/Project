"""Запись корейских названий кириллицей (упрощённая система Концевича).

Нужна для городов и районов, которых нет в словаре: 안산 → Ансан, 평택 → Пхёнтхэк.
"""
from __future__ import annotations

import re

_INITIAL = ["к", "кк", "н", "т", "тт", "р", "м", "п", "пп", "с", "сс", "", "ч", "чч",
            "чх", "кх", "тх", "пх", "х"]
# После гласной или сонорного (ㄴ ㄹ ㅁ ㅇ) глухие озвончаются.
_VOICED = {0: "г", 3: "д", 7: "б", 12: "дж"}
_VOWEL = ["а", "э", "я", "йя", "о", "е", "ё", "е", "о", "ва", "вэ", "ве", "ё", "у",
          "во", "ве", "ви", "ю", "ы", "ый", "и"]
_VOWEL_START = {5: "э", 7: "йе"}      # в начале слова
_FINAL = ["", "к", "к", "к", "н", "н", "н", "т", "ль", "к", "м", "ль", "ль", "ль", "п",
          "ль", "м", "п", "п", "т", "т", "н", "т", "т", "к", "т", "п", "т"]
# Конечная согласная перед слогом, начинающимся с гласной.
_FINAL_LINK = {1: "г", 4: "н", 7: "д", 8: "р", 16: "м", 17: "б", 19: "с", 20: "сс",
               21: "нъ", 22: "дж", 23: "чх", 24: "кх", 25: "тх", 26: "пх", 27: ""}
_SONORANT_FINALS = {4, 8, 16, 21}
_W_VOWELS = {9, 10, 11, 14, 15, 16}

_SYL = re.compile(r"[가-힣]+")


def has_hangul(text: str | None) -> bool:
    return bool(text) and bool(re.search(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text))


def _word(word: str) -> str:
    out: list[str] = []
    prev_final = None  # None — начало слова
    sylls = [divmod(ord(ch) - 0xAC00, 588) for ch in word]
    sylls = [(i, *divmod(rest, 28)) for i, rest in sylls]
    for n, (ini, vow, fin) in enumerate(sylls):
        # начальная согласная
        if ini == 11:
            c = ""
        elif prev_final is None:
            c = _INITIAL[ini]
        elif ini == 5:  # ㄹ
            c = "л" if prev_final == 8 else ("н" if prev_final in (16, 21) else
                                             ("л" if prev_final == 4 else "р"))
        elif ini == 2 and prev_final == 8:  # ㄹ + ㄴ → лл
            c = "л"
        elif (prev_final == 0 or prev_final in _SONORANT_FINALS) and ini in _VOICED:
            c = _VOICED[ini]
        else:
            c = _INITIAL[ini]
        # гласная
        v = _VOWEL_START.get(vow, _VOWEL[vow]) if (prev_final is None and ini == 11) else _VOWEL[vow]
        # конечная согласная зависит от следующего слога
        f = _FINAL[fin]
        if fin and n + 1 < len(sylls):
            nini, nvow, _ = sylls[n + 1]
            if nini == 11:
                f = _FINAL_LINK.get(fin, f)
                if fin == 21 and nvow in _W_VOWELS:
                    f = "н"
            elif nini in (2, 6) and fin in (1, 2, 3, 9, 24):   # ㄱ + ㄴ/ㅁ → н
                f = "н"
            elif nini in (2, 6) and fin in (14, 17, 18, 26):   # ㅂ + ㄴ/ㅁ → м
                f = "м"
            elif fin == 8 and nini in (5, 2):                  # ㄹㄹ, ㄹㄴ → лл
                f = "л"
            elif fin == 4 and nini == 5:                       # ㄴㄹ → лл
                f = "л"
        out.append(c + v + f)
        prev_final = fin
    return "".join(out)


def transliterate(text: str, capitalize: bool = True) -> str:
    """Заменить все корейские слова в строке кириллической записью."""
    def repl(m: re.Match) -> str:
        w = _word(m.group(0))
        return w[:1].upper() + w[1:] if capitalize else w
    return _SYL.sub(repl, text)
