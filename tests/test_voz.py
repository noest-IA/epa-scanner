#!/usr/bin/env python3
"""Prueba del dictado: lo que dice el usuario -> numero del articulo.

Ejecutar:  python tests/test_voz.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app" / "src"))

from voz import a_digitos  # noqa: E402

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


def main() -> int:
    failures = 0
    for said, expected in CASES:
        got = a_digitos(said)
        ok = got == expected
        print(f"{'PASS' if ok else 'FAIL'}  {said!r} -> {got!r}")
        if not ok:
            print(f"      esperado: {expected!r}")
            failures += 1

    print("\nOK" if failures == 0 else f"\n{failures} fallo(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
