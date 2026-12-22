#!/usr/bin/env python3
"""
Instalador do Ontology Workbench num workspace Databricks.

Pergunta só o que não dá para descobrir sozinho (o warehouse, se houver mais de um), grava o
app/app.yaml, faz o deploy do bundle e sobe o app. Pode rodar de novo: atualiza o que já existe.

    python3 instalar.py --profile <perfil>
    python3 instalar.py --profile <perfil> --lakebase --grupo <grupo-que-vai-usar>
    python3 instalar.py --profile <perfil> --demo --catalog <catalogo>      # com a empresa fictícia
    python3 instalar.py --profile <perfil> --remover                        # apaga o app (e o Lakebase)

Precisa de Python 3.10+, `pip install databricks-sdk` e do Databricks CLI autenticado no perfil
(`databricks auth login -p <perfil> --host https://<workspace>`).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.errors import NotFound
    from databricks.sdk.service.apps import AppAccessControlRequest, AppPermissionLevel
except ImportError:
    sys.exit("Falta o SDK do Databricks. Rode:  pip install databricks-sdk")

RAIZ = Path(__file__).resolve().parent
CLI_TESTADO = (1, 29)
LLM_PADRAO = "databricks-claude-sonnet-4-5"
SYSTEM_TABLES = ("system.access.table_lineage", "system.query.history", "system.access.audit")


def _carregar_setup():
    spec = importlib.util.spec_from_file_location("ow_setup", RAIZ / "setup" / "setup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SETUP = _carregar_setup()


_passo = 0


def titulo(texto: str) -> None:
    global _passo
    _passo += 1
    print(f"\n{_passo}. {texto}")


def perguntar(a: argparse.Namespace, texto: str, padrao: str = "") -> str:
    if a.sim or not sys.stdin.isatty():
        return padrao
    r = input(f"   {texto}{f' [{padrao}]' if padrao else ''}: ").strip()
    return r or padrao


def confirmar(a: argparse.Namespace, texto: str) -> bool:
    if a.sim:
        return True
    if not sys.stdin.isatty():
        sys.exit(f"   {texto} Sem terminal interativo, não confirmo sozinho: rode de novo com --sim.")
    return perguntar(a, f"{texto} (s/n)", "s").lower().startswith("s")


def cli(a: argparse.Namespace, *args: str, capturar: bool = False) -> str:
    cmd = ["databricks", *args, "-p", a.profile]
    if capturar:
        r = subprocess.run(cmd, cwd=RAIZ, capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"Falhou: {' '.join(cmd)}\n{r.stderr.strip()}")
        return r.stdout
    print(f"   $ {' '.join(cmd)}")
    if subprocess.run(cmd, cwd=RAIZ).returncode != 0:
        raise SystemExit(f"Falhou: {' '.join(cmd)}. A mensagem acima diz o motivo; corrija e rode o instalador de novo.")
    return ""


def bundle_vars(cfg: dict) -> list[str]:
    v = ["--var", f"app_name={cfg['app_name']}", "--var", f"warehouse_id={cfg['warehouse_id']}",
         "--var", f"llm_endpoint={cfg['llm_endpoint']}"]
    if cfg["alvo"] == "com-lakebase":
        v += ["--var", f"lakebase_project={cfg['lakebase_project']}"]
    return v


def arquivo_estado(profile: str, app_name: str) -> Path:
    """Um arquivo por perfil e por app; o formato antigo (só o perfil) continua valendo se for do mesmo app."""
    perfil = re.sub(r"[^\w-]", "_", profile)
    novo = RAIZ / f".instalacao-{perfil}-{app_name}.json"
    antigo = RAIZ / f".instalacao-{perfil}.json"
    if not novo.exists() and antigo.exists():
        try:
            if json.loads(antigo.read_text()).get("app_name") == app_name:
                return antigo
        except ValueError:
            pass
    return novo


def checar_cli() -> None:
    if not shutil.which("databricks"):
        sys.exit("Não achei o Databricks CLI. Instale: https://docs.databricks.com/dev-tools/cli/install.html")
    out = subprocess.run(["databricks", "--version"], capture_output=True, text=True).stdout
    m = re.search(r"v?(\d+)\.(\d+)", out)
    if m and (int(m[1]), int(m[2])) < CLI_TESTADO:
        print(f"   Aviso: CLI {m[0]}; o instalador foi testado com a {'.'.join(map(str, CLI_TESTADO))}. "
              "Se o deploy falhar, atualize o CLI.")


def escolher_warehouse(a: argparse.Namespace, w: WorkspaceClient) -> str:
    if a.warehouse:
        w.warehouses.get(a.warehouse)
        return a.warehouse
    def estado(x) -> str:
        return x.state.value.lower() if x.state else "?"

    whs = sorted(w.warehouses.list(), key=lambda x: (not x.enable_serverless_compute, estado(x) != "running",
                                                     x.name or ""))
    if not whs:
        sys.exit("Nenhum SQL warehouse visível para você. Crie um (serverless, de preferência) ou peça CAN_USE.")
    if len(whs) > 1 and not a.sim and sys.stdin.isatty():
        for i, x in enumerate(whs[:15], 1):
            tipo = "serverless" if x.enable_serverless_compute else (x.warehouse_type.value.lower() if x.warehouse_type else "?")
            print(f"     {i:2}) {x.name}  ({tipo}, {estado(x)})  {x.id}")
        while True:
            r = perguntar(a, "Qual warehouse o app usa? Número da lista", "1")
            if r.isdigit() and 1 <= int(r) <= min(len(whs), 15):
                return whs[int(r) - 1].id
            print(f"   Digite um número de 1 a {min(len(whs), 15)}, ou use --warehouse <id>.")
    print(f"   Usando {whs[0].name} ({whs[0].id}). Para outro, use --warehouse <id>.")
    return whs[0].id


def escolher_llm(w: WorkspaceClient, preferido: str) -> str:
    try:
        w.serving_endpoints.get(preferido)
        return preferido
    except NotFound:
        pass
    candidatos = [e.name for e in w.serving_endpoints.list()
                  if e.name and re.match(r"databricks-(claude|gpt|meta-llama|gemini)", e.name)]
    if not candidatos:
        sys.exit(f"O endpoint {preferido} não existe neste workspace e não achei outro de Foundation Model. "
                 "Use --llm <nome-do-endpoint>.")
    escolhido = sorted(candidatos, key=lambda n: (not n.startswith("databricks-claude"), n))[0]
    print(f"   {preferido} não existe aqui; usando {escolhido}. Para outro, use --llm <nome>.")
    return escolhido


def checar_app_existente(a: argparse.Namespace, w: WorkspaceClient, nome: str, ja_instalado: bool) -> None:
    try:
        w.apps.get(nome)
    except NotFound:
        return
    if ja_instalado:
        print(f"   O app {nome} já existe e foi criado por este instalador: vou atualizar.")
        return
    print(f"   Já existe um app chamado {nome} neste workspace. Se ele não foi criado por este bundle, o "
          "deploy falha; nesse caso, rode de novo com --app-name <outro-nome>.")
    if not confirmar(a, "Continuar assim mesmo?"):
        sys.exit(1)


def checar_acesso(w: WorkspaceClient, wh: str) -> list[str]:
    sem = []
    for t in SYSTEM_TABLES:
        try:
            SETUP.run_sql(w, wh, f"SELECT 1 FROM {t} LIMIT 1")
        except Exception:  # noqa: BLE001
            sem.append(t)
    return sem


def remover(a: argparse.Namespace) -> None:
    est = arquivo_estado(a.profile, a.app_name)
    if not est.exists():
        sys.exit(f"Não achei {est.name}: rode o --remover na mesma pasta, com o mesmo --profile e o mesmo "
                 "--app-name da instalação.")
    cfg = json.loads(est.read_text())
    print(f"Vou apagar o app {cfg['app_name']}"
          + (f" e o projeto Lakebase {cfg['lakebase_project']}, com o histórico de scans" if cfg["alvo"] == "com-lakebase" else "")
          + ". As correções aplicadas no catálogo e os schemas da demo continuam onde estão.")
    if not confirmar(a, "Confirma?"):
        sys.exit(1)
    cli(a, "bundle", "destroy", "-t", cfg["alvo"], "--auto-approve", *bundle_vars(cfg))
    est.unlink()
    if cfg.get("demo_schemas"):
        print("Para apagar a demo: " + "; ".join(f"DROP SCHEMA {s} CASCADE" for s in cfg["demo_schemas"]))


def main() -> None:
    ap = argparse.ArgumentParser(description="Instala o Ontology Workbench num workspace Databricks.")
    ap.add_argument("--profile", required=True, help="perfil do Databricks CLI apontando para o workspace")
    ap.add_argument("--warehouse", default="", help="ID do SQL warehouse (sem ele, o instalador lista e pergunta)")
    ap.add_argument("--llm", default=LLM_PADRAO, help=f"endpoint de Foundation Model (padrão {LLM_PADRAO})")
    ap.add_argument("--app-name", default="ontology-workbench", help="nome do Databricks App, de 2 a 30 caracteres (padrão ontology-workbench); use o mesmo no --remover")
    ap.add_argument("--schemas", default="",
                    help="schemas sugeridos na tela, separados por vírgula (catalogo.schema ou catalogo.*)")
    ap.add_argument("--space", default="", help="ID do Genie Agent sugerido na aba Validar")
    ap.add_argument("--lakebase", action="store_true",
                    help="cria um projeto Lakebase (escala a zero) para guardar os scans e as validações")
    ap.add_argument("--lakebase-project", default="ontology-workbench", help="nome do projeto Lakebase")
    ap.add_argument("--grupo", action="append", default=[],
                    help="grupo que recebe CAN_USE no app (pode repetir)")
    ap.add_argument("--trace-table", default="",
                    help="tabela de traces do Unity Gateway para o check L5.5 (vazio = procurar unity_gateway_otel_spans)")
    ap.add_argument("--demo", action="store_true",
                    help="cria a Bela Raiz Cosméticos (fictícia) e um Genie Agent de demo pobre em contexto")
    ap.add_argument("--catalog", default="", help="catálogo da demo, com CREATE SCHEMA (obrigatório com --demo)")
    ap.add_argument("--prefix", default="ontology_wb", help="prefixo dos três schemas da demo")
    ap.add_argument("--sim", "-y", action="store_true", help="não pergunta nada: usa os padrões")
    ap.add_argument("--remover", action="store_true", help="apaga o que o instalador criou")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)

    print("Ontology Workbench · instalador")
    checar_cli()
    w = WorkspaceClient(profile=a.profile)
    try:
        me = w.current_user.me().user_name
    except Exception as e:  # noqa: BLE001
        sys.exit(f"O perfil {a.profile} não está autenticado ({e}).\n"
                 f"Rode: databricks auth login -p {a.profile} --host https://<seu-workspace>")
    print(f"Workspace: {w.config.host} · você: {me}")

    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,29}", a.app_name):
        ap.error(f"--app-name '{a.app_name}' tem {len(a.app_name)} caracteres; use de 2 a 30, só minúsculas, "
                 "números e hífen")
    if a.remover:
        remover(a)
        return
    if a.demo and not a.catalog:
        ap.error("--demo precisa de --catalog <catalogo>")
    est = arquivo_estado(a.profile, a.app_name)
    anterior = json.loads(est.read_text()) if est.exists() else {}

    titulo("Warehouse e modelo de linguagem")
    wh = escolher_warehouse(a, w)
    llm = escolher_llm(w, a.llm)
    print(f"   Warehouse {wh} · LLM {llm}")

    cfg = {"app_name": a.app_name, "warehouse_id": wh, "llm_endpoint": llm,
           "alvo": "com-lakebase" if a.lakebase else "padrao", "lakebase_project": a.lakebase_project,
           "demo_schemas": anterior.get("demo_schemas", [])}
    if anterior and anterior.get("alvo") != cfg["alvo"]:
        sys.exit(f"Esta instalação foi feita {'com' if anterior['alvo'] == 'com-lakebase' else 'sem'} Lakebase. "
                 "Rode com a mesma opção, ou --remover antes de trocar.")
    checar_app_existente(a, w, a.app_name, anterior.get("app_name") == a.app_name)

    schemas, space = a.schemas, a.space
    if a.demo:
        titulo("Demo: Bela Raiz Cosméticos (fictícia)")
        demo = [f"{a.catalog}.{a.prefix}_{x}" for x in ("bronze", "prata", "ouro")]
        print(f"   Recria do zero {', '.join(demo)} (DROP SCHEMA ... CASCADE) e libera o bronze para "
              "`account users`, que é uma das falhas plantadas.")
        if not confirmar(a, "Continuar?"):
            sys.exit(1)
        SETUP.create_demo(w, wh, a.catalog, a.prefix)
        space = space or SETUP.demo_space(w, wh, a.catalog, a.prefix)
        schemas = schemas or ",".join(demo)
        cfg["demo_schemas"] = demo
    else:
        titulo("Demo: pulada (use --demo --catalog <catalogo> para criar a empresa fictícia)")

    titulo("app/app.yaml")
    lakebase_ep = f"projects/{a.lakebase_project}/branches/production/endpoints/primary" if a.lakebase else ""
    SETUP.write_app_yaml(wh, schemas, space, llm, a.trace_table, lakebase_ep)

    titulo("Deploy do bundle" + (" (app e projeto Lakebase)" if a.lakebase else " (app)"))
    cli(a, "bundle", "deploy", "-t", cfg["alvo"], *bundle_vars(cfg))
    est.write_text(json.dumps(cfg, indent=2))

    titulo("Subindo o app (na primeira vez leva de 3 a 5 minutos)")
    cli(a, "bundle", "run", "ontology_workbench", "-t", cfg["alvo"], *bundle_vars(cfg))

    if a.grupo:
        titulo("Acesso ao app")
        w.apps.update_permissions(a.app_name, access_control_list=[
            AppAccessControlRequest(group_name=g, permission_level=AppPermissionLevel.CAN_USE) for g in a.grupo])
        print(f"   CAN_USE para {', '.join(a.grupo)}")

    titulo("Seu acesso às system tables")
    sem = checar_acesso(w, wh)
    for t in SYSTEM_TABLES:
        print(f"   {'sem acesso' if t in sem else 'ok        '}  {t}")
    if sem:
        print("   Os checks que dependem dessas tabelas aparecem como 'sem acesso' e ficam fora da nota. Um admin "
              "concede com GRANT USE SCHEMA e SELECT nos schemas system.access e system.query.")

    url = w.apps.get(a.app_name).url
    print(f"""
