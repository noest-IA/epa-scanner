"""Convierte lo que devuelve el reconocedor de voz en el numero del articulo.

El reconocedor del telefono puede devolver el numero de tres maneras:

    "2432348"                                  (ya en digitos)
    "dos cuatro tres dos tres cuatro ocho"      (digito por digito)
    "dos millones cuatrocientos treinta y dos mil trescientos cuarenta y ocho"

Las dos primeras se resuelven aqui. La tercera solo se entiende en parte, pero
es raro dictar un codigo de tienda asi.
"""

from __future__ import annotations

import re
import unicodedata

_W = (
    "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece "
    "catorce quince dieciseis diecisiete dieciocho diecinueve veinte veintiuno "
    "veintidos veintitres veinticuatro veinticinco veintiseis veintisiete "
    "veintiocho veintinueve"
).split()
NUM = {w: str(i) for i, w in enumerate(_W)} | {"un": "1", "una": "1"}
TENS = {
    w: str(i)
    for i, w in enumerate(
        "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), 3
    )
}


def a_digitos(text: str) -> str:
    """Devuelve solo los digitos que se dijeron en `text`."""
    if not text:
        return ""
    text = (
        unicodedata.normalize("NFKD", text.lower())
        .encode("ascii", "ignore")
        .decode()
    )
    tokens = re.findall(r"\d+|[a-z]+", text)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.isdigit():
            out.append(t)
        elif t in NUM:
            out.append(NUM[t])
        elif t in TENS:
            unit = (
                NUM.get(tokens[i + 2])
                if tokens[i + 1 : i + 2] == ["y"] and i + 2 < len(tokens)
                else None
            )
            if unit and len(unit) == 1:
                out.append(TENS[t] + unit)
                i += 2
            else:
                out.append(TENS[t] + "0")
        i += 1
    return "".join(out)


if __name__ == "__main__":  # prueba rapida: python voz.py "dos cuatro tres"
    import sys

    print(a_digitos(" ".join(sys.argv[1:])))
