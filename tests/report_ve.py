import re
import sqlite3
from collections import Counter

c = sqlite3.connect("data/epa_ve.sqlite")
c.row_factory = sqlite3.Row
q = lambda sql, *a: c.execute(sql, a).fetchone()[0]

print("=== VOLUMEN ===")
print("codigos unicos:", q("SELECT COUNT(*) FROM catalog"))
print("con imagen   :", q("SELECT COUNT(*) FROM catalog WHERE image_url != ''"))
print("disponibles  :", q("SELECT COUNT(*) FROM catalog WHERE available = 1"))
print("con marca    :", q("SELECT COUNT(*) FROM catalog WHERE vendor != ''"))
print("con categoria:", q("SELECT COUNT(*) FROM catalog WHERE category != ''"))
print("monedas      :", [tuple(r) for r in c.execute(
    "SELECT currency, COUNT(*) FROM catalog GROUP BY 1")])

print("\n=== FORMATOS DE CODIGO ===")
patterns = Counter()
for (sku,) in c.execute("SELECT sku FROM catalog"):
    if re.fullmatch(r"VE-\d{5,}", sku):
        patterns["VE-0000000"] += 1
    elif re.fullmatch(r"[A-Z]{2,4}-?\d{4,}", sku):
        patterns["LETRAS-0000"] += 1
    elif re.fullmatch(r"\d{4,}-\d+", sku):
        patterns["0000-0"] += 1
    elif re.fullmatch(r"\d+", sku):
        patterns["solo numeros"] += 1
    elif sku.upper().startswith("KIT"):
        patterns["Kit..."] += 1
    else:
        patterns["otro"] += 1
for k, n in patterns.most_common():
    print(f"  {n:>5}  {k}")
print("  ejemplos 'otro':", [r[0] for r in c.execute(
    "SELECT sku FROM catalog WHERE sku NOT GLOB '[0-9]*' AND sku NOT GLOB 'VE-*' "
    "AND sku NOT GLOB 'Kit*' LIMIT 5")])

print("\n=== EL CODIGO DEL EJEMPLO ===")
for sku in ("VE-2432348", "VE-0208214", "0208214-2"):
    r = c.execute("SELECT * FROM catalog WHERE sku = ?", (sku,)).fetchone()
    if r:
        print(f"  {r['sku']:<13} {r['title'][:52]:<52} {r['category']:<14} "
              f"${r['price']:>8.2f} {'DISP' if r['available'] else 'AGOT'}")

print("\n=== TOP CATEGORIAS ===")
for row in c.execute("SELECT category, COUNT(*) n FROM catalog WHERE category != '' "
                     "GROUP BY 1 ORDER BY 2 DESC LIMIT 8"):
    print(f"  {row['n']:>5}  {row['category']}")

print("\n=== MUESTRA ===")
for r in c.execute("SELECT sku, title, price, available FROM catalog ORDER BY RANDOM() LIMIT 5"):
    print(f"  {r['sku']:<16} {r['title'][:50]:<50} ${r['price']:>8.2f} "
          f"{'DISP' if r['available'] else 'AGOT'}")
c.close()
