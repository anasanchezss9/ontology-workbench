#!/usr/bin/env python3
"""
Setup do Ontology Workbench: demo e app.yaml. O instalar.py, na raiz, chama estas funções e faz
também o deploy; use este arquivo sozinho para recriar a demo ou trocar os valores do app.yaml.
Idempotente: rodar de novo recria a demo e reaproveita o Genie.

O que faz:
  1. (--demo) Cria a Bela Raiz Cosméticos, empresa fictícia, em <catalogo>.<prefixo>_bronze|_prata|_ouro,
     com falhas plantadas para cada camada do guia (ver demo.sql).
  2. (--demo) Cria ou atualiza um Genie Agent de demo pobre em contexto, que lê uma tabela bronze.
  3. Grava DATABRICKS_WAREHOUSE_ID, DEFAULT_SCHEMAS e DEFAULT_GENIE_SPACE_ID no app.yaml.

Uso:
    python3 setup/setup.py --profile <perfil> --warehouse <id> --demo --catalog <catalogo>
    # sem demo, já sugerindo os schemas do domínio piloto:
    python3 setup/setup.py --profile <perfil> --warehouse <id> --schemas vendas.gold,vendas.silver
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from pathlib import Path

try:
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.service.sql import StatementState
except ImportError:
    sys.exit("Falta o SDK. Rode:  pip install databricks-sdk")

HERE = Path(__file__).resolve().parent
APP_YAML = HERE.parent / "app" / "app.yaml"
DEMO_TITLE = "Bela Raiz — Vendas (demo Ontology Workbench)"


def run_sql(w: WorkspaceClient, wh: str, sql: str) -> list[list]:
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=wh, wait_timeout="50s")
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(f"{r.status.error.message if r.status.error else r.status.state}\n--- SQL ---\n{sql[:400]}")
    return (r.result.data_array if r.result else None) or []


def wide_cols() -> str:
    extras = []
    for i in range(1, 60):
        extras.append(f"round(valor_liquido * {i / 100:.2f}, 2) AS vl_aux_{i:02d}")
    return ",\n  ".join(extras)


def create_demo(w: WorkspaceClient, wh: str, cat: str, prefix: str) -> None:
    body = (HERE / "demo.sql").read_text(encoding="utf-8")
    body = "\n".join(l for l in body.splitlines() if not l.startswith("--"))
    body = body.replace("{cat}", cat).replace("{p}", prefix).replace("{wide_cols}", wide_cols())
    stmts = [s.strip() for s in body.split("\n;;") if s.strip()]
    for i, s in enumerate(stmts, 1):
        first = re.sub(r"\s+", " ", s)[:90]
        print(f"  [{i}/{len(stmts)}] {first}")
        run_sql(w, wh, s)


def _id() -> str:
    return uuid.uuid4().hex


def demo_space(w: WorkspaceClient, wh: str, cat: str, prefix: str) -> str:
    ouro, bronze = f"{cat}.{prefix}_ouro", f"{cat}.{prefix}_bronze"
    tables = sorted([f"{ouro}.fato_pedidos", f"{ouro}.dim_consultora", f"{ouro}.dim_produto",
                     f"{bronze}.raw_pedidos_erp"])
    # Gabarito que a aba Validar importa. A meta erra de propósito: o agente não tem a tabela de metas.
    bench = [
        ("Qual a receita líquida do ciclo C10/2026?",
         f"SELECT round(SUM(valor_liquido), 2) FROM {ouro}.fato_pedidos WHERE ciclo = 'C10/2026' AND status = 'FATURADO'"),
        ("Quantas consultoras fizeram pedido em outubro de 2026?",
         f"SELECT COUNT(DISTINCT id_consultora) FROM {ouro}.fato_pedidos "
         f"WHERE dt_pedido BETWEEN '2026-10-01' AND '2026-10-31' AND status = 'FATURADO'"),
        ("Qual a meta total do ciclo C05/2026?",
         f"SELECT SUM(meta_valor) FROM {ouro}.fato_metas_ciclo WHERE ciclo = 'C05/2026'"),
    ]
    serialized = {
        "version": 2,
        "config": {"sample_questions": [{"id": _id(), "question": ["Quanto vendemos no ciclo C10/2026?"]}]},
        "data_sources": {"tables": [{"identifier": t} for t in tables]},
        "instructions": {"text_instructions": [{"id": _id(), "content": ["Responda perguntas sobre vendas.\n"]}]},
        "benchmarks": {"questions": sorted(
            [{"id": _id(), "question": [q], "answer": [{"format": "SQL", "content": [s]}]} for q, s in bench],
            key=lambda x: x["id"])},
    }
    me = w.current_user.me().user_name
    existing = None
    token = None
    while True:
        page = w.api_client.do("GET", "/api/2.0/genie/spaces", query={"page_size": 100, **({"page_token": token} if token else {})})
        for s in page.get("spaces", []):
            if s.get("title") == DEMO_TITLE:
                existing = s["space_id"]
        token = page.get("next_page_token")
        if existing or not token:
            break
    payload = {"title": DEMO_TITLE, "warehouse_id": wh,
               "description": "Genie de demo do Ontology Workbench, com pouco contexto de propósito.",
               "serialized_space": json.dumps(serialized, ensure_ascii=False)}
    if existing:
        w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{existing}", body=payload)
        print(f"  Genie Agent atualizado: {existing}")
        return existing
    payload["parent_path"] = f"/Users/{me}/ontology-workbench-demo"
    w.workspace.mkdirs(payload["parent_path"])
    sid = w.api_client.do("POST", "/api/2.0/genie/spaces", body=payload)["space_id"]
    print(f"  Genie Agent criado: {sid}")
    return sid


def write_app_yaml(wh: str, schemas: str, space: str, llm: str, trace_table: str,
                   lakebase_endpoint: str | None = None) -> None:
    """None mantém o valor que já está no app.yaml."""
    text = APP_YAML.read_text(encoding="utf-8")
    for name, value in (("DATABRICKS_WAREHOUSE_ID", wh), ("DEFAULT_SCHEMAS", schemas),
                        ("DEFAULT_GENIE_SPACE_ID", space), ("LLM_ENDPOINT", llm),
                        ("GENIE_TRACE_TABLE", trace_table), ("LAKEBASE_ENDPOINT", lakebase_endpoint)):
        if value is None:
            continue
        text = re.sub(rf'(- name: {name}\n\s+value: )"[^"]*"', lambda m: f'{m.group(1)}"{value}"', text)
    APP_YAML.write_text(text, encoding="utf-8")
    print(f"  app.yaml atualizado ({APP_YAML})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=None)
    ap.add_argument("--warehouse", required=True)
    ap.add_argument("--demo", action="store_true", help="cria a Bela Raiz e o Genie de demo")
    ap.add_argument("--catalog", default="", help="catálogo da demo (com CREATE SCHEMA); obrigatório com --demo")
    ap.add_argument("--prefix", default="ontology_wb")
    ap.add_argument("--schemas", default="",
                    help="schemas sugeridos na tela (catalogo.schema ou catalogo.*), separados por vírgula")
    ap.add_argument("--space", default="", help="Genie Agent sugerido na aba Validar")
    ap.add_argument("--llm", default="databricks-claude-sonnet-4-5")
    ap.add_argument("--trace-table", default="",
                    help="tabela de traces do Unity Gateway (check L5.5); vazio = procurar unity_gateway_otel_spans")
    ap.add_argument("--lakebase-endpoint", default=None,
                    help="projects/<projeto>/branches/production/endpoints/primary; sem o parâmetro, fica o que está no app.yaml")
    a = ap.parse_args()
    if a.demo and not a.catalog:
        ap.error("--demo precisa de --catalog <catalogo>")

    w = WorkspaceClient(profile=a.profile) if a.profile else WorkspaceClient()
    print(f"Workspace: {w.config.host}")
    schemas, space = a.schemas, a.space
    if a.demo:
        print("1. Dados fictícios")
        create_demo(w, a.warehouse, a.catalog, a.prefix)
        print("2. Genie Agent de demo")
        space = demo_space(w, a.warehouse, a.catalog, a.prefix)
        schemas = schemas or ",".join(f"{a.catalog}.{a.prefix}_{x}" for x in ("bronze", "prata", "ouro"))
    print("3. app.yaml")
    write_app_yaml(a.warehouse, schemas, space, a.llm, a.trace_table, a.lakebase_endpoint)
    print("Pronto. Para subir o app: python3 instalar.py --profile <perfil> (ou databricks bundle deploy e run)")


if __name__ == "__main__":
    main()
