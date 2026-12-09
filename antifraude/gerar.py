"""Painel antifraude: cruza os pedidos e calcula os sinais de risco de cada um.

Entradas (privadas, FORA do repositório, em Tchucoo/Fraude/base/):
  admin.json     dados de cada pedido no admin da Nuvemshop (coletados no Chrome com coletar_admin.js)
  getnet.json    log de pagamento da Getnet de cada pedido de cartão (coletar_getnet.js)
  veredito.json  decisão manual por pedido: {"327": "golpe", "329": "ok", ...}
Também lê ../pedidos.json (itens de cada pedido).

Saída: antifraude/dados_local.json (gitignored) -> cifrado com `node cripto.mjs cifrar` em dados.enc.json.
Uso: python3 antifraude/gerar.py [--cifrar]
"""
import hashlib, json, re, sys, subprocess, unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

AQUI = Path(__file__).resolve().parent
BASE = AQUI.parent.parent / "Fraude" / "base"
BRT = timezone(timedelta(hours=-3))

UFS = {'Acre':'AC','Alagoas':'AL','Amapá':'AP','Amazonas':'AM','Bahia':'BA','Ceará':'CE','Distrito Federal':'DF','Espírito Santo':'ES','Goiás':'GO',
       'Maranhão':'MA','Mato Grosso':'MT','Mato Grosso do Sul':'MS','Minas Gerais':'MG','Pará':'PA','Paraíba':'PB','Paraná':'PR','Pernambuco':'PE',
       'Piauí':'PI','Rio de Janeiro':'RJ','Rio Grande do Norte':'RN','Rio Grande do Sul':'RS','Rondônia':'RO','Roraima':'RR','Rorâima':'RR',
       'Santa Catarina':'SC','São Paulo':'SP','Sergipe':'SE','Tocantins':'TO'}
DDD = {}
for uf, ds in {'SP':'11 12 13 14 15 16 17 18 19','RJ':'21 22 24','ES':'27 28','MG':'31 32 33 34 35 37 38','PR':'41 42 43 44 45 46','SC':'47 48 49',
               'RS':'51 53 54 55','DF':'61','GO':'62 64','TO':'63','MT':'65 66','MS':'67','AC':'68','RO':'69','BA':'71 73 74 75 77','SE':'79',
               'PE':'81 87','AL':'82','PB':'83','RN':'84','CE':'85 88','PI':'86 89','PA':'91 93 94','AM':'92 97','RR':'95','AP':'96','MA':'98 99'}.items():
    for d in ds.split():
        DDD[d] = uf
CPF_REG = {'0':['RS'],'1':['DF','GO','MS','MT','TO'],'2':['AC','AM','AP','PA','RO','RR'],'3':['CE','MA','PI'],'4':['AL','PB','PE','RN'],
           '5':['BA','SE'],'6':['MG'],'7':['ES','RJ'],'8':['SP'],'9':['PR','SC']}
COMUNS = {'gmail.com','hotmail.com','outlook.com','outlook.com.br','live.com','yahoo.com','yahoo.com.br','icloud.com','me.com','mac.com','uol.com.br',
          'bol.com.br','terra.com.br','ig.com.br','msn.com','globo.com','globomail.com','hotmail.com.br','live.com.br','protonmail.com','proton.me'}
SUSPEITOS = {'euploading.com'}   # domínios já vistos em golpe
FALLBACK = 'getnet_nuvemshop'
NOMES_COMUNS = {'ana paula', 'ana clara', 'ana carolina', 'ana luiza', 'ana beatriz', 'maria eduarda', 'maria clara', 'maria fernanda', 'maria luiza',
                'maria julia', 'joao pedro', 'joao vitor', 'joao gabriel', 'ana julia', 'maria alice', 'maria cecilia', 'pedro henrique'}     # device_id quando o navegador não manda IP/aparelho


def norm(s):
    return unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()


def ler(nome, padrao):
    f = BASE / nome
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else padrao


