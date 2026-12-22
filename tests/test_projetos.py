import datetime as dt
import re

import pytest

import projetos
from core import Ctx


@pytest.fixture(autouse=True)
def arquivo(tmp_path, monkeypatch):
    monkeypatch.setattr(projetos, "_store_obj", projetos._Arquivo(str(tmp_path)))
    yield


def ctx(email="ana@x.com"):
    return Ctx("tok", email)


def sala(sid, title, tabelas, bench=0, desc="Responde vendas por loja, canal e mês com a receita líquida oficial.",
         instr="x" * 250, exemplos=3, joins=1, dias=1):
    ct = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)).isoformat()
    return {"space_id": sid, "title": title, "description": desc, "create_time": ct, "update_time": ct,
            "serialized": {
                "data_sources": {"tables": [{"identifier": t} for t in tabelas]},
                "instructions": {"text_instructions": [{"content": [instr]}],
                                 "example_question_sqls": [{}] * exemplos, "join_specs": [{}] * joins},
                "benchmarks": {"questions": [{"question": [f"pergunta {i} de {title}"],
                                              "answer": [{"format": "SQL", "content": ["SELECT 1"]}]} for i in range(bench)]}}}


def fer(salas, resposta=None):
    by = {s["space_id"]: s for s in salas}
    chamadas = []

    def perguntar(p, scope):
        chamadas.append(p)
        if resposta:
            return resposta(p)
        return {"verdict": "igual", "value_verdict": "igual",
                "assets": [{"used": True}], "sources": [{"type": "agente", "label": p.get("agente", "")}]}

    f = projetos.Ferramentas(lambda: [{k: v for k, v in s.items() if k != "serialized"} for s in salas],
                             lambda ids: [by[i] for i in ids if i in by], perguntar,
                             scan=lambda schemas, spaces: {"overall": 61, "layers": [], "spaces": []},
                             consumo=lambda: {"score": 70, "checks": []},
                             raw_re=re.compile(r"\.(bronze|raw)\b|_bronze\b"))
    return f, chamadas


A = "a" * 32
B = "b" * 32
C = "c" * 32


def test_criar_valida_modo_e_escopo():
    with pytest.raises(projetos.ProjetoError):
        projetos.criar(ctx(), "x", "dominio", "", {}, "private")
    with pytest.raises(projetos.ProjetoError):
        projetos.criar(ctx(), "x", "lancamento", "", {"spaces": []}, "private")
    with pytest.raises(projetos.ProjetoError):
        projetos.criar(ctx(), "x", "outro", "", {}, "private")
    p = projetos.criar(ctx(), "Vendas", "dominio", "", {"schemas": "cat.ouro\ncat.bronze"}, "private")
    assert p["config"]["schemas"] == ["cat.ouro", "cat.bronze"] and p["execucoes"] == 0


def test_visibilidade_e_dono():
    p = projetos.criar(ctx(), "Privado", "ambiente", "", {}, "private")
    s = projetos.criar(ctx(), "Do time", "ambiente", "", {}, "shared")
    outro = ctx("bia@x.com")
    ids = {x["id"] for x in projetos.listar(outro)}
    assert s["id"] in ids and p["id"] not in ids
    with pytest.raises(projetos.ProjetoError):
        projetos.excluir(outro, s["id"])
    projetos.excluir(ctx(), p["id"])
    assert p["id"] not in {x["id"] for x in projetos.listar(ctx())}


def test_prontidao_agente():
    boa = projetos.prontidao_agente(sala(A, "Vendas", ["cat.ouro.fato", "cat.ouro.dim"], bench=6), re.compile(r"bronze"))
    assert boa["nota"] == 100
    ruim = projetos.prontidao_agente(sala(B, "Bruta", ["cat.bronze.vendas", "cat.bronze.lojas"], bench=0, desc="",
                                          instr="", exemplos=0, joins=0), re.compile(r"bronze"))
    assert ruim["nota"] == 0 and ruim["brutas"]