Pronto. Abra {url}
  · O scan e as correções rodam com a identidade de quem abre o app: cada pessoa vê o que ela enxerga.
    Na primeira vez, o navegador pede para autorizar o app a agir em seu nome.
  · Validar no Genie One: quem usa precisa do Genie One ligado no workspace e de EXECUTE em
    system.ai.genie_one_mcp.
  · Domains e Pages (checks L2.5 e L2.6): só com MANAGE DISCOVER para o service principal do app,
    concedida por um admin da conta no Discover. Sem ela, os dois itens vão para o checklist manual.
  · Histórico de scans: {"ligado, no projeto Lakebase " + a.lakebase_project if a.lakebase else "desligado (rode com --lakebase para guardar os scans)"}.
  · Projetos de avaliação: {"no projeto Lakebase" if a.lakebase else "num arquivo dentro do app, que se perde quando o app reinicia (use --lakebase para guardar)"}.
  · Aba Caminhos, canal "Passo a passo": usa a API de chat do Genie One, que não é documentada; a medida oficial é a do MCP.
  · Para atualizar: git checkout app/app.yaml && git pull, e rode o mesmo comando (o instalador grava o app.yaml de novo).
  · Para apagar: python3 instalar.py --profile {a.profile}{"" if a.app_name == "ontology-workbench" else " --app-name " + a.app_name} --remover""")


if __name__ == "__main__":
    main()