def brl(v):
    return 'R$ ' + f'{v:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def nome_no_email(toks, local):
    """E-mail tem relação com o nome? Tolerante: letras repetidas, pedaço do nome em qualquer posição, iniciais."""
    col = lambda x: re.sub(r'(.)\1+', r'\1', x)
    loc = col(local)
    for t in toks:
        t = col(t)
        if len(t) <= 4 and t in loc:
            return True
        if any(t[i:i + 4] in loc for i in range(len(t) - 3)):
            return True
    apel = {'eduarda': 'duda', 'luisa': 'malu', 'luiza': 'malu', 'andrea': 'dede', 'jose': 'ze', 'francisco': 'chico', 'antonio': 'tonho',
            'rafaela': 'rafa', 'gabriela': 'gabi', 'isabela': 'bela', 'fernanda': 'nanda', 'marcela': 'cela', 'roberto': 'beto', 'alberto': 'beto'}
    if any(apel.get(t) and apel[t] in loc for t in toks):
        return True
    if loc.startswith(col(toks[0])[:2]):            # iniciais do primeiro nome: maaugusto -> Matheus
        return True
    ini = ''.join(t[0] for t in toks)
    return len(ini) >= 2 and loc.startswith(ini[:2])  # iniciais do nome completo


def cpf_valido(c):
    d = [int(x) for x in c if x.isdigit()]
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for n in (9, 10):
        if (sum(d[i] * (n + 1 - i) for i in range(n)) * 10) % 11 % 10 != d[n]:
            return False
    return True


