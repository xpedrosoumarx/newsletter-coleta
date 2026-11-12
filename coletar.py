#!/usr/bin/env python3
"""Coletor diário da Newsletter.

Lê os feeds RSS/Atom de feeds.json e alguns indicadores de mercado, agrupa a
mesma história vinda de veículos diferentes, descarta o que já foi coletado em
dias anteriores e grava um resumo compacto em data/latest.md (lido pela rotina
do Claude) e os dados completos em data/latest.json e data/AAAA-MM-DD.json.

Só usa a biblioteca padrão do Python. Não usa inteligência artificial.
"""
import concurrent.futures as cf
import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
STATE = os.path.join(BASE, "state")
TZ = ZoneInfo("America/Sao_Paulo")
JANELA_HORAS = int(os.environ.get("JANELA_HORAS", "30"))
MAX_POR_FEED = int(os.environ.get("MAX_POR_FEED", "15"))
MAX_UNICAS_POR_SECAO = int(os.environ.get("MAX_UNICAS_POR_SECAO", "22"))
DIAS_DADOS = 30
DIAS_VISTOS = 10
UA = "Mozilla/5.0 (compatible; newsletter-coleta/1.0; +https://github.com/)"

SECOES = {
    "K": "Brasil: construção civil e mercado imobiliário",
    "B": "Brasil: política e governo",
    "C": "Brasil: economia e negócios",
    "D": "Mundo: geopolítica",
    "E": "Mundo: economia e mercados",
    "F": "Tecnologia, IA e inovação",
    "G": "Esportes",
    "H": "Ciência, saúde e meio ambiente",
    "I": "Cultura",
    "X": "Geral (sem editoria definida)",
}
ORGS = ["Agência Brasil", "G1", "BBC", "Folha", "The Guardian", "NYT"]
STOP = set("""
a o os as um uma uns umas de do da dos das no na nos nas em por para pra com sem sob sobre ao aos e ou que se
seu sua seus suas mais menos ja nao sim apos ate entre como quando onde diz dizem afirma sera foi sao esta
estao ser ter tem vai vao ha the of to in on for and or a an is are was were be by with from at as its it
this that after over amid says said new will has have not but into than out up about more
hoje vivo nesta neste dia ano anos live news
""".split())


def agora():
    return dt.datetime.now(dt.timezone.utc)