def test_concorrentes():
    ag = [projetos.prontidao_agente(sala(A, "Vendas", ["t.a", "t.b"])),
          projetos.prontidao_agente(sala(B, "Vendas (prd)", ["t.a", "t.b", "t.c"])),
          projetos.prontidao_agente(sala(C, "RH", ["t.x"]))]
    c = projetos.concorrentes(ag)
    assert len(c) == 1 and c[0]["sobreposicao"] == 67
    assert projetos.concorrentes(ag, alvo={C}) == []


def test_lancamento_usa_benchmarks_e_mede_roteamento():
    salas = [sala(A, "Campanhas (nova)", ["t.a"], bench=3, dias=2), sala(B, "Vendas antiga", ["t.a"], bench=2, dias=90)]

    def resp(p):
        ok = p["question"].endswith("0 de Campanhas (nova)")
        return {"verdict": "igual" if ok else "fonte_errada", "value_verdict": "igual",
                "assets": [{"used": ok}], "sources": [{"type": "agente", "label": "Campanhas (nova)" if ok else "Vendas antiga"}]}

    f, chamadas = fer(salas, resp)
    p = projetos.criar(ctx(), "Lançamento", "lancamento", "", {"desde_dias": 7, "por_agente": 2}, "private")
    res = projetos.executar(ctx(), {"id": p["id"], "mode": "lancamento", "config": p["config"]}, f)
    assert [a["title"] for a in res["result"]["agentes"]] == ["Campanhas (nova)"]
    assert len(chamadas) == 2 and all(c["expected_assets"] == [f"genie:{A}"] for c in chamadas)
    s = res["summary"]
    assert s["roteamento"] == 50 and s["acerto"] == 100 and s["concorrentes"] == 1
    assert res["result"]["concorrentes"][0]["b"] == "Vendas antiga"


def test_ambiente_e_historico():
    salas = [sala(A, "Boa", ["t.a"], bench=6), sala(B, "Sem descrição", ["t.b"], desc="", bench=0)]
    f, chamadas = fer(salas)
    p = projetos.criar(ctx(), "Produção", "ambiente", "", {"amostra": 3}, "private")
    pp = {"id": p["id"], "mode": "ambiente", "config": p["config"]}
    r1 = projetos.salvar_execucao(ctx(), p["id"], projetos.executar(ctx(), pp, f))
    assert r1["summary"]["nota"] == 70 and r1["summary"]["sem_descricao"] == 1 and len(chamadas) == 1
    r2 = projetos.salvar_execucao(ctx(), p["id"], projetos.executar(ctx(), pp, f))
    full = projetos.obter(ctx(), p["id"])
    assert full["execucoes"] == 2 and len(full["historico"]) == 2
    assert projetos.comparar(r2["summary"], r1["summary"])["nota"] == 0
    assert projetos.execucao(ctx(), p["id"], r1["id"])["result"]["mode"] == "ambiente"


def test_dominio_com_perguntas():
    f, chamadas = fer([])
    p = projetos.criar(ctx(), "Dom", "dominio", "", {"schemas": ["c.s"], "perguntas": [{"question": "Q?", "expected_sql": "SELECT 1"}]}, "private")
    res = projetos.executar(ctx(), {"id": p["id"], "mode": "dominio", "config": p["config"]}, f)
    assert res["summary"]["nota"] == 61 and res["summary"]["acerto"] == 100 and len(chamadas) == 1


def test_desvios():
    rs = [{"agente": "Nova", "roteou": False, "agentes_usados": ["Antiga"]},
          {"agente": "Nova", "roteou": False, "agentes_usados": ["Antiga"]},
          {"agente": "Nova", "roteou": True, "agentes_usados": ["Nova"]},
          {"agente": "Outra", "roteou": False, "agentes_usados": []}]
    d = {x["sala"]: x for x in projetos.desvios(rs)}
    assert d["Nova"]["pela_sala"] == 1 and d["Nova"]["outras"] == [("Antiga", 2)]
    assert d["Outra"]["outras"] == [("tabelas, sem Genie Agent", 1)]


