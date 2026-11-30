"""especie.py -- lê as categorias Cachorros e Gatos do site e grava especie.json (nome do produto -> Gato/Cachorro).
Rodar quando entrar produto novo na loja. O dashboard.py usa esse arquivo; o que não estiver nele cai na regra pelo nome."""
import json, re, html, subprocess
from pathlib import Path

out = {}
for cat, esp in (("cachorros", "Cachorro"), ("gatos", "Gato")):
    vistos = set()
    for pg in range(1, 40):
        url = f"https://www.tchucoo.com.br/{cat}/" + (f"page/{pg}/" if pg > 1 else "")
        h = subprocess.run(["curl", "-sL", "-A", "Mozilla/5.0", url], capture_output=True, text=True, errors="ignore").stdout
        novos = 0
        for m in re.finditer(r'data-product-id="(\d+)"', h):
            seg = h[m.start():m.start() + 16000]
            nm = re.search(r"js-item-name[^>]*>([^<]+)<", seg) or re.search(r'title="([^"]+)"', seg)
            if not nm or m.group(1) in vistos:
                continue
            vistos.add(m.group(1)); novos += 1
            out.setdefault(html.unescape(nm.group(1)).strip().upper(), set()).add(esp)
        if not novos:
            break

final = {}
for n, e in sorted(out.items()):
    if len(e) == 1:
        final[n] = e.pop()
    else:  # produto nas duas categorias: decide pelo nome
        final[n] = "Gato" if re.search(r"\b(GATO|CAT)\b", n) else "Cachorro"
Path("especie.json").write_text(json.dumps(final, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"{len(final)} produtos: {sum(v=='Gato' for v in final.values())} gato, {sum(v=='Cachorro' for v in final.values())} cachorro")
