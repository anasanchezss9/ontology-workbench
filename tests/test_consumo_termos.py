"""Rótulos de canal, busca de termos e ambiguidade, sem workspace."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import checks  # noqa: E402
import termos  # noqa: E402


class FakeG:
    def __init__(self, res):
        self.res = res

    def search(self, question, query, max_results=8):
        return self.res


KINDS = {"vendas.gold": "curado", "vendas.bronze": "bruto"}


def page(title, dom=None, syn=(), pid=None):
    return {"name": pid or f"pages/{title}", "display_name": title, "domain": dom, "synonyms": list(syn), "description": ""}


def test_channel_and_client_labels():
    assert checks.channel_label("managed_mcp_server") == "MCP"
    assert checks.channel_label("webapp").startswith("Interface")
    assert checks.client_label("accounts/x/published-app-client-ids/https://claude.ai/oauth/mcp") == "Claude"
    assert checks.client_label(None) == "direto"


def test_plural_matches_page():
    assert termos._mentions("consultora ativa", "Consultoras Ativas")
    assert not termos._mentions("receita", "Despesa")


def test_area_in_title():
    assert termos._area("Receita (Vendas)") == "Vendas"
    assert termos._area("Finanças · Receita") == "Finanças"


def test_ambiguous_when_two_pages_in_different_domains():
    g = FakeG({"pages": [page("Receita (Vendas)", "d1"), page("Receita (Finanças)", "d2")], "snippets": []})
    r = termos._one(g, {"term": "receita"}, KINDS, {"d1": "Vendas", "d2": "Finanças"})
    assert r["verdict"] == "ambiguo"
    assert "Vendas" in r["detail"] and "Finanças" in r["detail"]


def test_ambiguous_without_area_warns():
    g = FakeG({"pages": [page("Receita", pid="pages/1"), page("Receita", syn=["faturamento"], pid="pages/2")], "snippets": []})
    r = termos._one(g, {"term": "receita"}, KINDS, {})
    assert r["verdict"] == "ambiguo"


def test_single_page_is_official_and_expected():
    g = FakeG({"pages": [page("Campanha de Dia das Mães", "d1", syn=["Dia das Mães"])], "snippets": []})
    r = termos._one(g, {"term": "Dia das Mães", "expected": "Campanha de Dia das Mães"}, KINDS, {"d1": "Marketing"})
    assert r["verdict"] == "page_oficial" and r["expected_found"] is True


def test_page_without_domain_is_flagged():
    g = FakeG({"pages": [page("Campanha de Dia das Mães", syn=["Dia das Mães"])], "snippets": []})
    # A busca não traz o Domain; a API de Pages confirma que não há (ou que é o domínio geral do sistema).
    r = termos._one(g, {"term": "Dia das Mães"}, KINDS, {}, lambda n: {"domain": "domains/system-general-domain-1"})
    assert r["verdict"] == "page_sem_dominio" and "Domain" in r["detail"]
    assert termos.HOW["page_sem_dominio"]


def test_page_domain_comes_from_pages_api():
    g = FakeG({"pages": [page("Campanha de Dia das Mães", syn=["Dia das Mães"])], "snippets": []})
    r = termos._one(g, {"term": "Dia das Mães"}, KINDS, {"domains/d9": "Marketing"}, lambda n: {"domain": "domains/d9"})
    assert r["verdict"] == "page_oficial" and "Marketing" in r["detail"]
    # Sem conseguir conferir, não acusa "sem Domain".
    r2 = termos._one(g, {"term": "Dia das Mães"}, KINDS, {}, lambda n: None)
    assert r2["verdict"] == "page_oficial" and "Não deu para conferir" in r2["detail"]


def test_expected_page_missing_says_which_came():
    g = FakeG({"pages": [page("Receita Bruta", "d1", syn=["receita"])], "snippets": []})
    r = termos._one(g, {"term": "receita", "expected": "Receita Líquida"}, KINDS, {"d1": "Vendas"})
    assert r["verdict"] == "page_diferente" and r["detail"].startswith('Para "receita", a Ontology devolve a Page "Receita Bruta"')


def test_learned_only_from_raw_and_other_domains():
    snip = lambda a: {"headline": "receita bruta", "text": "receita", "type": "business_logic",
                      "source": {"asset_name": a, "asset_type": "table"}}
    g = FakeG({"pages": [], "snippets": [snip("vendas.bronze.raw_pedidos"), snip("financas.gold.dre")]})
    r = termos._one(g, {"term": "receita"}, KINDS, {})
    assert r["verdict"] == "ambiguo_aprendido"
    assert {s["scope"] for s in r["snippets"]} == {"bruto", "fora"}


def test_nothing_found():
    r = termos._one(FakeG({"pages": [], "snippets": []}), {"term": "xyz"}, KINDS, {})
    assert r["verdict"] == "nada"


def test_related_page_is_not_a_definition():
    g = FakeG({"pages": [page("Campanha Eficiente")], "snippets": []})
    assert termos._one(g, {"term": "campanha"}, KINDS, {})["verdict"] == "so_relacionado"


def test_prefixed_titles_define_same_term():
    g = FakeG({"pages": [page("Vivo Pay — Ticket médio", pid="p1"), page("Ticket Médio", pid="p2")], "snippets": []})
    assert termos._one(g, {"term": "ticket médio"}, KINDS, {})["verdict"] == "ambiguo"


def test_page_in_other_subject_domain():
    g = FakeG({"pages": [page("Campanha de Dia das Mães", "domains/varejo", syn=["Dia das Mães"])], "snippets": []})
    esc = {"ids": ["comercial"], "nomes": ["Comercial"], "pais": {"sub-com": "comercial"}}
    r = termos._one(g, {"term": "Dia das Mães"}, KINDS, {"domains/varejo": "Retail"}, None, esc)
    assert r["verdict"] == "page_outro_dominio" and "Retail" in r["detail"] and "Comercial" in r["detail"]
    g2 = FakeG({"pages": [page("Campanha de Dia das Mães", "domains/sub-com", syn=["Dia das Mães"])], "snippets": []})
    r2 = termos._one(g2, {"term": "Dia das Mães"}, KINDS, {"domains/sub-com": "Campanhas"}, None, esc)
    assert r2["verdict"] == "page_oficial"   # subdomínio do Domain do escopo conta como o mesmo assunto


def test_latencia_por_canal_agentes_e_lentas():
    import consumo
    t = lambda seg, ag, canal="managed_mcp_server", conv="c": {  # noqa: E731
        "seg": seg, "agentes": ag, "seg_agentes": ag * 10, "seg_sql": 2, "canal": canal, "conv": conv, "st": "STATUS_CODE_OK",
        "time": "2026-12-22T10:00:00", "pergunta": '[{"role":"user","parts":[{"type":"text","content":"Qual a receita?"}]}]'}
    turnos = [t(20, 1), t(25, 1), t(30, 1), t(70, 3), t(90, 2, "webapp")]
    ferr = [{"passo": "ask_genie_space", "n": 9, "p50": 10.2, "p95": 18.3, "erros": 0}]
    c, lat = consumo._avaliar_latencia(turnos, ferr, "Tempo", "p")
    assert c["id"] == "C8" and c["status"] == "parcial" and lat["perguntas"] == 5
    assert lat["lentas"][0]["segundos"] == 90 and lat["lentas"][0]["pergunta"] == "Qual a receita?"
    assert {a["agentes"] for a in lat["por_agentes"]} == {"1", "2 ou mais"}
    assert "com 2 ou mais" in c["summary"] and "fora das chamadas" in c["summary"]
    vazio, nada = consumo._avaliar_latencia([], [], "Tempo", "p")
    assert vazio["status"] == "sem_acesso" and nada is None