def main():
    adm = ler('admin.json', {})
    gn = ler('getnet.json', {})
    ver = ler('veredito.json', {})
    extra = ler('itens_extra.json', {})   # itens de pedidos que ainda não estão no pedidos.json
    itens = {str(p['num']): p for p in json.loads((AQUI.parent / 'pedidos.json').read_text(encoding='utf-8')).values()}

    # 1º pedido em que a Getnet passou a receber IP/aparelho do cliente: antes disso o "sem IP" era geral
    com_ip = sorted(int(n) for n, g in gn.items() if g.get('dev') and not g['dev'].startswith(FALLBACK))
    corte = com_ip[0] if com_ip else 10**9

    P = []
    for n, a in adm.items():
        if a.get('erro'):
            continue
        g = gn.get(n, {})
        dt = datetime.fromisoformat(a['data'].replace('+0000', '+00:00')).astimezone(BRT)
        uf = UFS.get((a.get('uf') or '').strip(), a.get('uf') or '')
        tel = re.sub(r'\D', '', a.get('tel') or '')
        if tel.startswith('55') and len(tel) >= 12:
            tel = tel[2:]
        ddd = tel[:2] if len(tel) >= 10 else ''
        cpf = re.sub(r'\D', '', a.get('cpf') or '')
        email = (a.get('email') or '').strip().lower()
        dom = email.split('@')[-1] if '@' in email else ''
        pix = a.get('pm') == 'pix'
        it = itens.get(n, {}).get('itens', []) or [{'produto': x[0], 'variante': x[1] or '', 'qtd': x[2]} for x in extra.get(n, [])]
        P.append(dict(
            num=int(n), id=a['id'], data=dt.strftime('%Y-%m-%d'), hora=dt.strftime('%H:%M'), nome=(a.get('nome') or '').strip(), email=email, dom=dom,
            tel=tel, ddd=ddd, ddd_uf=DDD.get(ddd, ''), cpf=cpf, cpf_ok=cpf_valido(cpf) if cpf else None, cpf_reg=CPF_REG.get(cpf[8], []) if len(cpf) == 11 else [],
            rua=a.get('rua') or '', bairro=a.get('bairro') or '', cidade=(a.get('cidade') or '').strip(), uf=uf, cep=a.get('cep') or '',
            ap={'mobile': 'Celular', 'store': 'Computador'}.get(a.get('origem'), a.get('origem') or ''),
            pag='Pix' if pix else ('Cartão' if a.get('pm') == 'credit_card' else (a.get('pm') or '')),
            parc=int(a['parc']) if str(a.get('parc', '')).isdigit() and not pix else 0,
            pstatus=a.get('pstatus') or '', envio=a.get('envio') or '', total=float(a.get('total') or 0),
            disputas=a.get('disputas') or 0, voltou=a.get('voltou') if isinstance(a.get('voltou'), int) else 0,
            bandeira=g.get('brand', ''), validade=g.get('exp', ''), cartao=g.get('tok', ''), ip=g.get('ip', ''),
            aparelho=('sem log' if not g else ('não enviado' if (g.get('dev') or '').startswith(FALLBACK) else 'registrado')) if not pix else '',
            dev=hashlib.sha256(g['dev'].encode()).hexdigest()[:10] if g.get('dev') and not g['dev'].startswith(FALLBACK) else '',
            ip16='.'.join(g['ip'].split('.')[:2]) if g.get('ip') and g.get('dev') and not g['dev'].startswith(FALLBACK) else '',
            itens=[[i['produto'], i['variante'], i['qtd']] for i in it], unid=sum(i['qtd'] for i in it) or itens.get(n, {}).get('unidades') or 0,
            veredito=ver.get(n, ''), sinais=[], tipo='pedido', ref='#' + n, tent=0))

    # carrinhos abandonados: tentativas que não viraram venda
    car = ler('carrinhos.json', {})
    gc = ler('getnet_carrinhos.json', {})
    for cid, c in car.items():
        if c.get('erro') or not c.get('data'):
            continue
        g = gc.get(cid, {})
        dt = datetime.fromisoformat(c['data']).astimezone(BRT)
        uf = UFS.get((c.get('uf') or '').strip(), c.get('uf') or '')
        tel = re.sub(r'\D', '', c.get('tel') or '')
        if tel.startswith('55') and len(tel) >= 12:
            tel = tel[2:]
        ddd = tel[:2] if len(tel) >= 10 else ''
        cpf = re.sub(r'\D', '', c.get('cpf') or '')
        email = (c.get('email') or '').strip().lower()
        pay = c.get('pay') or {}
        fb = (g.get('dev') or '').startswith(FALLBACK)
        P.append(dict(
            num=int(cid), id=cid, data=dt.strftime('%Y-%m-%d'), hora=dt.strftime('%H:%M'), nome=(c.get('nome') or '').strip(), email=email,
            dom=email.split('@')[-1] if '@' in email else '', tel=tel, ddd=ddd, ddd_uf=DDD.get(ddd, ''), cpf=cpf,
            cpf_ok=cpf_valido(cpf) if cpf else None, cpf_reg=CPF_REG.get(cpf[8], []) if len(cpf) == 11 else [],
            rua=c.get('rua') or '', bairro=c.get('bairro') or '', cidade=(c.get('cidade') or '').strip(), uf=uf, cep=c.get('cep') or '',
            ap='', pag='Cartão' if pay.get('n') else '', parc=int(pay.get('parc') or 0) if pay.get('n') else 0, pstatus='', envio='',
            total=float(c.get('total') or 0), disputas=0, voltou=0, bandeira=g.get('brand', ''), validade=g.get('exp', '') if g.get('exp') != '/' else '',
            cartao=g.get('tok', ''), ip=g.get('ip', ''), aparelho=('não enviado' if fb else 'registrado') if g else '',
            dev=hashlib.sha256(g['dev'].encode()).hexdigest()[:10] if g.get('dev') and not fb else '',
            ip16='.'.join(g['ip'].split('.')[:2]) if g.get('ip') and not fb else '',
            itens=[[i[0], i[1] or '', i[2]] for i in c.get('itens', [])], unid=sum(i[2] for i in c.get('itens', [])),
            veredito=ver.get(cid, ''), sinais=[], tipo='carrinho', ref=f'carrinho #{cid} de {dt.strftime("%d/%m")}, {(c.get("nome") or "").split(" ")[0]}',
            tent=int(pay.get('n') or 0)))
    corte_data = next((p['data'] for p in P if p['tipo'] == 'pedido' and p['num'] == corte), '9999')
    P.sort(key=lambda p: (p['data'], p['hora']))
    pn = {p['num']: p for p in P}

    teste = {p['num'] for p in P if re.match(r'teste\b', norm(p['nome']))}
    for p in P:  # mesmo CPF de um pedido de teste = pedido de teste da loja
        if p['cpf'] and any(p['cpf'] == pn[t]['cpf'] for t in teste):
            teste.add(p['num'])
    for p in P:
        if p['num'] in teste and not p['veredito']:
            p['veredito'] = 'teste'

    def sinal(p, cod, txt, peso):
        p['sinais'].append([cod, txt, peso])

    for p in P:
        if p['tent']:
            sinal(p, 'tent', f'{p["tent"]} tentativa(s) de pagamento recusada(s), sem virar venda', 2 if p['tent'] >= 3 else 1)
        if p['aparelho'] == 'não enviado' and p['data'] >= corte_data:
            sinal(p, 'ip', 'Sem IP e sem aparelho do cliente (navegador escondeu a identificação)', 4)
        if p['dom'] in SUSPEITOS:
            sinal(p, 'dom', f'E-mail em domínio já usado em golpe (@{p["dom"]})', 4)
        elif p['dom'] and p['dom'] not in COMUNS and not p['dom'].endswith('.gov.br') and not p['dom'].endswith('.edu.br'):
            sinal(p, 'dom', f'E-mail em domínio pouco comum (@{p["dom"]})', 1)
        toks = [t for t in re.split(r'[^a-z]+', norm(p['nome'])) if len(t) >= 3 and t not in ('dos', 'das', 'de', 'da', 'do')]
        local = re.sub(r'[^a-z]', '', norm(p['email'].split('@')[0]))
        if p['dom'] and p['dom'] not in COMUNS:   # nome no domínio próprio: contato@anajuliatashiro.com.br
            local += re.sub(r'[^a-z]', '', norm(p['dom'].split('.')[0]))
        if toks and local and not nome_no_email(toks, local):
            sinal(p, 'mail', 'E-mail não tem relação com o nome', 1)
        if re.search(r'[a-z]{3,}\d{3,}$', norm(p['email'].split('@')[0])) and p['dom'] not in COMUNS:
            sinal(p, 'serie', 'E-mail no formato nome + números, em domínio estranho (cara de e-mail criado em série)', 1)
        if p['ddd_uf'] and p['uf'] and p['ddd_uf'] != p['uf']:
            sinal(p, 'ddd', f'Telefone DDD {p["ddd"]} ({p["ddd_uf"]}) com endereço em {p["uf"]}', 2)
        if p['cpf_ok'] is False:
            sinal(p, 'cpf', 'CPF inválido', 4)
        elif p['cpf_reg'] and p['uf'] and p['uf'] not in p['cpf_reg']:
            sinal(p, 'cpfuf', f'CPF emitido em {"/".join(p["cpf_reg"])} e endereço em {p["uf"]}', 1)
        if p['pag'] == 'Cartão' and p['parc'] == 1 and p['total'] >= 250:
            sinal(p, '1x', f'Cartão em 1x com ticket alto ({brl(p["total"])})', 3 if p['total'] >= 500 else 1)
            if p['ap'] == 'Computador':
                sinal(p, 'pc', 'Cartão em 1x pelo computador com ticket alto (perfil dos maiores golpes: #132, #327, #328)', 1)
        linhas = p['itens']
        if len(linhas) >= 6 and all(q == 1 for _, _, q in linhas) and p['pag'] == 'Cartão' and p['parc'] == 1:
            sinal(p, 'cada', f'Carrinho "uma de cada": {len(linhas)} peças diferentes, 1 de cada, em 1x', 1)
        tam = defaultdict(set)
        for prod, var, q in linhas:
            tam[prod].add(var)
        if any(len(v) >= 3 for v in tam.values()):
            sinal(p, 'tam', 'Mesmo produto em 3 ou mais tamanhos (perfil de revenda)', 1)
        if p['voltou']:
            sinal(p, 'volta', 'E-mails da loja voltaram (endereço não existe ou foi digitado errado)', 1)
        if p['disputas']:
            sinal(p, 'disp', f'{p["disputas"]} contestação(ões) registrada(s) na Nuvemshop', 5)

    # mesmo dado com nomes diferentes (e-mail, telefone, CPF, cartão, endereço)
    chaves = {'email': ('e-mail', lambda p: p['email']), 'tel': ('telefone', lambda p: p['tel'] if len(p['tel']) >= 10 else ''),
              'cpf': ('CPF', lambda p: p['cpf'] if len(p['cpf']) == 11 else ''), 'cartao': ('cartão', lambda p: p['cartao']),
              'dev': ('aparelho', lambda p: p['dev']), 'ip': ('IP', lambda p: p['ip'] if p['dev'] else ''),
              'end': ('endereço', lambda p: re.sub(r'[^a-z0-9]', '', norm(','.join(p['rua'].split(',')[:2]) + p['cidade'])) if p['rua'] else '')}
    grupos = []
    for k, (rot, f) in chaves.items():
        g = defaultdict(list)
        for p in P:
            v = f(p)
            if v:
                g[v].append(p)
        for v, ps in g.items():
            nomes = {norm(p['nome']).split(' ')[0] for p in ps}
            if len(ps) > 1 and len(nomes) > 1 and not all(p['veredito'] == 'teste' for p in ps):
                grupos.append({'tipo': rot, 'pedidos': [p['num'] for p in ps], 'refs': [p['ref'] for p in ps], 'nomes': sorted({p['nome'] for p in ps})})
                for p in ps:
                    outros = ', '.join(o['ref'] if o['tipo'] == 'carrinho' else f'#{o["num"]} {o["nome"].split(" ")[0]}' for o in ps if o is not p)
                    sinal(p, 'comp', f'Mesmo {rot} de outro pedido com nome diferente ({outros})', 3)

    def dois(p):
        t = norm(p['nome']).replace('sara ', 'sarah ').split()
        r = ' '.join(t[:2]) if len(t) >= 2 else ''
        return '' if r in NOMES_COMUNS else r
    for p in P:
        for o in P:
            if o is p or p['veredito'] == 'teste' or not dois(p) or dois(p) != dois(o) or p['cpf'] == o['cpf']:
                continue
            if abs((datetime.fromisoformat(o['data']) - datetime.fromisoformat(p['data'])).days) <= 30:
                sinal(p, 'nome2', f'Nome parecido com outro pedido, com CPF diferente ({o["ref"]}: {o["nome"]}, {o["cidade"]})', 2)

    # ligação com pedido já marcado como golpe
    golpe = [p for p in P if p['veredito'] == 'golpe' or (p['tipo'] == 'carrinho' and (p['dom'] in SUSPEITOS or (p['aparelho'] == 'não enviado' and p['data'] >= corte_data)))]
    for p in P:
        if p in golpe:
            continue
        lig = []
        for gp in golpe:
            for k, (rot, f) in chaves.items():
                if f(p) and f(p) == f(gp):
                    lig.append(f'{rot} do {gp["ref"]}')
            if p['dom'] and p['dom'] == gp['dom'] and p['dom'] not in COMUNS:
                lig.append(f'domínio de e-mail do {gp["ref"]}')
        prods = {i[0] for i in p['itens']}
        for gp in golpe:
            com = prods & {i[0] for i in gp['itens']}
            if len(com) >= 3 and len(com) / len(prods | {i[0] for i in gp['itens']}) >= 0.3:
                lig.append(f'produtos parecidos com o {gp["ref"]} ({len(com)} produtos iguais)')
        if lig:
            sinal(p, 'golpe', 'Ligado a golpe confirmado: ' + '; '.join(sorted(set(lig))), 4)

    # tentativas recusadas da mesma pessoa antes de uma compra
    for p in P:
        if p['tipo'] != 'pedido':
            continue
        ant = [c for c in P if c['tipo'] == 'carrinho' and c['tent'] and c['data'] <= p['data']
               and ((c['email'] and c['email'] == p['email']) or (c['cpf'] and c['cpf'] == p['cpf']) or norm(c['nome']) == norm(p['nome'])
                    or (c['ip'] and c['dev'] and c['ip'] == p['ip']))]
        if ant:
            n = sum(c['tent'] for c in ant)
            sinal(p, 'antes', f'Antes da compra: {n} tentativa(s) recusada(s) em {len(ant)} carrinho(s) ({", ".join(c["ref"] + " · " + c["nome"] for c in ant)})', 2 if n >= 3 else 1)

    # lote de cartões: mesma bandeira + validade usada em golpe / tentativas suspeitas
    forte = [p for p in P if p['bandeira'] and p['validade'] and (p['veredito'] == 'golpe' or p['dom'] in SUSPEITOS or (p['aparelho'] == 'não enviado' and p['data'] >= corte_data))]
    lote = defaultdict(set)
    for p in forte:
        lote[(p['bandeira'], p['validade'])].add(p['ref'])
    for p in P:
        k = (p['bandeira'], p['validade'])
        outros = lote.get(k, set()) - {p['ref']}
        if len(outros) >= 2:
            sinal(p, 'lote', f'Cartão {k[0]} com validade {k[1]}, a mesma de {len(outros)} tentativas/pedidos de golpe (lote de cartões)', 2)

    def pontos(p):
        return sum(s[2] for s in p['sinais'])

    # mesma cidade, nome diferente, outro pedido suspeito em até 7 dias
    por_cidade = defaultdict(int)
    for p in P:
        por_cidade[(p['cidade'], p['uf'])] += 1
    for p in P:  # só cidades pequenas para a loja (até 3 pedidos no total), senão capital vira ruído
        if pontos(p) < 2 or not p['cidade'] or por_cidade[(p['cidade'], p['uf'])] > 3:
            continue
        for o in P:
            if o is p or o['cidade'] != p['cidade'] or o['uf'] != p['uf'] or norm(o['nome']).split(' ')[0] == norm(p['nome']).split(' ')[0]:
                continue
            if abs((datetime.fromisoformat(o['data']) - datetime.fromisoformat(p['data'])).days) <= 30 and (pontos(o) >= 2 or o['veredito'] == 'golpe'):
                if not any(s[0] == 'cid' for s in p['sinais']):
                    sinal(p, 'cid', f'Outro pedido suspeito na mesma cidade pequena em até 30 dias ({o["ref"] if o["tipo"] == "carrinho" else o["ref"] + " " + o["nome"].split(" ")[0]})', 1)

    for p in P:
        p['pontos'] = pontos(p)
        if p['veredito'] == 'teste':
            p['risco'], p['pontos'], p['sinais'] = 'Teste da loja', 0, []
        elif p['veredito'] == 'golpe':
            p['risco'] = 'Golpe'
        elif p['veredito'] == 'ok':
            p['risco'] = 'Confirmado ok'
        elif p['pontos'] >= 5:
            p['risco'] = 'Alto'
        elif p['pontos'] >= 3:
            p['risco'] = 'Médio'
        elif p['pontos'] >= 1:
            p['risco'] = 'Baixo'
        else:
            p['risco'] = 'Sem sinais'

    out = {'gerado': datetime.now(BRT).strftime('%d/%m/%Y %H:%M'), 'corte_ip': corte, 'pedidos': P, 'grupos': grupos,
           'ultimo': max((p['num'] for p in P if p['tipo'] == 'pedido'), default=None)}
    (AQUI / 'dados_local.json').write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    alto = [p['ref'] for p in P if p['risco'] in ('Alto', 'Golpe')]
    print(f'{len(P)} pedidos · alto/golpe: {alto} · médio: {[p["ref"] for p in P if p["risco"] == "Médio"]} · grupos: {len(grupos)}')
    if '--cifrar' in sys.argv:
        subprocess.run(['node', str(AQUI / 'cripto.mjs'), 'cifrar', str(AQUI / 'dados_local.json'), str(AQUI / 'dados.enc.json')], check=True)


if __name__ == '__main__':
    main()
