"""
Testes dos checks com dados fixos, sem workspace: troca a coleta (_collect) por um dicionário.

    cd src && pip install -r app/requirements.txt pytest && python -m pytest tests -q
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import checks  # noqa: E402

CAT = "demo"
GOLD = f"{CAT}.vendas_ouro"
RAW = f"{CAT}.vendas_bronze"
SPACE = "a" * 32
BIG = "b" * 32


class FakeCtx:
    user_token = "x"

    def identity_label(self) -> str:
        return "teste"


def table(schema: str, name: str, ttype: str = "MANAGED", comment: str = "") -> dict:
    cat, sch = schema.split(".")
    return {"table_catalog": cat, "table_schema": sch, "table_name": name, "table_type": ttype, "comment": comment,
            "table_owner": "grupo-vendas", "created": "2026-01-01", "last_altered": "2026-12-01"}


def base_data(**over) -> dict:
    mv_spec = {
        "source": f"{GOLD}.fato_pedido",
        "dimensions": [{"name": "ciclo", "comment": "Ciclo de vendas", "synonyms": ["campanha"], "display_name": "Ciclo"},
                       {"name": "canal"}],
        "measures": [{"name": "receita", "comment": "Receita líquida em BRL", "synonyms": ["vendas"],
                      "display_name": "Receita", "format": {"type": "currency"}}],
    }
    d = {
        "tables": [table(GOLD, "fato_pedido"), table(GOLD, "dim_consultora"), table(GOLD, "mv_receita", "METRIC_VIEW"),
                   table(RAW, "pedidos_raw")],
        "columns": [], "table_tags": [], "column_tags": [], "constraints": [], "pk_all": [],
        "schema_tags": [{"catalog_name": CAT, "schema_name": "vendas_ouro", "tag_name": "system.certification_status",
                         "tag_value": "certified"},
                        {"catalog_name": CAT, "schema_name": "vendas_ouro", "tag_name": "Vendas/Ciclo", "tag_value": ""}],
        "catalog_tags": [],
        "table_privs": [], "schema_privs": [], "catalog_privs": [], "masks": [], "row_filters": [], "abac": [],
        "lineage": [], "genie_queries": [], "genie_audit": [], "dq": [], "serving": [], "tag_policies": {},
        "genie_one_traces": [], "genie_one_table": None,
        "domains": [
            {"domain_id": "d1", "tag_key": "Vendas", "display_name": "Vendas"},
            {"domain_id": "d2", "tag_key": "Vendas/Ciclo", "display_name": "Ciclo", "parent_domain_id": "d1"},
            {"domain_id": "d3", "tag_key": "Rascunho", "effective_draft": {"display_name": "Rascunho"}},
            {"domain_id": "system-general-domain-1", "tag_key": "Geral"},
        ],
        "pages": [{"name": "pages/p1", "domain": "domains/d1", "state": "PUBLISHED"},
                  {"name": "pages/p2", "domain": "domains/d2", "state": "DRAFT"}],
        "metric_views": [{"full_name": f"{GOLD}.mv_receita", "comment": "Receita por ciclo", "spec": mv_spec}],
        "spaces": [
            {"space_id": SPACE, "title": "Vendas", "description": "Receita por ciclo",
             "serialized": {"data_sources": {"tables": [{"identifier": f"`{CAT}`.`vendas_ouro`.`mv_receita`"},
                                                        {"identifier": f"{GOLD}.fato_pedido"}]},
                            "benchmarks": {"questions": [
                                {"id": "1", "question": ["Qual a receita ", "do ciclo 12?"],
                                 "answer": [{"format": "SQL", "content": ["SELECT 1\n", "FROM t"]}]},
                                {"id": "2", "question": "Sem gabarito", "answer": []},
                                "lixo"]}}},
            {"space_id": BIG, "title": "Tudo", "description": "",
             "serialized": {"data_sources": {"tables": [{"identifier": f"{GOLD}.t{i}"} for i in range(30)]}}},
        ],
        "genie_excluded": {"dashboard": ["c" * 32], "lixeira": []},
        "_errors": {}, "_timings": {},
    }
    d.update(over)
    return d


def scan(monkeypatch, data: dict) -> dict:
    monkeypatch.setattr(checks, "_collect", lambda ctx, scope, extra: data)
    return checks.run_scan(FakeCtx(), [GOLD, RAW])


def by_id(res: dict) -> dict[str, dict]:
    return {c["id"]: c for c in res["checks"]}


def test_todos_os_checks_tem_impacto(monkeypatch):
    res = scan(monkeypatch, base_data())
    ids = [c["id"] for c in res["checks"]]
    assert len(ids) == 32 and len(set(ids)) == 32
    assert all(c["impact"] for c in res["checks"])
    assert set(checks.IMPACT) == set(ids)


def test_certificacao_herdada_do_schema(monkeypatch):
    c = by_id(scan(monkeypatch, base_data()))
    assert c["L3.3"]["score"] == 1.0
    assert "herdando do schema" in c["L3.3"]["summary"]


def test_certificacao_da_tabela_prevalece(monkeypatch):
    tags = [{"catalog_name": CAT, "schema_name": "vendas_ouro", "table_name": "fato_pedido",
             "tag_name": "system.certification_status", "tag_value": "deprecated"}]
    res = scan(monkeypatch, base_data(table_tags=tags))
    nodes = {n["id"]: n for n in res["graph"]["nodes"]}
    assert nodes[f"{GOLD}.fato_pedido"]["deprecated"] and not nodes[f"{GOLD}.fato_pedido"]["certified"]
    assert nodes[f"{GOLD}.dim_consultora"]["certified"]
    drift = by_id(res)["L5.4"]["evidence"]
    assert any("fato_pedido, marcada como depreciada" in e["detalhe"] for e in drift)


def test_certificacao_herdada_do_catalogo(monkeypatch):
    data = base_data(schema_tags=[], catalog_tags=[{"catalog_name": CAT, "tag_name": "certification_status",
                                                    "tag_value": "Certified"}])
    assert by_id(scan(monkeypatch, data))["L3.3"]["score"] == 1.0


def test_domains_e_pages(monkeypatch):
    res = scan(monkeypatch, base_data())
    c = by_id(res)
    # As 3 tabelas curadas herdam o Domain Vendas/Ciclo do schema; o subdomínio sobe para Vendas.
    assert c["L2.5"]["score"] == 1.0
    assert "Vendas" in c["L2.5"]["summary"]
    assert c["L2.6"]["score"] == 1.0 and "1 em rascunho" in c["L2.6"]["summary"]
    assert {m["id"] for m in res["manual"]} == {"M0.1", "M5.1", "M5.2"}


def test_domains_sem_permissao_volta_para_o_checklist(monkeypatch):
    data = base_data(domains=None, pages=None, _errors={"domains": "403 /api/2.0/domains: PERMISSION_DENIED",
                                                        "pages": "403 /api/2.0/knowledge/pages: PERMISSION_DENIED"})
    res = scan(monkeypatch, data)
    c = by_id(res)
    assert c["L2.5"]["status"] == "sem_acesso" and "MANAGE DISCOVER" in c["L2.5"]["summary"]
    assert c["L2.6"]["status"] == "sem_acesso"
    assert {"M2.1", "M2.2"} <= {m["id"] for m in res["manual"]}
    layer2 = next(l for l in res["layers"] if l["layer"] == 2)
    assert layer2["checks"] == 6


def test_pages_sem_permissao_mantem_so_m22(monkeypatch):
    data = base_data(pages=None, _errors={"pages": "403 PERMISSION_DENIED"})
    res = scan(monkeypatch, data)
    manual = {m["id"] for m in res["manual"]}
    assert "M2.2" in manual and "M2.1" not in manual


def test_pages_lista_incompleta(monkeypatch):
    data = base_data(pages=None, _errors={"pages": "206 Lista incompleta em /api/2.0/knowledge/pages (mais de 200 páginas)."})
    c = by_id(scan(monkeypatch, data))
    assert c["L2.6"]["status"] == "sem_acesso" and "20 mil Pages" in c["L2.6"]["summary"]


def test_tabela_fora_de_domain(monkeypatch):
    data = base_data(schema_tags=[])
    c = by_id(scan(monkeypatch, data))
    assert c["L2.5"]["score"] == 0.0
    assert c["L2.5"]["evidence"][0]["objeto"] == GOLD
    assert c["L2.6"]["score"] == 0.0


def test_foco_do_agente_e_mv_com_a_fonte(monkeypatch):
    c = by_id(scan(monkeypatch, base_data()))
    assert c["L3.6"]["score"] == 0.5
    assert c["L3.6"]["evidence"][0]["detalhe"].startswith("30 fontes (no limite)")
    assert c["L3.7"]["score"] == 0.0
    assert "mv_receita junto com demo.vendas_ouro.fato_pedido" in c["L3.7"]["evidence"][0]["detalhe"]


def test_cobertura_das_metric_views(monkeypatch):
    c = by_id(scan(monkeypatch, base_data()))
    # comentário da view 1, comentários 2/3, sinônimos 2/3, display_name 2/3, format nas medidas 1.
    assert c["L2.4"]["score"] == pytest.approx((1 + 2 / 3 * 3 + 1) / 5, abs=0.001)
    assert "sinônimos em 67%" in c["L2.4"]["evidence"][0]["detalhe"]


def test_benchmarks_e_genie_excluidos(monkeypatch):
    res = scan(monkeypatch, base_data())
    assert res["benchmarks"] == [{"space_id": SPACE, "title": "Vendas", "question": "Qual a receita do ciclo 12?",
                                  "sql": "SELECT 1\nFROM t"},
                                 {"space_id": SPACE, "title": "Vendas", "question": "Sem gabarito", "sql": ""}]
    assert res["genie_excluded"] == {"dashboard": 1, "lixeira": 0}
    assert "1 Genie de dashboard" in by_id(res)["L3.2"]["summary"]


def test_pick_spaces():
    q = [{"space_id": s} for s in ("1" * 32, "2" * 32, "3" * 32, "1" * 32)]
    hidden = [{"space_id": "2" * 32, "dash": "4", "trash": "0"}, {"space_id": "3" * 32, "dash": "0", "trash": "1"}]
    ids, excl = checks._pick_spaces(q, hidden, ["2" * 32, " ", "nao-e-id"])
    # O informado na tela entra mesmo sendo de dashboard: foi pedido explicitamente.
    assert ids == ["1" * 32, "2" * 32]
    assert excl == {"dashboard": ["2" * 32], "lixeira": ["3" * 32]}


def test_http_status():
    assert checks._http_status("403 /api/2.0/domains: denied") == 403
    assert checks._http_status("Lista sem status") == 0
    assert checks._http_status(None) == 0


class PagedCtx:
    def __init__(self, pages: dict[str, list[dict]], fail: dict[str, int] | None = None):
        self.pages, self.fail, self.calls = pages, fail or {}, []

    def api(self, method, path, params=None, **kw):
        self.calls.append((path, (params or {}).get("page_token")))
        if path in self.fail:
            raise checks.DatabricksError(self.fail[path], f"{path}: erro")
        seq = self.pages[path]
        i = int((params or {}).get("page_token") or 0)
        return seq[i]


def test_discover_pagina_ate_o_fim():
    ctx = PagedCtx({"/api/2.0/domains": [{"domains": [{"domain_id": "a"}], "next_page_token": "1"},
                                         {"domains": [{"domain_id": "b"}]}]})
    name, rows, err, _ = checks._discover(ctx, "domains", checks.DOMAINS_PATHS, "domains")
    assert (name, [r["domain_id"] for r in rows], err) == ("domains", ["a", "b"], None)


def test_discover_tenta_o_caminho_alternativo_no_404():
    ctx = PagedCtx({"/api/discover/v1/domains": [{"domains": [{"domain_id": "a"}]}]},
                   fail={"/api/2.0/domains": 404})
    _, rows, err, _ = checks._discover(ctx, "domains", checks.DOMAINS_PATHS, "domains")
    assert rows == [{"domain_id": "a"}] and err is None


def test_discover_403_nao_tenta_de_novo():
    ctx = PagedCtx({}, fail={"/api/2.0/domains": 403})
    _, rows, err, _ = checks._discover(ctx, "domains", checks.DOMAINS_PATHS, "domains")
    assert rows is None and checks._http_status(err) == 403 and len(ctx.calls) == 1


def test_discover_lista_incompleta_nao_vira_contagem():
    ctx = PagedCtx({"/api/2.0/knowledge/pages": [{"pages": [], "next_page_token": str(i + 1)} for i in range(5)]})
    _, rows, err, _ = checks._discover(ctx, "pages", checks.PAGES_PATHS, "pages", max_pages=3)
    assert rows is None and checks._http_status(err) == 206


def test_enrich_certificacao_herdada():
    import genie_one

    class SqlCtx:
        def sql(self, statement, **kw):
            assert "schema_tags" in statement and "catalog_tags" in statement
            return [{"lvl": "0", "k": f"{GOLD}.a", "v": "deprecated"},
                    {"lvl": "1", "k": GOLD, "v": "certified"}]

        def api(self, *a, **kw):
            raise AssertionError("sem agentes no teste")

    srcs = [{"type": "tabela", "name": f"{GOLD}.a"}, {"type": "tabela", "name": f"{GOLD}.b"},
            {"type": "tabela", "name": f"{RAW}.c"}]
    out = {s["name"]: s["cert"] for s in genie_one.enrich(SqlCtx(), srcs)}
    assert out == {f"{GOLD}.a": "deprecated", f"{GOLD}.b": "certified", f"{RAW}.c": ""}


def test_assinatura_do_conjunto_de_perguntas():
    import history

    assert history.question_set(["Qual a receita?", "Quantas  consultoras?"]) == \
        history.question_set(["quantas consultoras?", "Qual a receita?", " "])
    assert history.question_set(["A"]) != history.question_set(["B"])