def baixar(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def limpar(txt, limite=None):
    if not txt:
        return ""
    txt = html.unescape(txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    txt = txt.replace("—", ",")  # sem travessão longo
    if limite and len(txt) > limite:
        corte = txt[:limite].rsplit(" ", 1)[0]
        txt = corte.rstrip(",;:.") + "…"
    return txt


def data_de(txt):
    if not txt:
        return None
    txt = txt.strip()
    try:
        d = email.utils.parsedate_to_datetime(txt)
        if d:
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        d = dt.datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=TZ)
    except ValueError:
        return None


def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def filho(el, *nomes):
    for c in el:
        if local(c.tag) in nomes:
            return c
    return None


def texto(el, *nomes):
    c = filho(el, *nomes)
    return (c.text or "") if c is not None else ""


def analisar(conteudo):
    raiz = ET.fromstring(conteudo)
    itens = []
    for el in raiz.iter():
        nome = local(el.tag)
        if nome not in ("item", "entry"):
            continue
        titulo = limpar(texto(el, "title"))
        link = ""
        lk = filho(el, "link")
        if lk is not None:
            link = (lk.get("href") or lk.text or "").strip()
        if not link:
            for c in el:
                if local(c.tag) == "link" and c.get("rel") in (None, "alternate"):
                    link = (c.get("href") or "").strip()
                    break
        if not link:
            g = texto(el, "guid")
            link = g.strip() if g.strip().startswith("http") else ""
        resumo = texto(el, "description", "summary", "content", "encoded")
        quando = data_de(texto(el, "pubdate", "published", "updated", "date", "issued"))
        if titulo and link.startswith("http"):
            itens.append({"t": titulo, "u": link, "r": resumo, "d": quando})
    return itens


def org_de(src):
    for o in ORGS:
        if src.startswith(o):
            return o
    return src


def tokens(titulo):
    s = unicodedata.normalize("NFKD", titulo.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return {w for w in re.findall(r"[a-z0-9]+", s) if len(w) >= 3 and w not in STOP}


def norm(txt):
    s = unicodedata.normalize("NFKD", " " + txt.lower() + " ")
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def relevancia(titulo, destaques):
    t = norm(titulo)
    return sum(1 for d in destaques if d in t)


def eh_construcao(titulo, termos):
    t = norm(titulo)
    return any(x in t for x in termos)


def similar(a, b):
    if not a or not b:
        return False
    inter = len(a & b)
    jac = inter / len(a | b)
    return jac >= 0.45 or (inter >= 3 and jac >= 0.28)


def coletar_feed(f):
    try:
        itens = analisar(baixar(f["url"]))
        itens.sort(key=lambda i: i["d"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
        return f, itens[: f.get("max", MAX_POR_FEED)], None
    except Exception as e:  # noqa: BLE001 - qualquer falha de um feed não derruba a coleta
        return f, [], f"{type(e).__name__}: {str(e)[:120]}"


def bcb(serie):
    url = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{serie}/dados/ultimos/20?formato=json"
    hoje = dt.datetime.now(TZ).date()
    rows = [r for r in json.loads(baixar(url))
            if dt.datetime.strptime(r["data"], "%d/%m/%Y").date() <= hoje]
    ult, ant = rows[-1], (rows[-2] if len(rows) > 1 else None)
    v = float(ult["valor"])
    va = float(ant["valor"]) if ant else None
    return {"valor": v, "data": ult["data"], "anterior": va, "data_anterior": ant["data"] if ant else None}


def yahoo(simbolo):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(simbolo)}?range=7d&interval=1d"
    j = json.loads(baixar(url))["chart"]["result"][0]
    ts = j["timestamp"]
    closes = j["indicators"]["quote"][0]["close"]
    pares = [(t, c) for t, c in zip(ts, closes) if c is not None]
    (t1, c1), (t0, c0) = pares[-1], pares[-2]
    dia = lambda t: dt.datetime.fromtimestamp(t, TZ).strftime("%d/%m/%Y")
    return {"valor": round(c1, 4), "data": dia(t1), "anterior": round(c0, 4), "data_anterior": dia(t0)}


def coletar_mercado(lista):
    out = []
    for m in lista:
        try:
            v = bcb(m["serie"]) if m["tipo"] == "bcb" else yahoo(m["simbolo"])
            if v.get("anterior"):
                v["var_pct"] = round((v["valor"] / v["anterior"] - 1) * 100, 2)
            out.append({"nome": m["nome"], "fonte": m["fonte"], **v})
        except Exception as e:  # noqa: BLE001
            out.append({"nome": m["nome"], "fonte": m["fonte"], "erro": f"{type(e).__name__}: {str(e)[:100]}"})
    return out


def carregar(caminho, padrao):
    try:
        with open(caminho, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def gravar(caminho, obj):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


def hora(d):
    return d.astimezone(TZ).strftime("%d/%m %Hh%M") if d else "sem data"


def fmt_num(v):
    s = f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def main():
    cfg = carregar(os.path.join(BASE, "feeds.json"), {})
    t0 = agora()
    limite = t0 - dt.timedelta(hours=JANELA_HORAS)
    hoje = t0.astimezone(TZ).date().isoformat()

    vistos = carregar(os.path.join(STATE, "vistos.json"), {})
    corte_vistos = (t0.astimezone(TZ).date() - dt.timedelta(days=DIAS_VISTOS)).isoformat()
    vistos = {u: d for u, d in vistos.items() if d >= corte_vistos}

    destaques = [norm(x).strip(" ") if not x.startswith(" ") and not x.endswith(" ") else norm(x)[1:-1] for x in cfg.get("destaques", [])]
    ignorar = [norm(x).strip() for x in cfg.get("ignorar", [])]
    termos_construcao = [norm(x) if x.startswith(" ") or x.endswith(" ") else norm(x).strip() for x in cfg.get("construcao_termos", [])]
    termos_construcao = [x[1:-1] if x.startswith("  ") else x for x in termos_construcao]
    status, brutos = [], []
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        for f, itens, erro in ex.map(coletar_feed, cfg["feeds"]):
            novos = 0
            for i in itens:
                if i["d"] and i["d"] < limite:
                    continue
                if i["u"] in vistos and vistos[i["u"]] != hoje:
                    continue
                if not i["d"] and i["u"] in vistos:
                    continue
                if any(x in norm(i["t"]) for x in ignorar):
                    continue
                brutos.append({**i, "src": f["src"], "org": org_de(f["src"]), "sec": f["sec"]})
                novos += 1
            status.append({"src": f["src"], "ok": erro is None, "itens": novos, "erro": erro})

    for i in brutos:
        vistos.setdefault(i["u"], hoje)

    # Agrupa a mesma história entre veículos.
    brutos.sort(key=lambda i: i["d"] or t0, reverse=True)
    grupos = []
    for i in brutos:
        tk = tokens(i["t"])
        alvo = next((g for g in grupos if similar(tk, g["_tk"])), None)
        if alvo is None:
            alvo = {"_tk": set(tk), "itens": []}
            grupos.append(alvo)
        else:
            alvo["_tk"] |= tk
        if not any(x["u"] == i["u"] for x in alvo["itens"]):
            alvo["itens"].append(i)

    saida = []
    for g in grupos:
        its = g["itens"]
        orgs = []
        for x in its:
            if x["org"] not in orgs:
                orgs.append(x["org"])
        secs = [x["sec"] for x in its if x["sec"] != "X"]
        sec = max(set(secs), key=secs.count) if secs else "X"
        if sec in ("B", "C", "X") and eh_construcao(" ".join(x["t"] for x in its), termos_construcao):
            sec = "K"  # notícia de construção vinda de veículo geral vai para a seção K
        principal = max(its, key=lambda x: len(limpar(x["r"])))
        datas = [x["d"] for x in its if x["d"]]
        saida.append({
            "id": "s" + hashlib.sha1(its[0]["u"].encode()).hexdigest()[:6],
            "titulo": its[0]["t"],
            "resumo": limpar(principal["r"], 260 if len(orgs) > 1 else 180),
            "secao": sec,
            "n_veiculos": len(orgs),
            "relevancia": relevancia(" ".join(x["t"] for x in its), destaques),
            "mais_recente": max(datas).isoformat() if datas else None,
            "fontes": [{"veiculo": x["src"], "titulo": x["t"], "url": x["u"],
                        "data": x["d"].isoformat() if x["d"] else None} for x in its],
        })
    saida.sort(key=lambda g: (g["n_veiculos"], g["mais_recente"] or ""), reverse=True)

    mercado = coletar_mercado(cfg.get("mercado", []))
    ok = sum(1 for s in status if s["ok"])
    meta = {
        "gerado_em": t0.isoformat(),
        "gerado_em_brt": t0.astimezone(TZ).strftime("%d/%m/%Y %Hh%M"),
        "data": hoje,
        "janela_horas": JANELA_HORAS,
        "feeds_ok": ok,
        "feeds_total": len(status),
        "itens": len(brutos),
        "historias": len(saida),
    }
    completo = {"meta": meta, "status": status, "mercado": mercado, "historias": saida}
    gravar(os.path.join(DATA, f"{hoje}.json"), completo)
    gravar(os.path.join(DATA, "latest.json"), completo)
    gravar(os.path.join(STATE, "vistos.json"), vistos)

    # Resumo compacto para a rotina do Claude. Texto custa menos tokens que JSON,
    # e os links ficam em links.tsv, consultados só para as histórias escolhidas.
    L = [f"# Coleta {meta['gerado_em_brt']} (BRT) · data {hoje}",
         f"Janela: últimas {JANELA_HORAS}h · feeds {ok}/{len(status)} · {len(brutos)} itens · {len(saida)} histórias.",
         "Formato: id [nº de veículos] título (horário BRT) | resumo | veículos. Links completos em data/links.tsv (id, veículo, url).",
         "Histórias com 2+ veículos vêm com resumo; histórias de um veículo só trazem o título. Itens já coletados em dias anteriores foram removidos.",
         ""]
    falhas = [s["src"] for s in status if not s["ok"]]
    if falhas:
        L.append("Feeds com falha hoje: " + ", ".join(falhas))
        L.append("")
    L.append("## Mercado (último valor disponível no momento da coleta)")
    for m in mercado:
        if "erro" in m:
            L.append(f"- {m['nome']}: indisponível ({m['fonte']})")
        else:
            var = f", {m['var_pct']:+.2f}% vs {m['data_anterior']}".replace(".", ",") if "var_pct" in m else ""
            L.append(f"- {m['nome']}: {fmt_num(m['valor'])} em {m['data']}{var} ({m['fonte']})")
    L.append("")
    links = ["id\tveiculo\turl"]
    incluidas = 0
    for chave, nome in SECOES.items():
        multi = [g for g in saida if g["secao"] == chave and g["n_veiculos"] > 1]
        unicas = [g for g in saida if g["secao"] == chave and g["n_veiculos"] == 1]
        unicas.sort(key=lambda g: (g["relevancia"] > 0, g["relevancia"], g["mais_recente"] or ""), reverse=True)
        por_veiculo, escolhidas = {}, []
        for g in unicas:
            v = g["fontes"][0]["veiculo"]
            if por_veiculo.get(v, 0) >= 6:
                continue
            por_veiculo[v] = por_veiculo.get(v, 0) + 1
            escolhidas.append(g)
            if len(escolhidas) >= MAX_UNICAS_POR_SECAO:
                break
        grupo = multi + escolhidas
        if not grupo:
            continue
        L.append(f"## {chave} · {nome}")
        for g in grupo:
            quando = hora(dt.datetime.fromisoformat(g["mais_recente"])) if g["mais_recente"] else "sem data"
            veics = ", ".join(dict.fromkeys(f["veiculo"] for f in g["fontes"]))
            if g["n_veiculos"] > 1 and g["resumo"] and g["resumo"] != g["titulo"]:
                L.append(f"- {g['id']} [{g['n_veiculos']}] {g['titulo']} ({quando}) | {g['resumo']} | {veics}")
            else:
                L.append(f"- {g['id']} [{g['n_veiculos']}] {g['titulo']} ({quando}) | {veics}")
            for f in g["fontes"][:5]:
                links.append(f"{g['id']}\t{f['veiculo']}\t{f['url']}")
            incluidas += 1
        L.append("")
    L.append(f"({incluidas} de {len(saida)} histórias listadas; as demais estão em data/latest.json.)")
    with open(os.path.join(DATA, "latest.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    with open(os.path.join(DATA, "links.tsv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(links) + "\n")

    # Limpa coletas antigas.
    corte = (t0.astimezone(TZ).date() - dt.timedelta(days=DIAS_DADOS)).isoformat()
    for nome in os.listdir(DATA):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", nome) and nome[:10] < corte:
            os.remove(os.path.join(DATA, nome))

    print(json.dumps(meta, ensure_ascii=False))
    for s in status:
        print(("OK  " if s["ok"] else "ERRO"), f"{s['itens']:>3}", s["src"], s["erro"] or "")
    if ok == 0:
        sys.exit("Nenhum feed respondeu.")


if __name__ == "__main__":
    main()
