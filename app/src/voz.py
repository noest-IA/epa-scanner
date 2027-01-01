"""Convierte lo que devuelve el reconocedor de voz en el numero del articulo.

El reconocedor del telefono puede devolver el numero de tres maneras:

    "2432348"                                  (ya en digitos)
    "dos cuatro tres dos tres cuatro ocho"      (digito por digito)
    "dos millones cuatrocientos treinta y dos mil trescientos cuarenta y ocho"

Las dos primeras se resuelven aqui. La tercera solo se entiende en parte, pero
es raro dictar un codigo de tienda asi.

Tambien entiende el dictado por palabras clave: «codigo» empieza a grabar y
«punto» cierra la grabacion y devuelve los digitos para buscar el articulo.
"""

from __future__ import annotations

import re
import unicodedata

PALABRA_INICIO = "codigo"
PALABRA_FIN = "punto"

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


def _tokens(text: str) -> list[str]:
    text = (
        unicodedata.normalize("NFKD", (text or "").lower())
        .encode("ascii", "ignore")
        .decode()
    )
    return re.findall(r"\d+|[a-z]+", text)


def _es_inicio(token: str) -> bool:
    """«codigo», «códigos», «código.»... tal como los entrega el reconocedor."""
    return token.startswith("codig")


def _es_fin(token: str) -> bool:
    """«punto», «puntos», «punto.»... tal como los entrega el reconocedor."""
    return token.startswith("punt")


def dictado_por_palabras(
    text: str, grabando: bool = False
) -> tuple[str, bool, bool, bool]:
    """Dictado con palabras clave: «codigo» ... «punto».

    Devuelve ``(digitos, grabando, termino, activo)``:

    - ``activo``: la frase usa el modo de palabras clave (se dijo «codigo» o
      ya se estaba grabando). Si es False, el llamador puede tratar la frase
      como un dictado normal de digitos.
    - ``grabando``: hay que seguir escuchando hasta oir «punto».
    - ``termino``: se oyo «punto»; ``digitos`` es lo capturado hasta ahi.
    - ``digitos``: solo los digitos de la frase que caen dentro de la
      grabacion (despues de «codigo» y antes de «punto»).
    """
    tokens = _tokens(text)
    inicio = 0
    if not grabando:
        for i, t in enumerate(tokens):
            if _es_inicio(t):
                inicio = i + 1
                break
        else:
            return "", False, False, False
    fin: int | None = None
    for i in range(inicio, len(tokens)):
        if _es_fin(tokens[i]):
            fin = i
            break
    tramo = tokens[inicio : fin if fin is not None else len(tokens)]
    digitos = a_digitos(" ".join(tramo))
    if fin is not None:
        return digitos, False, True, True
    return digitos, True, False, True


if __name__ == "__main__":  # prueba rapida: python voz.py "dos cuatro tres"
    import sys

    print(a_digitos(" ".join(sys.argv[1:])))
