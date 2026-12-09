"""geo.py <arquivo.json>
Junta em geo.json a cidade, o estado e o aparelho de cada pedido, lidos do admin da Nuvemshop
(campo origin: mobile = Celular, store = Computador; cidade e estado do endereço do pedido).
Entrada: {"<num>": {"o": "mobile|store", "c": "Cidade", "uf": "Estado por extenso", "pm": "credit_card|pix", "inst": "2"}, ...}
parc = parcelas do cartão (0 = Pix).
Só guarda cidade/UF/aparelho/parcelas (o repo é público: nada de nome, rua, CPF ou e-mail)."""
import json, sys
from pathlib import Path

AP = {"mobile": "Celular", "store": "Computador"}
UF_FIX = {"Rorâima": "Roraima"}   # grafia errada que vem da Nuvemshop
novo = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
base = json.loads(Path("geo.json").read_text(encoding="utf-8")) if Path("geo.json").exists() else {}
n = 0
for num, g in novo.items():
    uf = (g.get("uf") or "").strip()
    reg = {"ap": AP.get(g.get("o"), g.get("o") or ""), "cidade": (g.get("c") or "").strip(), "uf": UF_FIX.get(uf, uf),
           "parc": int(g["inst"]) if g.get("pm") == "credit_card" and str(g.get("inst", "")).isdigit() else 0}
    if base.get(num) != reg:
        base[num] = reg; n += 1
Path("geo.json").write_text(json.dumps(dict(sorted(base.items(), key=lambda x: int(x[0]))), ensure_ascii=False, indent=0), encoding="utf-8")
print(f"{n} pedidos novos/alterados; geo.json com {len(base)} pedidos")
