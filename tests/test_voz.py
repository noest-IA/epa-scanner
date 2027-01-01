#!/usr/bin/env python3
"""Prueba del dictado: lo que dice el usuario -> numero del articulo.

Ejecutar:  python tests/test_voz.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app" / "src"))

from voz import a_digitos, dictado_por_palabras  # noqa: E402

CASES: list[tuple[str, str]] = [
    # el reconocedor ya devuelve digitos
    ("2432348", "2432348"),
    ("VE-2432348", "2432348"),
    ("ve 2432348", "2432348"),
    # digito por digito: lo mas habitual al dictar un codigo
    ("dos cuatro tres dos tres cuatro ocho", "2432348"),
    ("dos, cuatro, tres, dos, tres, cuatro, ocho.", "2432348"),
    ("DOS CUATRO TRES", "243"),
    # numeros compuestos con y sin tilde
    ("veintitres", "23"),
    ("veintitrés", "23"),
    ("treinta y cinco", "35"),
    ("cuarenta", "40"),
    ("noventa y nueve", "99"),
    ("cero cero cinco", "005"),
    # muletillas y palabras que no son numeros
    ("el codigo es dos cuatro tres", "243"),
    ("no entendi nada", ""),
    ("", ""),
    ("un dos tres", "123"),
]


# (frase, ya_grabando) -> (digitos, grabando, termino, activo)
PALABRAS: list[tuple[str, bool, tuple[str, bool, bool, bool]]] = [
    ("codigo", False, ("", True, False, True)),
    ("código dos cuatro tres", False, ("243", True, False, True)),
    ("codigo dos cuatro tres dos tres cuatro ocho", False,
     ("2432348", True, False, True)),
    ("punto", True, ("", False, True, True)),
    ("dos cuatro tres punto", True, ("243", False, True, True)),
    ("código 2432348 punto", False, ("2432348", False, True, True)),
    ("código doce, punto", False, ("12", False, True, True)),
    ("codigo un punto dos", False, ("1", False, True, True)),
    ("punto", False, ("", False, False, False)),
    ("dos cuatro tres", False, ("", False, False, False)),
    ("códigos dos cuatro punto final", False, ("24", False, True, True)),
    ("puntos", False, ("", False, False, False)),
]


def main() -> int:
    failures = 0
    for said, expected in CASES:
        got = a_digitos(said)
        ok = got == expected
        print(f"{'PASS' if ok else 'FAIL'}  {said!r} -> {got!r}")
        if not ok:
            print(f"      esperado: {expected!r}")
            failures += 1
    for said, grabando, expected in PALABRAS:
        got = dictado_por_palabras(said, grabando)
        ok = got == expected
        print(f"{'PASS' if ok else 'FAIL'}  palabras {said!r} "
              f"(grabando={grabando}) -> {got!r}")
        if not ok:
            print(f"      esperado: {expected!r}")
            failures += 1

    print("\nOK" if failures == 0 else f"\n{failures} fallo(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