def test_grupos_e_amostra_sem_repetir():
    copias = [sala(c * 32, f"Vendas cópia {c}", ["t.v", "t.l"], bench=3) for c in "abc"]
    outra = sala("d" * 32, "RH", ["t.rh"], bench=3)
    f, chamadas = fer(copias + [outra])
    p = projetos.criar(ctx(), "Prod", "ambiente", "", {"amostra": 4}, "private")
    res = projetos.executar(ctx(), {"id": p["id"], "mode": "ambiente", "config": p["config"]}, f)
    g = res["result"]["grupos"]
    assert len(g) == 1 and len(g[0]["salas"]) == 3 and res["summary"]["concorrentes"] == 1
    assert len(chamadas) == 2  # uma sala do grupo das cópias e a de RH


def test_comparar_so_mesma_versao_e_perguntas():
    a = {"versao": 2, "perguntas_id": "x", "acerto": 80, "nota": 70}
    assert projetos.comparar(a, {"versao": 1, "perguntas_id": "x", "acerto": 50, "nota": 60}) == {}
    assert projetos.comparar(a, {"versao": 2, "perguntas_id": "y", "acerto": 50, "nota": 60}) == {"nota": 10}
    assert projetos.comparar(a, {"versao": 2, "perguntas_id": "x", "acerto": 50, "nota": 60}) == {"nota": 10, "acerto": 30}


def test_grupos_sem_transitividade():
    ag = [projetos.prontidao_agente(sala("a" * 32, "A", ["t.1", "t.2"])),
          projetos.prontidao_agente(sala("b" * 32, "B", ["t.2", "t.3"], desc="")),
          projetos.prontidao_agente(sala("c" * 32, "C", ["t.3", "t.4"], desc="", instr=""))]
    pares = [{"a_id": "a" * 32, "b_id": "b" * 32, "sobreposicao": 60}, {"a_id": "b" * 32, "b_id": "c" * 32, "sobreposicao": 60}]
    g = projetos.grupos(pares, ag)
    assert [len(x["salas"]) for x in g] == [2] and {s["title"] for s in g[0]["salas"]} == {"A", "B"}


def test_conclusao_lancamento():
    f, _ = fer([sala(A, "Nova", ["t.a"], bench=2, dias=1), sala(B, "Antiga", ["t.a"], bench=0, dias=90)],
               lambda p: {"verdict": "fonte_errada", "value_verdict": "igual", "assets": [{"used": False}],
                          "sources": [{"type": "agente", "label": "Antiga"}]})
    p = projetos.criar(ctx(), "L", "lancamento", "", {"desde_dias": 7}, "private")
    out = projetos.executar(ctx(), {"id": p["id"], "mode": "lancamento", "config": p["config"]}, f)["result"]
    assert "0 de 2" in out["conclusao"] and "Antiga" in out["conclusao"] and "outra sala" in out["conclusao"]
    assert any(a.startswith("Certificar Nova") for a in out["acoes"])


def test_copias_por_ambiente():
    ag = [{"space_id": "1", "title": "BricksStore · Vendas (dev)", "nota": 60, "tabelas": ["c.bricksstore_dev.vendas"]},
          {"space_id": "2", "title": "BricksStore · Vendas (prd)", "nota": 70, "tabelas": ["c.bricksstore_prd.vendas"]},
          {"space_id": "3", "title": "BricksStore · Vendas hml", "nota": 65, "tabelas": ["c.bricksstore_hml.vendas"]},
          {"space_id": "4", "title": "Metas", "nota": 50, "tabelas": ["c.ouro.metas"]}]
    cs = projetos.copias_ambiente(ag)
    assert len(cs) == 1 and cs[0]["ambientes"] == ["dev", "hml", "prd"]
    assert projetos._ambiente({"title": "Vendas", "tabelas": ["c.loja_dev.x"]}) == "dev"
