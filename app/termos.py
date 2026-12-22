"""
Termos de negócio na Unity Ontology: o que a ferramenta ontology_search do MCP do Genie One devolve para
cada termo (Pages e snippets aprendidos, com o ativo de origem), com a identidade e o workspace escolhidos.

Responde a três perguntas por termo:
- Existe uma definição oficial (Page publicada) e ela é a esperada?
- Ou o Genie One vai depender do que aprendeu sozinho, e de onde (domínio avaliado, camada bruta, outro domínio)?
- O termo é ambíguo: o mesmo nome definido de jeitos diferentes em áreas diferentes?
"""

from __future__ import annotations

import concurrent.futures as cf
import re
import threading
import unicodedata
from typing import Any

from core import Ctx, DatabricksError
from genie_one import GenieOne, Target

MAX_TERMS = 30


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _stem(text: str) -> str:
    """Singular aproximado, palavra a palavra ("consultoras ativas" = "consultora ativa")."""
    out = []
    for w in norm(text).split():
        if len(w) > 4 and w.endswith("es") and not w.endswith("ses"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.append(w)
    return " ".join(out)


def _mentions(term: str, *texts: str) -> bool:
    t = _stem(term)
    if not t:
        return False
    pat = re.compile(rf"(^| ){re.escape(t)}( |$)")
    return any(pat.search(_stem(x)) for x in texts if x)


def _core(title: str) -> str:
    """O termo que a Page define, sem a área: "Receita (Vendas)" e "Vendas · Receita" definem "Receita"."""
    t = re.sub(r"\s*\([^)]*\)\s*$", "", title or "")
    parts = re.split(r"\s+[·—:–-]\s+", t)
    return parts[-1] if parts else t


def _defines(term: str, title: str, synonyms: list[str]) -> bool:
    t = _stem(term)
    return bool(t) and (t == _stem(_core(title)) or t == _stem(title) or any(t == _stem(x) for x in synonyms))


def _area(title: str) -> str:
    """Área escrita no título, como em "Receita (Vendas)" ou "Vendas · Receita"."""
    m = re.search(r"\(([^)]+)\)\s*$", title or "") or re.match(r"^\s*([^·:\-]+?)\s*[·:]\s+", title or "")
    return m.group(1).strip() if m else ""


def _scope_of(asset: str, kinds: dict[str, str]) -> str:
    parts = (asset or "").replace("`", "").lower().split(".")
    if len(parts) < 3:
        return "-"
    return kinds.get(".".join(parts[:2]), "fora")


def _domains(g: GenieOne) -> dict[str, str]:
    res: dict[str, str] = {}
    token = ""
    for _ in range(10):
        try:
            out = g._tool("ontology_list_domains", {"page_size": 1000, **({"page_token": token} if token else {})})
        except DatabricksError:
            break
        for d in out.get("domains") or out.get("items") or []:
            name = d.get("display_name") or d.get("name") or ""
            for k in (d.get("name"), d.get("id"), d.get("domain_id")):
                if k:
                    res[str(k)] = name
        token = out.get("next_page_token") or ""
        if not token:
            break
    return res


def _sem_dominio(dom: str) -> bool:
    """O domínio geral do sistema equivale a não ter Domain."""
    return not dom or "system-general-domain" in dom or dom.startswith("domains/system-")


def _page_detail(ctx: Ctx, name: str, cache: dict[str, dict], lock) -> dict[str, Any] | None:
    """A busca da Ontology não devolve o Domain da Page; a API de Pages devolve (Pages são da conta)."""
    if not name.startswith("pages/"):
        return None
    with lock:
        if name in cache:
            return cache[name]
    try:
        d = ctx.api("GET", f"/api/2.0/knowledge/{name}")
    except DatabricksError:
        d = None
    with lock:
        cache[name] = d
    return d


def _topo(did: str, pais: dict[str, str]) -> str:
    did = (did or "").removeprefix("domains/")
    vistos = set()
    while did in pais and pais[did] and did not in vistos:
        vistos.add(did)
        did = str(pais[did]).removeprefix("domains/")
    return did


def _one(g: GenieOne, item: dict[str, str], kinds: dict[str, str], domains: dict[str, str],
         detalhe=None, escopo: dict[str, Any] | None = None) -> dict[str, Any]:
    term = (item.get("term") or "").strip()
    question = (item.get("question") or "").strip() or f"O que é {term} e como é calculado?"
    expected = (item.get("expected") or "").strip()
    r: dict[str, Any] = {"term": term, "question": question, "expected": expected}
    try:
        res = g.search(question, term)
    except DatabricksError as e:
        return {**r, "verdict": "erro", "detail": e.message[:300], "pages": [], "snippets": []}
    pages = []
    for p in res.get("pages") or []:
        title = p.get("display_name") or p.get("name") or ""
        syn = p.get("synonyms") or []
        dom, desc, conferido = str(p.get("domain") or ""), p.get("description") or "", bool(p.get("domain"))
        match, related = _defines(term, title, syn), _mentions(term, title, *syn)
        if (match or related) and detalhe and not dom:
            d = detalhe(p.get("name") or "")
            if d is not None:
                dom, conferido = str(d.get("domain") or ""), True
                desc = desc or d.get("description") or ""
                syn = syn or d.get("synonyms") or []
        dom_name = "" if _sem_dominio(dom) else domains.get(dom, domains.get(dom.split("/")[-1], dom))
        pages.append({"title": title, "id": p.get("name") or "", "domain": dom_name, "domain_checked": conferido,
                      "domain_id": "" if _sem_dominio(dom) else dom,
                      "area": dom_name or _area(title), "description": desc[:300], "synonyms": syn,
                      "match": match, "related": related})
    snippets = []
    for s in res.get("snippets") or []:
        src = s.get("source") or {}
        asset = src.get("asset_name") or src.get("asset_id") or ""
        snippets.append({"headline": (s.get("headline") or "")[:240], "type": s.get("type") or "",
                         "asset": asset, "asset_type": src.get("asset_type") or "",
                         "scope": _scope_of(asset, kinds),
                         "match": _mentions(term, s.get("headline") or "", s.get("text") or "")})
    hits = [p for p in pages if p["match"]]
    related = [p for p in pages if p["related"] and not p["match"]]
    # Ambíguo: duas ou mais Pages para o mesmo termo, em domínios ou áreas diferentes (ou sem como distinguir).
    distinct_areas = {(p["domain"] or p["area"] or norm(p["title"])) for p in hits}
    ambiguous = len({p["id"] or p["title"] for p in hits}) >= 2
    snippet_srcs = sorted({".".join(x["asset"].lower().split(".")[:2]) for x in snippets
                           if x["match"] and x["asset"].count(".") >= 2})
    exp_hit = None
    if expected:
        e = norm(expected)
        exp_hit = any(norm(p["title"]) == e or e in norm(p["id"]) for p in pages) or \
            any(x["asset"].lower() == expected.lower() for x in snippets)
    parts = []
    if ambiguous:
        verdict = "ambiguo"
        descs = {norm(p["description"]) for p in hits if p["description"]}
        parts.append(f"{len(hits)} Pages definem \"{term}\": "
                     + "; ".join(f"\"{p['title']}\" ({('Domain ' + p['domain']) if p['domain'] else 'sem Domain'})"
                                 + (f": {p['description'][:110]}" if p["description"] else "") for p in hits) + ".")
        if len(descs) == 1 and len([p for p in hits if p["description"]]) == len(hits):
            parts.append("As definições são iguais: é a mesma Page duplicada. Fique com uma e apague ou deprecie a outra.")
        elif len(distinct_areas) < len(hits):
            parts.append("Nada no Domain nem no título diz para qual área vale cada uma: o Genie One não tem como "
                         "saber qual usar para quem pergunta.")
        else:
            parts.append("Elas estão em áreas diferentes; o Genie One escolhe pela pergunta, e sem a área na pergunta "
                         "pode usar a da outra área.")
    elif hits:
        p = hits[0]
        tops = {_topo(x, (escopo or {}).get("pais") or {}) for x in (escopo or {}).get("ids") or []}
        fora = bool(p["domain"] and tops and _topo(p.get("domain_id", ""), (escopo or {}).get("pais") or {}) not in tops)
        if fora:
            verdict = "page_outro_dominio"
            parts.append(f"A Page \"{p['title']}\" está no Domain {p['domain']}, que não é o Domain dos ativos avaliados "
                         f"({', '.join((escopo or {}).get('nomes') or [])}). O Genie One pode não ligar a definição ao "
                         "assunto certo, ou usá-la em outro.")
        elif p["domain"]:
            verdict = "page_oficial"
            parts.append(f"Definição oficial: Page \"{p['title']}\" no Domain {p['domain']}. Confira se é o Domain "
                         "do dono do termo.")
        elif not p.get("domain_checked"):
            verdict = "page_oficial"
            parts.append(f"Há uma Page para o termo (\"{p['title']}\"). Não deu para conferir o Domain dela (a API de "
                         "Pages não respondeu para esta identidade).")
        else:
            verdict = "page_sem_dominio"
            parts.append(f"Há uma Page para o termo (\"{p['title']}\"), mas ela não está em nenhum Domain: o Genie One "
                         "a encontra pelo texto, mas não a liga ao assunto do negócio nem aos ativos do domínio.")
    elif related:
        verdict = "so_relacionado"
        parts.append("Nenhuma Page define o termo; há Pages relacionadas: "
                     + "; ".join(p["title"] for p in related[:4]) + ". O Genie One pode tomar uma delas pela definição.")
    elif snippets:
        out_scope = [x for x in snippets if x["scope"] == "fora"]
        raw = [x for x in snippets if x["scope"] == "bruto"]
        verdict = "so_aprendido"
        parts.append(f"Sem Page para o termo; a Ontology devolveu {len(snippets)} snippet(s) aprendido(s)")
        if raw:
            parts[-1] += f", {len(raw)} da camada bruta"
        if out_scope:
            parts[-1] += f", {len(out_scope)} de fora do domínio avaliado ({', '.join(sorted({x['asset'] for x in out_scope})[:3])})"
        parts[-1] += "."
        if len(snippet_srcs) >= 2:
            parts.append(f"O termo aparece em {len(snippet_srcs)} schemas diferentes: risco de significados "
                         "diferentes por área.")
            verdict = "ambiguo_aprendido"
    else:
        verdict = "nada"
        parts.append("A Ontology não devolveu nada para o termo: o Genie One vai adivinhar pelo nome das colunas.")
    if expected:
        if not exp_hit and verdict in ("page_oficial", "page_sem_dominio", "page_outro_dominio"):
            verdict = "page_diferente"
            parts = [f"Para \"{term}\", a Ontology devolve a Page \"{hits[0]['title']}\", não a esperada ({expected})."]
        elif not exp_hit:
            parts.append(f"A esperada ({expected}) não veio na busca.")
    return {**r, "verdict": verdict, "detail": " ".join(parts), "pages": pages[:8], "snippets": snippets[:8],
            "expected_found": exp_hit}


HOW = {
    "page_oficial": "",
    "page_outro_dominio": ("Confira com o dono do termo: se a Page é deste assunto, mova-a para o Domain dos ativos "
                           "avaliados; se é de outra área, crie a Page deste assunto com a área no título."),
    "page_sem_dominio": "Ligue a Page ao Domain do dono do termo no Discover; sem Domain ela não entra no contexto do assunto.",
    "page_diferente": ("Se a esperada existe, confira se está publicada e no Domain certo, e tire o termo dos "
                       "sinônimos da outra Page para as duas não competirem."),
    "ambiguo": ("Decida com os donos de cada área: uma Page por área, com a área no título (\"Receita (Vendas)\", \"Receita (Finanças)\"), cada uma no "
                "seu Domain e com dono; sinônimos que não colidem; medidas com nome próprio na Metric View; e, nas "
                "instruções do workspace de consumo, pedir a área quando a pergunta não disser."),
    "ambiguo_aprendido": ("Crie a definição oficial por área (Page em cada Domain) antes que o Genie One escolha "
                          "uma das fontes aprendidas por conta própria."),
    "so_aprendido": "Crie a Page do termo no Domain do dono e ligue os ativos certificados a ela.",
    "so_relacionado": ("Crie a Page que define o próprio termo (título igual ao termo, área no título se houver mais "
                       "de uma) e use sinônimos para as variações."),
    "nada": "Comente a coluna e a medida com o termo e os sinônimos e crie a Page do termo.",
}


def run(ctx: Ctx, terms: list[dict[str, str]], scope: list[dict[str, str]], ws_host: str = "",
        token: str = "", scope_domains: list[dict[str, str]] | None = None,
        domain_parents: dict[str, str] | None = None) -> dict[str, Any]:
    items = [t for t in terms if (t.get("term") or "").strip()][:MAX_TERMS]
    if not items:
        raise ValueError("Informe ao menos um termo.")
    target = Target(ctx, ws_host, token)
    kinds = {s["schema"].lower(): s["kind"] for s in scope if s.get("schema")}
    g0 = GenieOne(ctx, target)
    tools = g0.tools()
    if "ontology_search" not in tools:
        raise DatabricksError(400, "O MCP do Genie One deste workspace não expõe ontology_search (ferramentas da "
                                   "Unity Ontology). Confira se a Unity Ontology está ligada no workspace.")
    domains = _domains(g0)
    cache: dict[str, dict] = {}
    lock = threading.Lock()
    escopo = {"ids": [d["id"] for d in scope_domains or [] if d.get("id")],
              "nomes": [d.get("name") or d["id"] for d in scope_domains or [] if d.get("id")],
              "pais": domain_parents or {}}

    def one(item):
        g = GenieOne(ctx, target)
        res = _one(g, item, kinds, domains, lambda n: _page_detail(ctx, n, cache, lock), escopo)
        res["how"] = HOW.get(res["verdict"], "")
        return res

    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, items))
    count = {}
    for r in results:
        count[r["verdict"]] = count.get(r["verdict"], 0) + 1
    ok = count.get("page_oficial", 0)
    return {"results": results, "workspace": target.label(), "domains": len(set(domains.values())),
            "counts": count, "official_pct": round(100 * ok / len(results)) if results else None}
