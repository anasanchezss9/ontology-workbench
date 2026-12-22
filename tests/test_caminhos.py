import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import caminhos  # noqa: E402
from core import DatabricksError  # noqa: E402

AG = [{"space_id": "01f1abc", "title": "Bela Raiz · Vendas (curado)", "nota": "receita, margem e ticket"}]


def test_gerar_textos():
    t = caminhos.gerar(AG, "- Receita = só FATURADO.", "vendas da Bela Raiz", "vendas-oficial")
    assert "01f1abc · Bela Raiz · Vendas (curado): receita" in t["instrucoes"]
    assert t["skill_md"].startswith("---\nname: vendas-oficial\n")
    assert "Receita = só FATURADO" in t["recomendacoes"] and "Receita = só FATURADO" in t["skill_md"]
    assert t["chars"]["instrucoes"] == len(t["instrucoes"]) and not t["avisos"]


def test_gerar_valida():
    with pytest.raises(DatabricksError):
        caminhos.gerar(AG, "", "x", "Nome Ruim")
    with pytest.raises(DatabricksError):
        caminhos.gerar([], "", "x", "ok")
    assert any("Sem regras" in a for a in caminhos.gerar(AG, "", "x", "ok")["avisos"])
    longo = caminhos.gerar(AG, "x" * 21000, "x", "ok")
    assert any("20000" in a for a in longo["avisos"])


def test_texto_por_modo():
    t = caminhos.gerar(AG, "- regra", "vendas", "vendas-oficial")
    assert caminhos.texto("livre", "Qual a receita?", t) == "Qual a receita?"
    assert caminhos.texto("skill", "Qual a receita?", t) == "/vendas-oficial Qual a receita?"
    r = caminhos.texto("recomendado", "Qual a receita?", t)
    assert r.startswith("# Recomendações") and r.endswith("## Pergunta do usuário\nQual a receita?")


def test_classificar():
    assert caminhos.classificar("ask_genie_space") == "agente"
    assert caminhos.classificar("episode_fetch") == "memoria"
    assert caminhos.classificar("execute_sql") == "sql"
    assert caminhos.classificar("search_assets") == "busca"
    assert caminhos.classificar("get_asset_info") == "busca"


def test_principal_e_bate():
    txt = "A Bela Raiz faturou **R$ 54.287.017,25** em 2026. Foram 1.234 vendas."
    assert caminhos.principal(txt) == "R$ 54.287.017,25"
    run = {"texto": txt, "principal": caminhos.principal(txt)}
    assert caminhos.bate(run, 54287017.25) is True
    assert caminhos.bate(run, 1234.0) is False  # vale o número em destaque, não um qualquer do texto
    assert caminhos.bate({"texto": "sem número", "principal": None}, 10.0) is False
    assert caminhos.bate(run, None) is None


def test_comparativo():
    def r(modo, certa, ag, sql, mem, secs, val):
        return {"modo": modo, "status": "ok", "certa": certa, "secs": secs, "principal": val,
                "resumo": {"agentes": ag, "sql_proprio": sql, "memoria": mem, "skill": False}}
    runs = [r("livre", False, [], 2, 1, 40, "R$ 1"), r("livre", True, [], 1, 0, 60, "R$ 2"),
            r("recomendado", True, ["A"], 0, 0, 50, "R$ 2"), r("recomendado", True, ["A"], 0, 0, 70, "R$ 2")]
    c = {x["modo"]: x for x in caminhos.comparativo(runs, ["livre", "recomendado"])}
    assert c["livre"]["certas"] == 1 and c["livre"]["com_sql_proprio"] == 2 and not c["livre"]["estavel"]
    assert c["recomendado"]["certas"] == 2 and c["recomendado"]["agentes_media"] == 1.0 and c["recomendado"]["estavel"]
    assert c["livre"]["com_memoria"] == 1 and c["recomendado"]["tempo_medio"] == 60


def test_ano_nao_e_valor_e_pergunta_de_volta():
    txt = "Para **2026**, qual período você quer: ano civil ou fiscal?"
    assert caminhos.principal(txt) is None
    assert caminhos.pediu_esclarecimento(txt, None) is True
    run = {"texto": txt, "principal": None, "esclarecimento": True}
    assert caminhos.bate(run, 54287017.25) is None
    txt2 = "Em **2026** a receita foi **R$ 54.287.017,25**."
    assert caminhos.principal(txt2) == "R$ 54.287.017,25"
