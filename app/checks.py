"""
Scan do ambiente contra as 6 camadas do guia "Operationalizing Genie Ontology in Your
Data Stack" (Databricks, set/2026).

Fluxo: coleta (consultas em paralelo em system tables e APIs) -> checks (Python puro
sobre o que foi coletado) -> nota por camada e nota geral.

Cada check devolve status ok | parcial | falha | sem_acesso | manual, uma nota de 0 a 1,
a evidencia (objetos que puxam a nota pra baixo) e, quando existe, o tipo de correcao
que a aba "Corrigir" sabe gerar.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import time
from collections import defaultdict
from typing import Any, Callable

import yaml

from core import Ctx, DatabricksError, ident, q

# ------------------------------------------------------------------ heuristicas

CURATED_RE = re.compile(
    r"(^|_)(gold|ouro|curated|curado|curada|refined|mart|marts|semantic|semantico|semantica|"
    r"consumo|presentation|apresentacao|serving|analytics|bi)($|_)", re.I)
RAW_RE = re.compile(
    r"(^|_)(bronze|raw|bruto|bruta|landing|stg|staging|silver|prata|ingest|ingestao|"
    r"tmp|temp|sandbox|lab|dev|teste|test)($|_)", re.I)
SENSITIVE_RE = re.compile(
    r"(^|_)(cpf|cnpj|rg|email|e_mail|telefone|celular|phone|fone|whatsapp|endereco|address|"
    r"logradouro|cep|zipcode|nascimento|birth|birthdate|dt_nasc|cartao|card_number|pan|"
    r"salario|salary|renda|passaporte|passport|ssn|ip_address|pis|nit|cns)($|_)", re.I)
KEY_RE = re.compile(r"^(id_.+|.+_id|cod_.+|.+_cod|cd_.+|.+_key|.+_sk)$", re.I)
FACT_RE = re.compile(r"^(fato|fact|fct|ft|f)_", re.I)
DIM_RE = re.compile(r"^(dim|dimensao|dm|d)_", re.I)
BROAD_PRINCIPALS = {"account users", "users", "all users", "all account users"}
BASE_TYPES = {"MANAGED", "EXTERNAL", "MANAGED_SHALLOW_CLONE", "EXTERNAL_SHALLOW_CLONE"}
CONSUMPTION_ENTITIES = {"DASHBOARD_V3", "DBSQL_QUERY", "NOTEBOOK", "GENIE", "DASHBOARD", None, ""}

CERT_TAG = "system.certification_status"
CERT_KEYS = (CERT_TAG, "certification_status")
# Ações do audit (service_name = 'aibiGenie'). As do modo Agent contam como pergunta. O Genie de um
# dashboard só traz o space_id em response.result; a lixeira aparece sobretudo como genieTrashSpace.
FEEDBACK_ACTIONS = ("updateConversationMessageFeedback", "genieSendMessageFeedback", "createConversationMessageComment")
EVAL_ACTIONS = ("genieCreateEvalRun", "createEvaluationRun")
QUESTION_ACTIONS = ("genieStartConversationMessage", "genieCreateConversationMessage", "createConversationMessage",
                    "genieCreateAgenticResponse", "createAgenticResponse")
DASH_ACTIONS = ("getDashboardGenie", "updateDashboardGenie")
TRASH_ACTIONS = ("trashSpace", "genieTrashSpace")
# Um Genie Agent aceita até 30 fontes (tabelas, views e Metric Views).
SPACE_SOURCE_LIMIT = 30
# Tabela de traces unificada do Unity Gateway (catalogo.schema.tabela_otel_spans). Vazio = procurar
# pelo nome padrão unity_gateway_otel_spans entre as tabelas que quem roda o scan enxerga.
TRACE_TABLE = os.environ.get("GENIE_TRACE_TABLE", "").strip()
# Cliente OAuth do app (Databricks Apps): os traces das validações feitas por ele não são uso real.
APP_CLIENT_ID = os.environ.get("APP_OAUTH_CLIENT_ID", "").strip().lower()
# Canal e cliente de cada resposta do Genie One, pelos atributos do span raiz na tabela de traces.
CHANNELS = {"webapp": "Interface (Genie One)", "managed_mcp_server": "MCP", "managed_mcp_server_app": "MCP (app)",
            "public_api": "API", "databricks_cli": "CLI", "redash_v2": "Alerta/agendamento", "databricks_mobile": "Celular",
            "desktop": "Desktop", "teams": "Teams", "slack": "Slack", "excel": "Excel"}
CLIENTS = (("claude.ai", "Claude"), ("claude-code", "Claude Code"), ("chatgpt.com", "ChatGPT/Codex"),
           ("cursor", "Cursor"), ("databricks-cli", "Databricks CLI"), ("databricks-teams-app", "Teams"),
           ("genieone", "Genie One"), ("/alerts", "Alerta"), ("custom-app-integrations", "App OAuth próprio"))


def channel_label(ch: str | None) -> str:
    return CHANNELS.get((ch or "").strip(), ch or "sem canal")


def client_label(actor: str | None) -> str:
    a = (actor or "").lower()
    if not a:
        return "direto"
    return next((lbl for key, lbl in CLIENTS if key in a), "outro cliente")


LAYERS = [
    (0, "Fundação de dados", "Gold modelado por processo de negócio, fatos e dimensões, uma identidade por entidade."),
    (1, "Metadados", "Descrições de tabela, comentários de coluna e tags de classificação no Unity Catalog."),
    (2, "Camada semântica", "PK/FK declaradas, Metric Views para os KPIs críticos, sinônimos, Domains e Pages."),
    (3, "Ativos ricos em contexto", "Dashboards, queries e Genie Agents bem usados e documentados; certificar e depreciar."),
    (4, "Governança", "Acesso por grupos, máscara e filtro de linha, ABAC por tag e AI Gateway."),
    (5, "Avaliação e melhoria", "Perguntas de validação, benchmarks, feedback, donos e controle de deriva."),
]

# Itens do guia que nao tem API publica para verificar. A pessoa responde na tela. Domains e Pages
# só aparecem aqui quando a API do Discover não respondeu; senão viram os checks L2.5 e L2.6.
MANUAL_ITEMS = [
    {"id": "M0.1", "layer": 0, "title": "Entidades conciliadas em golden records",
     "practice": "A mesma entidade (cliente, consultora, produto) tem um único ID entre os sistemas de origem."},
    {"id": "M2.1", "layer": 2, "title": "Domains e sub-domains do Unity Catalog",
     "practice": "Os ativos do domínio piloto estão agrupados num Domain, para o Genie focar a busca."},
    {"id": "M2.2", "layer": 2, "title": "Pages com os termos de negócio",
     "practice": "Cada termo crítico tem uma Page revisada pelo dono, apontando os ativos autoritativos."},
    {"id": "M5.1", "layer": 5, "title": "Conjunto de perguntas com gabarito",
     "practice": "O time tem perguntas de negócio com resposta esperada, fonte autoritativa e critério de aceite, testadas no Genie One."},
    {"id": "M5.2", "layer": 5, "title": "Cadência de revisão por domínio",
     "practice": "Cada domínio crítico tem dono e ritual de revisão de definições, Metric Views e instruções."},
]

# O que a Unity Ontology perde quando o check falha. Vai para a tela e para o prompt da Análise com IA.
IMPACT = {
    "L0.1": "Com a camada bruta no caminho, a Unity Ontology aprende com tabelas que ninguém garante e pode responder "
            "com números que não batem com o gold.",
    "L0.2": "Sem fatos e dimensões claros, a Unity Ontology erra o grão e soma o que não devia nas perguntas que "
            "cruzam tabelas.",
    "L0.3": "Com a mesma entidade em tipos diferentes, os joins falham ou duplicam linhas e a contagem de clientes "
            "ou consultoras sai errada.",
    "L0.4": "Tabela larga sem grão descrito obriga a Unity Ontology a adivinhar o que cada linha representa.",
    "L1.1": "Sem descrição, a Unity Ontology escolhe a tabela pelo nome e erra quando dois nomes se parecem.",
    "L1.2": "Sem comentário nas colunas, a Unity Ontology não sabe a unidade, a moeda nem o significado de cada campo.",
    "L1.3": "Sem tags, a Unity Ontology não agrupa os ativos por domínio nem sabe quem responde por eles.",
    "L1.4": "Dado pessoal sem tag fica fora das políticas de acesso e pode aparecer numa resposta para quem não devia ver.",
    "L1.5": "Com tags livres, cada time escreve de um jeito e a classificação deixa de ser um sinal confiável.",
    "L2.1": "Sem PK, a Unity Ontology não sabe qual coluna identifica cada entidade e pode duplicar linhas nos joins.",
    "L2.2": "Sem FK, a Unity Ontology adivinha como as tabelas se ligam e erra perguntas que cruzam fato e dimensão.",
    "L2.3": "Sem Metric View, cada pergunta recalcula o KPI do seu jeito e duas pessoas recebem números diferentes.",
    "L2.4": "Sem comentários e sinônimos nas medidas, “vendas” cai na medida errada ou não encontra a certa.",
    "L2.5": "Fora de um Domain, os ativos não aparecem quando a Unity Ontology busca pelo assunto do negócio.",
    "L2.6": "Sem Pages, os termos do negócio ficam sem definição oficial e a Unity Ontology usa o que inferiu sozinha.",
    "L3.1": "Com pouco uso sobre o gold, a Unity Ontology tem poucos exemplos reais de como o negócio pergunta.",
    "L3.2": "Genie Agent sem instruções e exemplos dá à Unity Ontology pouco contexto validado para extrair.",
    "L3.3": "Sem certificação, num conflito entre duas fontes a Unity Ontology não sabe qual prevalece.",
    "L3.4": "Tabela parada e sem selo de depreciação continua elegível como fonte de resposta.",
    "L3.5": "Sem monitoramento, um atraso ou buraco na carga vira resposta errada antes de alguém perceber.",
    "L3.6": "Agente com fontes demais mistura assuntos e responde pior; no limite, uma tabela nova nem cabe.",
    "L3.7": "Com a Metric View e a tabela de origem no mesmo agente, o KPI tem duas fontes e pode sair diferente "
            "conforme a pergunta.",
    "L4.1": "Acesso por pessoa não escala: quem entra ou sai do time muda o que o Genie enxerga sem ninguém perceber.",
    "L4.2": "Se todos leem a bronze e a silver, o Genie One pode responder com elas, porque usa tudo o que quem "
            "pergunta enxerga.",
    "L4.3": "Dado sensível sem máscara pode aparecer numa resposta do Genie para quem não devia ver.",
    "L4.4": "Sem ABAC, a proteção é tabela a tabela e uma coluna nova com dado pessoal já nasce exposta.",
    "L4.5": "Sem AI Gateway, não há limite nem registro do uso de modelos pelos agentes.",
    "L5.1": "Sem benchmarks, uma mudança nos dados ou nas instruções quebra respostas sem ninguém perceber.",
    "L5.2": "Sem feedback e reavaliação, os erros que os usuários veem não chegam a quem cuida do agente.",
    "L5.3": "Dono individual some quando a pessoa muda de time, e as definições ficam sem quem responda por elas.",
    "L5.4": "Agente ou Metric View apontando para fonte bruta, depreciada ou inexistente leva o Genie à fonte errada.",
    "L5.5": "Se as respostas reais saem da camada bruta, o gabarito pode passar e o usuário continuar recebendo "
            "outro número.",
}


# ------------------------------------------------------------------ escopo

class Scope:
    """Schemas do domínio avaliado + classificação curado/bruto de cada um.

    Aceita catalogo.schema ou catalogo.* (todos os schemas do catálogo que quem roda o scan vê).
    O catalogo.* só vira lista de schemas em expand(), que precisa do Ctx.
    """

    def __init__(self, schemas: list[str], overrides: dict[str, str] | None = None):
        pairs, wild = [], []
        for s in schemas:
            s = s.strip().replace("`", "")
            if not re.match(r"^[\w\-]+\.([\w\-]+|\*)$", s):
                raise ValueError(f"Use catalogo.schema ou catalogo.*: {s!r}")
            c, sc = s.split(".")
            if sc == "*":
                wild.append(c)
            else:
                pairs.append((c, sc))
        if not pairs and not wild:
            raise ValueError("Informe ao menos um schema.")
        self.wild = sorted(set(wild))
        self.overrides = overrides or {}
        self._set_pairs(pairs)

    def _set_pairs(self, pairs: list[tuple[str, str]]) -> None:
        self.pairs = sorted(set(pairs))
        self.catalogs = sorted({c for c, _ in self.pairs} | set(self.wild))
        self.kind = {f"{c}.{sc}": self._classify(c, sc) for c, sc in self.pairs}

    def _classify(self, c: str, sc: str) -> str:
        key = f"{c}.{sc}"
        if self.overrides.get(key) in ("curado", "bruto"):
            return self.overrides[key]
        if RAW_RE.search(sc):
            return "bruto"
        return "curado"

    def expand(self, ctx: Ctx) -> None:
        if not self.wild:
            return
        cats = ", ".join(f"'{q(c)}'" for c in self.wild)
        rows = ctx.sql(f"""SELECT catalog_name, schema_name FROM system.information_schema.schemata
                           WHERE catalog_name IN ({cats}) AND schema_name <> 'information_schema'""")
        found = {(r["catalog_name"], r["schema_name"]) for r in rows}
        empty = [c for c in self.wild if not any(fc == c for fc, _ in found)]
        if empty:
            raise ValueError(f"Nenhum schema visível em {', '.join(empty)}: o catálogo não existe "
                             "ou você não tem USE CATALOG nele.")
        self._set_pairs(self.pairs + sorted(found))

    def where(self, cat: str, sch: str) -> str:
        cats = ", ".join(f"'{q(c)}'" for c in self.catalogs)
        conds = []
        explicit = [f"'{q(c)}.{q(s)}'" for c, s in self.pairs if c not in self.wild]
        if explicit:
            conds.append(f"concat({cat}, '.', {sch}) IN ({', '.join(explicit)})")
        if self.wild:
            wild = ", ".join(f"'{q(c)}'" for c in self.wild)
            conds.append(f"{cat} IN ({wild})")
        return f"({cat} IN ({cats}) AND ({' OR '.join(conds)}) AND {sch} <> 'information_schema')"

    def schema_kind(self, cat: str, sch: str) -> str:
        return self.kind.get(f"{cat}.{sch}", "curado")


# ------------------------------------------------------------------ coleta

def _collect(ctx: Ctx, scope: Scope, extra_spaces: list[str]) -> dict[str, Any]:
    w_t = scope.where("table_catalog", "table_schema")
    w_n = scope.where("catalog_name", "schema_name")
    cats = ", ".join(f"'{q(c)}'" for c in scope.catalogs)
    like_any = " OR ".join(
        [f"lower(statement_text) LIKE '%{q(c.lower())}.{q(s.lower())}.%' OR "
         f"lower(statement_text) LIKE '%`{q(c.lower())}`.`{q(s.lower())}`.%'"
         for c, s in scope.pairs if c not in scope.wild]
        + [f"lower(statement_text) LIKE '%{q(c.lower())}.%' OR lower(statement_text) LIKE '%`{q(c.lower())}`.%'"
           for c in scope.wild]
    )
    wid = _workspace_id(ctx)
    in_ws = f"AND workspace_id = {wid}" if wid else ""

    queries: dict[str, str] = {
        "tables": f"""SELECT table_catalog, table_schema, table_name, table_type, comment, table_owner,
                       CAST(created AS STRING) created, CAST(last_altered AS STRING) last_altered
                     FROM system.information_schema.tables WHERE {w_t}""",
        "columns": f"""SELECT table_catalog, table_schema, table_name, column_name, data_type, comment,
                        ordinal_position, is_nullable
                      FROM system.information_schema.columns WHERE {w_t}""",
        "table_tags": f"SELECT catalog_name, schema_name, table_name, tag_name, tag_value FROM system.information_schema.table_tags WHERE {w_n}",
        # Certificação e Domain herdam do schema e do catálogo; vale a atribuição mais específica.
        "schema_tags": f"SELECT catalog_name, schema_name, tag_name, tag_value FROM system.information_schema.schema_tags WHERE {w_n}",
        "catalog_tags": f"""SELECT catalog_name, tag_name, tag_value FROM system.information_schema.catalog_tags
                           WHERE catalog_name IN ({cats})""",
        "column_tags": f"""SELECT catalog_name, schema_name, table_name, column_name, tag_name, tag_value
                          FROM system.information_schema.column_tags WHERE {w_n}""",
        "constraints": f"""SELECT tc.table_catalog, tc.table_schema, tc.table_name, tc.constraint_name,
                            tc.constraint_type, k.column_name, k.ordinal_position,
                            r.unique_constraint_catalog, r.unique_constraint_schema, r.unique_constraint_name
                          FROM system.information_schema.table_constraints tc
                          LEFT JOIN system.information_schema.key_column_usage k
                            ON k.constraint_catalog = tc.constraint_catalog AND k.constraint_schema = tc.constraint_schema
                           AND k.constraint_name = tc.constraint_name
                          LEFT JOIN system.information_schema.referential_constraints r
                            ON r.constraint_catalog = tc.constraint_catalog AND r.constraint_schema = tc.constraint_schema
                           AND r.constraint_name = tc.constraint_name
                          WHERE {scope.where('tc.table_catalog', 'tc.table_schema')}""",
        "pk_all": f"""SELECT tc.table_catalog, tc.table_schema, tc.table_name, tc.constraint_name
                     FROM system.information_schema.table_constraints tc
                     WHERE tc.table_catalog IN ({cats}) AND tc.constraint_type = 'PRIMARY KEY'""",
        "table_privs": f"""SELECT grantee, table_catalog, table_schema, table_name, privilege_type, inherited_from
                          FROM system.information_schema.table_privileges WHERE {w_t}""",
        "schema_privs": f"""SELECT grantee, catalog_name, schema_name, privilege_type, inherited_from
                           FROM system.information_schema.schema_privileges WHERE {w_n}""",
        "catalog_privs": f"""SELECT grantee, catalog_name, privilege_type
                            FROM system.information_schema.catalog_privileges WHERE catalog_name IN ({cats})""",
        "masks": f"SELECT table_catalog, table_schema, table_name, column_name, mask_name FROM system.information_schema.column_masks WHERE {w_t}",
        "row_filters": f"SELECT table_catalog, table_schema, table_name, filter_name FROM system.information_schema.row_filters WHERE {w_t}",
        "abac": f"""SELECT policy_name, policy_type, catalog_name, schema_name, securable_name, on_securable_type,
                     to_json(governed_tags) governed_tags
                   FROM system.information_schema.abac_policy_definitions WHERE catalog_name IN ({cats})""",
        "lineage": f"""SELECT source_table_catalog cat, source_table_schema sch, source_table_name tab, entity_type,
                        count(DISTINCT CASE WHEN entity_id IS NULL THEN concat('u:', created_by) ELSE entity_id END) n_entities,
                        CAST(max(event_date) AS STRING) last_read
                      FROM system.access.table_lineage
                      WHERE event_date >= current_date() - INTERVAL 90 DAYS
                        AND {scope.where('source_table_catalog', 'source_table_schema')}
                      GROUP BY ALL""",
        "genie_queries": f"""SELECT query_source.genie_space_id space_id, count(*) n,
                              collect_set(substr(statement_text, 1, 4000)) stmts
                            FROM system.query.history
                            WHERE start_time >= current_date() - INTERVAL 14 DAYS
                              AND query_source.genie_space_id IS NOT NULL AND ({like_any})
                            GROUP BY 1 ORDER BY n DESC LIMIT 50""",
        # Sem filtro de space: roda em paralelo com genie_queries e o filtro acontece em Python.
        # Nomes de acao explicitos: LIKE sobre o audit levava minutos. O audit é da conta inteira;
        # o filtro pelo workspace (onde os Genie Agents lidos ficam) deixa a consulta 3x mais rápida.
        "genie_audit": f"""SELECT request_params['space_id'] space_id,
                  count_if(action_name IN ({_in(FEEDBACK_ACTIONS)})) feedback,
                  count_if(action_name IN ({_in(EVAL_ACTIONS)})) eval_runs,
                  count_if(action_name IN ({_in(QUESTION_ACTIONS)})) questions
                FROM system.access.audit
                WHERE event_date >= current_date() - INTERVAL 14 DAYS AND service_name = 'aibiGenie' {in_ws}
                  AND action_name IN ({_in(FEEDBACK_ACTIONS + EVAL_ACTIONS + QUESTION_ACTIONS)})
                GROUP BY 1""",
        # Genie embutido em dashboard e spaces na lixeira. Fica separada porque lê o response.result,
        # que é pesado; aqui ele só é lido nas linhas dessas ações. 14 dias, a mesma janela do
        # query.history que escolhe os Genie Agents: space na lixeira há mais tempo não aparece lá.
        "genie_hidden": f"""SELECT space_id, count_if(kind = 'dash') dash, count_if(kind = 'trash') trash
                FROM (
                  SELECT CASE WHEN action_name IN ({_in(DASH_ACTIONS)})
                              THEN coalesce(get_json_object(response.result, '$.space_id'),
                                            get_json_object(response.result, '$.genie_space_id'))
                              ELSE request_params['space_id'] END space_id,
                         CASE WHEN action_name IN ({_in(DASH_ACTIONS)}) THEN 'dash' ELSE 'trash' END kind
                  FROM system.access.audit
                  WHERE event_date >= current_date() - INTERVAL 14 DAYS AND service_name = 'aibiGenie' {in_ws}
                    AND action_name IN ({_in(DASH_ACTIONS + TRASH_ACTIONS)})
                ) WHERE space_id IS NOT NULL AND space_id <> ''
                GROUP BY 1""",
        "dq": f"""SELECT DISTINCT catalog_name, schema_name, table_name FROM system.data_quality_monitoring.table_results
                 WHERE event_time >= current_date() - INTERVAL 30 DAYS AND {w_n}""",
    }

    data: dict[str, Any] = {}
    errors: dict[str, str] = {}

    def run(name: str, sql: str):
        t0 = time.time()
        try:
            return name, ctx.sql(sql), None, time.time() - t0
        except DatabricksError as e:
            return name, None, e.message, time.time() - t0

    timings = {}

    def keep(res: tuple) -> None:
        name, rows, err, dt = res
        timings[name] = round(dt, 1)
        if err:
            errors[name] = err
            data[name] = None
        else:
            data[name] = rows

    # Domains e Pages só entram nos checks: seguem rodando durante a segunda fase. A lista de Pages
    # é da conta inteira e pode levar quase um minuto numa conta grande.
    discover = cf.ThreadPoolExecutor(max_workers=2)
    f_disc = [discover.submit(_discover, ctx, "domains", DOMAINS_PATHS, "domains"),
              discover.submit(_discover, ctx, "pages", PAGES_PATHS, "pages", 200)]
    with cf.ThreadPoolExecutor(max_workers=14) as pool:
        futs = [pool.submit(run, n, s) for n, s in queries.items()]
        futs.append(pool.submit(lambda: _serving(ctx)))
        futs.append(pool.submit(lambda: _tag_policies(ctx)))
        for f in cf.as_completed(futs):
            keep(f.result())

    # Genie Agents: os que consultaram o escopo nos ultimos 14 dias + os informados na tela.
    space_ids, data["genie_excluded"] = _pick_spaces(data.get("genie_queries") or [], data.get("genie_hidden") or [],
                                                     extra_spaces)

    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        f_sp = pool.submit(_fetch_spaces, ctx, space_ids)
        f_mv = pool.submit(_fetch_metric_views, ctx, data.get("tables") or [])
        f_tr = pool.submit(_genie_one_turns, ctx, scope, space_ids)
        name, rows, err, dt, data["genie_one_table"] = f_tr.result()
        timings[name] = round(dt, 1)
        data[name] = rows
        if err:
            errors[name] = err
        data["space_ids"] = space_ids
        data["spaces"], errors_sp = f_sp.result()
        if errors_sp:
            errors["spaces"] = errors_sp
        wanted = set(space_ids)
        if data.get("genie_audit") is not None:
            data["genie_audit"] = [r for r in data["genie_audit"] if r["space_id"] in wanted]
        data["metric_views"] = f_mv.result()
    for f in f_disc:
        keep(f.result())
    discover.shutdown()
    data["_errors"] = errors
    data["_timings"] = timings
    return data


def _tag_policies(ctx: Ctx):
    t0 = time.time()
    try:
        out, token = {}, None
        for _ in range(10):
            page = ctx.api("GET", "/api/2.1/tag-policies",
                           params={"page_size": 1000, **({"page_token": token} if token else {})})
            for p in page.get("tag_policies") or []:
                out[p["tag_key"]] = [v.get("name") for v in p.get("values") or []]
            token = page.get("next_page_token")
            if not token:
                break
        return "tag_policies", out, None, time.time() - t0
    except DatabricksError as e:
        return "tag_policies", None, e.message, time.time() - t0


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{q(v)}'" for v in values)


_workspace: dict[str, str] = {}


def _workspace_id(ctx: Ctx) -> str:
    """ID do workspace do app. Vazio se não der para descobrir; aí o audit roda sem esse filtro."""
    wid = os.getenv("DATABRICKS_WORKSPACE_ID", "").strip()
    if wid.isdigit():
        return wid
    if "id" not in _workspace:
        try:
            wid = str(ctx.api("GET", "/api/2.1/unity-catalog/current-metastore-assignment").get("workspace_id") or "")
        except DatabricksError:
            return ""
        if not wid.isdigit():
            return ""
        _workspace["id"] = wid
    return _workspace["id"]


def _pick_spaces(genie_queries: list[dict], hidden: list[dict], extra: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Genie Agents a avaliar: os que consultaram o escopo, sem os de dashboard e os da lixeira, e os informados na tela."""
    dash = {r["space_id"] for r in hidden if int(r.get("dash") or 0)}
    trash = {r["space_id"] for r in hidden if int(r.get("trash") or 0)}
    ids: list[str] = []
    excluded: dict[str, list[str]] = {"dashboard": [], "lixeira": []}
    for r in genie_queries:
        sid = r["space_id"]
        if sid in trash:
            excluded["lixeira"].append(sid)
        elif sid in dash:
            excluded["dashboard"].append(sid)
        elif sid not in ids:
            ids.append(sid)
    for s in extra:
        s = (s or "").strip()
        if s and s not in ids:
            ids.append(s)
    return [s for s in ids if re.match(r"^[0-9a-f]{32}$", s)][:25], excluded


# Domains (Public Preview) e Pages do Discover. Listar sem filtro exige MANAGE DISCOVER; sem ela, a chamada cai
# para o service principal do app. A lista de Pages é da conta inteira e o filtro por Domain da API
# percorre a lista do mesmo jeito, então ela é lida uma vez, em paralelo com o audit (o mais lento).
DOMAINS_PATHS = ("/api/2.0/domains", "/api/discover/v1/domains")
PAGES_PATHS = ("/api/2.0/knowledge/pages",)


def _discover(ctx: Ctx, name: str, paths: tuple[str, ...], key: str, max_pages: int = 50):
    """Lista completa de uma API paginada do Discover. O erro começa pelo status HTTP, que o check usa."""
    t0 = time.time()
    err = None
    for path in paths:
        try:
            out, token, seen = [], None, set()
            for _ in range(max_pages):
                page = ctx.api("GET", path, params={"page_size": 100, **({"page_token": token} if token else {})})
                out += page.get(key) or []
                token = page.get("next_page_token")
                if not token:
                    return name, out, None, time.time() - t0
                if token in seen:
                    break
                seen.add(token)
            # Lista incompleta não vira contagem parcial.
            return name, None, f"206 Lista incompleta em {path} (mais de {max_pages} páginas).", time.time() - t0
        except DatabricksError as e:
            err = f"{e.status} {e.message}"
            if e.status != 404:
                break
    return name, None, err, time.time() - t0


def _http_status(err: str | None) -> int:
    m = re.match(r"^(\d{3})\b", err or "")
    return int(m.group(1)) if m else 0


def _trace_table(ctx: Ctx) -> tuple[str | None, str | None]:
    """Tabela de traces e a de feedback ao lado (mesmo nome com _otel_annotations)."""
    name = TRACE_TABLE
    if not name:
        rows = ctx.sql("""SELECT concat_ws('.', table_catalog, table_schema, table_name) n
                          FROM system.information_schema.tables
                          WHERE table_name = 'unity_gateway_otel_spans' ORDER BY created LIMIT 1""")
        name = rows[0]["n"] if rows else ""
    if not re.match(r"^[\w\-]+\.[\w\-]+\.[\w\-]+$", name or ""):
        return None, None
    ann = re.sub(r"_otel_spans$", "_otel_annotations", name)
    return name, (ann if ann != name else None)


def _genie_one_turns(ctx: Ctx, scope: Scope, space_ids: list[str]):
    """Respostas do Genie One em 14 dias que citaram ou consultaram o escopo, sem o texto da conversa."""
    t0 = time.time()
    try:
        table, ann = _trace_table(ctx)
        if not table:
            return ("genie_one_traces", None,
                    "Tabela de traces do Unity Gateway não encontrada. Configure GENIE_TRACE_TABLE no app.yaml "
                    "ou peça ao admin do metastore para ligar a tabela unificada e a preview Genie One Tracing.",
                    time.time() - t0, None)
        pats = ([f"{c.lower()}.{s.lower()}." for c, s in scope.pairs if c not in scope.wild]
                + [f"{c.lower()}." for c in scope.wild] + [s.lower() for s in space_ids])
        match = " OR ".join(f"cites LIKE '%{q(p)}%' OR calls LIKE '%{q(p)}%'" for p in pats)
        # A doc diz service_name = 'Genie One', mas parte dos workspaces grava os mesmos turnos como
        # 'data-rooms'; o turno do Genie One é identificado pelo span raiz invoke_agent GenieOne.
        base = f"""WITH sp AS (
              SELECT trace_id, time, name, attributes, status,
                     (parent_span_id IS NULL OR parent_span_id = '') is_root
              FROM {ident(*table.split('.'))}
              WHERE service_name IN ('Genie One', 'data-rooms') AND time >= current_timestamp() - INTERVAL 14 DAYS
                AND ((parent_span_id IS NULL OR parent_span_id = '')
                     OR name IN ('execute_tool execute_sql_query', 'execute_tool ask_genie_space'))
            ), s AS (
              SELECT trace_id, min(time) t,
                max(CASE WHEN is_root THEN attributes:workspace_id::string END) workspace_id,
                max(CASE WHEN is_root THEN status.code END) status_code,
                max(CASE WHEN is_root THEN attributes:['databricks.genie.channel']::string END) channel,
                max(CASE WHEN is_root THEN attributes:['databricks.actor.resource']::string END) actor,
                max(CASE WHEN is_root THEN attributes:['gen_ai.conversation.id']::string END) conv,
                lower(concat_ws(' ', collect_list(CASE WHEN is_root
                  THEN attributes:['databricks.genie.citations']::string END))) cites,
                lower(replace(concat_ws(' ', collect_list(CASE WHEN NOT is_root
                  THEN attributes:['gen_ai.tool.call.arguments']::string END)), '`', '')) calls
              FROM sp GROUP BY trace_id
              HAVING max(CASE WHEN is_root AND name = 'invoke_agent GenieOne' THEN 1 ELSE 0 END) = 1
            )"""
        tail = f"""FROM s {{join}} WHERE {match} ORDER BY s.t DESC LIMIT 500"""
        cols = """s.trace_id, s.workspace_id, s.status_code, s.channel, s.actor, s.conv, CAST(s.t AS STRING) t,
                  substr(s.cites, 1, 6000) cites, substr(s.calls, 1, 6000) calls"""
        fb = ""
        if ann:
            fb = f""", fb AS (
              SELECT trace_id, count_if(NOT up) downs, count_if(up) ups FROM (
                SELECT target_id trace_id, max_by(value::boolean, updated_at) up,
                       max_by(annotation_change_type, updated_at) chg
                FROM {ident(*ann.split('.'))} WHERE name = 'user_feedback' AND target_type = 'TRACE'
                GROUP BY annotation_id, target_id)
              WHERE chg <> 'delete' GROUP BY trace_id)"""
        try:
            if not ann:
                raise DatabricksError(404, "sem tabela de feedback")
            rows = ctx.sql(f"{base}{fb} SELECT {cols}, coalesce(fb.downs, 0) downs, coalesce(fb.ups, 0) ups "
                           + tail.format(join="LEFT JOIN fb ON fb.trace_id = s.trace_id"))
        except DatabricksError:
            rows = ctx.sql(f"{base} SELECT {cols}, NULL downs, NULL ups " + tail.format(join=""))
        return "genie_one_traces", rows, None, time.time() - t0, table
    except DatabricksError as e:
        return "genie_one_traces", None, e.message, time.time() - t0, None


def _serving(ctx: Ctx):
    t0 = time.time()
    try:
        eps = ctx.api("GET", "/api/2.0/serving-endpoints").get("endpoints", [])
        return "serving", eps, None, time.time() - t0
    except DatabricksError as e:
        return "serving", None, e.message, time.time() - t0


def _fetch_spaces(ctx: Ctx, space_ids: list[str]) -> tuple[list[dict], str | None]:
    out, errs = [], []

    def one(sid: str):
        try:
            sp = ctx.api("GET", f"/api/2.0/genie/spaces/{sid}", params={"include_serialized_space": "true"})
            ser = json.loads(sp.get("serialized_space") or "{}")
            return {"space_id": sid, "title": sp.get("title", sid), "description": sp.get("description") or "",
                    "serialized": ser}
        except (DatabricksError, ValueError) as e:
            errs.append(f"{sid}: {getattr(e, 'message', str(e))[:150]}")
            return None

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        for r in pool.map(one, space_ids):
            if r:
                out.append(r)
    return out, ("; ".join(errs) if errs else None)


def metric_view_yaml(ctx: Ctx, fq_name: str) -> str:
    """YAML completo da Metric View. O view_definition da Tables API omite display_name, synonyms e format."""
    rows = ctx.sql(f"SHOW CREATE TABLE {ident(*fq_name.split('.'))}")
    ddl = next(iter(rows[0].values())) if rows else ""
    m = re.search(r"\$\$(.*)\$\$", ddl or "", re.S)
    return (m.group(1) if m else "").strip()


def _fetch_metric_views(ctx: Ctx, tables: list[dict]) -> list[dict]:
    mvs = [t for t in tables if t["table_type"] == "METRIC_VIEW"][:40]

    def one(t: dict):
        fq = f"{t['table_catalog']}.{t['table_schema']}.{t['table_name']}"
        try:
            body = metric_view_yaml(ctx, fq)
            try:
                spec = yaml.safe_load(body) or {}
            except yaml.YAMLError:
                spec = {}
            return {"full_name": fq, "comment": t.get("comment") or spec.get("comment") or "", "spec": spec, "raw": body}
        except DatabricksError as e:
            return {"full_name": fq, "comment": t.get("comment") or "", "spec": {}, "raw": "", "error": e.message}

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, mvs))


# ------------------------------------------------------------------ utilitarios dos checks

def fq(cat, sch, tab) -> str:
    return f"{cat}.{sch}.{tab}"


def _status(score: float | None) -> str:
    if score is None:
        return "sem_acesso"
    if score >= 0.8:
        return "ok"
    if score >= 0.4:
        return "parcial"
    return "falha"


def _type_family(dt: str) -> str:
    dt = (dt or "").upper()
    if dt in ("INT", "INTEGER", "BIGINT", "LONG", "SMALLINT", "TINYINT", "SHORT", "BYTE"):
        return "INTEIRO"
    if dt.startswith("DECIMAL") or dt in ("DOUBLE", "FLOAT", "REAL"):
        return "NUMÉRICO"
    return dt


def _good_comment(text: str | None, name: str) -> bool:
    if not text:
        return False
    t = text.strip()
    if len(t) < 15:
        return False
    norm = re.sub(r"[^a-z0-9]", "", t.lower())
    return norm != re.sub(r"[^a-z0-9]", "", name.lower())


def _stem(table: str) -> str:
    return re.sub(r"^(dim|dimensao|dm|d|fato|fact|fct|ft|f|tb|tbl)_", "", table.lower())


def _space_tables(space: dict) -> list[str]:
    ds = (space.get("serialized") or {}).get("data_sources") or {}
    out = []
    for t in (ds.get("tables") or []) + (ds.get("metric_views") or []):
        ident = t.get("identifier") or ""
        if ident:
            out.append(ident.replace("`", "").lower())
    return out


def _mv_items(spec: dict) -> list[dict]:
    items = []
    for key in ("dimensions", "measures"):
        for it in spec.get(key) or []:
            if isinstance(it, dict):
                items.append(it)
    return items


def _joined(v: Any) -> str:
    """Texto do serialized_space: listas de pedaços (o formato do Genie) ou string."""
    if isinstance(v, list):
        return "".join(str(x) for x in v).strip()
    return str(v or "").strip()


def _benchmarks(spaces: list[dict], per_space: int = 10, total: int = 60) -> list[dict]:
    """Perguntas de benchmark dos Genie Agents com o SQL de referência, para usar como gabarito no Validar."""
    out = []
    for sp in spaces:
        qs = ((sp.get("serialized") or {}).get("benchmarks") or {}).get("questions") or []
        n = 0
        for it in qs:
            if not isinstance(it, dict):
                continue
            question = _joined(it.get("question"))
            sql = next((_joined(a.get("content")) for a in it.get("answer") or []
                        if isinstance(a, dict) and str(a.get("format") or "SQL").upper() == "SQL"), "")
            if question:
                out.append({"space_id": sp["space_id"], "title": sp["title"], "question": question, "sql": sql})
                n += 1
            if n >= per_space:
                break
    return out[:total]


# ------------------------------------------------------------------ checks

def run_scan(ctx: Ctx, schemas: list[str], overrides: dict[str, str] | None = None,
             extra_spaces: list[str] | None = None, app_conversations: set[str] | None = None) -> dict[str, Any]:
    t0 = time.time()
    scope = Scope(schemas, overrides)
    scope.expand(ctx)
    d = _collect(ctx, scope, extra_spaces or [])
    errors = d["_errors"]

    tables = [t for t in (d.get("tables") or []) if t["table_schema"] != "information_schema"]
    tmap = {fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower(): t for t in tables}
    curated = [t for t in tables if scope.schema_kind(t["table_catalog"], t["table_schema"]) == "curado"]
    raw = [t for t in tables if scope.schema_kind(t["table_catalog"], t["table_schema"]) == "bruto"]
    curated_base = [t for t in curated if t["table_type"] in BASE_TYPES]

    cols_by_table: dict[str, list[dict]] = defaultdict(list)
    for c in d.get("columns") or []:
        cols_by_table[fq(c["table_catalog"], c["table_schema"], c["table_name"]).lower()].append(c)

    ttags: dict[str, dict[str, str]] = defaultdict(dict)
    for r in d.get("table_tags") or []:
        ttags[fq(r["catalog_name"], r["schema_name"], r["table_name"]).lower()][r["tag_name"]] = r["tag_value"]
    stags: dict[str, dict[str, str]] = defaultdict(dict)
    for r in d.get("schema_tags") or []:
        stags[f"{r['catalog_name']}.{r['schema_name']}".lower()][r["tag_name"]] = r["tag_value"]
    cattags: dict[str, dict[str, str]] = defaultdict(dict)
    for r in d.get("catalog_tags") or []:
        cattags[r["catalog_name"].lower()][r["tag_name"]] = r["tag_value"]

    def cert_of(k: str) -> str:
        """Certificação efetiva: a da tabela; sem ela, a do schema; sem ela, a do catálogo."""
        cat, sch = k.split(".")[:2]
        for tags in (ttags.get(k, {}), stags.get(f"{cat}.{sch}", {}), cattags.get(cat, {})):
            for key in CERT_KEYS:
                if tags.get(key):
                    return str(tags[key]).strip().lower()
        return ""

    def cert_origin(k: str) -> str:
        cat, sch = k.split(".")[:2]
        if any(ttags.get(k, {}).get(x) for x in CERT_KEYS):
            return "tabela"
        return "schema" if any(stags.get(f"{cat}.{sch}", {}).get(x) for x in CERT_KEYS) else "catálogo"

    ctags: dict[str, dict[str, str]] = defaultdict(dict)
    for r in d.get("column_tags") or []:
        k = f"{fq(r['catalog_name'], r['schema_name'], r['table_name'])}.{r['column_name']}".lower()
        ctags[k][r["tag_name"]] = r["tag_value"]

    pk_cols: dict[str, list[str]] = defaultdict(list)
    fk_pairs: set[tuple[str, str]] = set()  # (tabela.coluna, tabela_ref)
    pk_name_to_table: dict[str, str] = {}
    for r in d.get("pk_all") or []:
        pk_name_to_table[f"{r['table_catalog']}.{r['table_schema']}.{r['constraint_name']}".lower()] = \
            fq(r["table_catalog"], r["table_schema"], r["table_name"]).lower()
    for r in d.get("constraints") or []:
        t = fq(r["table_catalog"], r["table_schema"], r["table_name"]).lower()
        if r["constraint_type"] == "PRIMARY KEY" and r["column_name"]:
            pk_cols[t].append(r["column_name"].lower())
        elif r["constraint_type"] == "FOREIGN KEY" and r["column_name"]:
            ref = pk_name_to_table.get(
                f"{r['unique_constraint_catalog']}.{r['unique_constraint_schema']}.{r['unique_constraint_name']}".lower(), "")
            fk_pairs.add((f"{t}.{r['column_name'].lower()}", ref))

    usage: dict[str, dict[str, Any]] = defaultdict(lambda: {"consumo": 0, "total": 0, "last_read": None, "tipos": set()})
    for r in d.get("lineage") or []:
        k = fq(r["cat"], r["sch"], r["tab"]).lower()
        n = int(r["n_entities"] or 0)
        u = usage[k]
        u["total"] += n
        if r["entity_type"] in CONSUMPTION_ENTITIES:
            u["consumo"] += n
        u["tipos"].add(r["entity_type"] or "SQL")
        if r["last_read"] and (u["last_read"] is None or r["last_read"] > u["last_read"]):
            u["last_read"] = r["last_read"]
    for r in d.get("genie_queries") or []:
        stmts = " ".join(r.get("stmts") or []).lower().replace("`", "")
        for k in tmap:
            if k in stmts:
                usage[k]["consumo"] += 1
                usage[k]["total"] += 1
                usage[k]["tipos"].add("GENIE")

    spaces = d.get("spaces") or []
    checks: list[dict[str, Any]] = []

    def add(cid: str, layer: int, title: str, practice: str, score: float | None, summary: str,
            evidence: list[dict] | None = None, fix: str | None = None, how: str = "",
            source: str | None = None, extra: dict[str, Any] | None = None):
        if source and d.get(source) is None and source in errors:
            m = re.search(r"SELECT on (?:Table|View) '([^']+)'", errors[source])
            score = None
            summary = (f"Sem SELECT em {m.group(1)} para quem rodou o scan; o check não entra na nota." if m
                       else f"Sem acesso para avaliar: {errors[source][:220]}")
            evidence = []
        checks.append({
            "id": cid, "layer": layer, "title": title, "practice": practice,
            "score": None if score is None else round(max(0.0, min(1.0, score)), 3),
            "status": _status(score), "summary": summary, "evidence": (evidence or [])[:300],
            "evidence_total": len(evidence or []), "fix": fix, "how": how, "impact": IMPACT.get(cid, ""),
            **(extra or {}),
        })

    # ---------------- Camada 0: fundação

    consumo_total = sum(usage[k]["consumo"] for k in tmap)
    consumo_raw = [(k, usage[k]) for k in tmap
                   if scope.schema_kind(*k.split(".")[:2]) == "bruto" and usage[k]["consumo"] > 0]
    if consumo_total:
        s = 1 - sum(u["consumo"] for _, u in consumo_raw) / consumo_total
        summ = (f"{len(consumo_raw)} tabela(s) de camada bruta/intermediária consumidas por dashboards, queries, "
                f"notebooks ou Genie nos últimos 90 dias." if consumo_raw else
                "Todo o consumo analítico do escopo está nas camadas curadas.")
    else:
        s = 1.0 if curated and raw == [] else (0.5 if curated else 0.0)
        summ = "Sem consumo registrado no lineage. Nota baseada só na existência de schemas curados."
    add("L0.1", 0, "Agentes consomem a camada curada, não a bruta",
        "Modelar um gold durável e expor ao agente uma superfície deliberada, não um depósito de dados.",
        s, summ,
        [{"objeto": k, "detalhe": f"{u['consumo']} consumidor(es): {', '.join(sorted(map(str, u['tipos'])))}"}
         for k, u in sorted(consumo_raw, key=lambda x: -x[1]["consumo"])],
        fix="deprecate_raw" if consumo_raw else None,
        how="Aponte dashboards e Genie para o gold e marque as tabelas brutas como depreciadas, "
            "para a Unity Ontology não as usar como fonte.", source="lineage")

    named = [t for t in curated_base if FACT_RE.search(t["table_name"]) or DIM_RE.search(t["table_name"])]
    s = len(named) / len(curated_base) if curated_base else None
    add("L0.2", 0, "Fatos e dimensões identificáveis no gold",
        "Fatos com grão claro e dimensões conformadas e reutilizáveis (estrela ou híbrido).",
        s if curated_base else 0.0,
        f"{len(named)} de {len(curated_base)} tabelas curadas seguem um padrão de fato/dimensão (fato_, fct_, dim_...)."
        if curated_base else "Nenhuma tabela base nos schemas curados do escopo.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]),
          "detalhe": "nome não indica fato nem dimensão"} for t in curated_base if t not in named],
        how="Heurística por nome. Se o seu padrão é outro, valide manualmente o grão e documente-o no comentário da tabela.")

    by_key: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    curated_keys = {fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower() for t in curated}
    for k, cols in cols_by_table.items():
        if k not in curated_keys or tmap[k]["table_type"] == "METRIC_VIEW":
            continue
        for c in cols:
            if KEY_RE.match(c["column_name"]):
                by_key[c["column_name"].lower()][_type_family(c["data_type"])].add(k)
    shared = {n: v for n, v in by_key.items() if sum(len(x) for x in v.values()) >= 2}
    mism = {n: v for n, v in shared.items() if len(v) > 1}
    add("L0.3", 0, "Uma identidade por entidade",
        "Conciliar a mesma entidade entre fontes: um cliente é um cliente, com um único ID e tipo.",
        (1 - len(mism) / len(shared)) if shared else 1.0,
        f"{len(mism)} de {len(shared)} chaves compartilhadas entre tabelas têm tipos diferentes." if shared
        else "Nenhuma chave compartilhada entre tabelas para comparar.",
        [{"objeto": n, "detalhe": "; ".join(f"{fam} em {', '.join(sorted(ts))}" for fam, ts in v.items())}
         for n, v in mism.items()],
        how="Padronize o tipo da chave no gold (ex.: id_consultora sempre BIGINT) e concilie as fontes antes do join.")

    wide = [t for t in curated if len(cols_by_table.get(fq(t['table_catalog'], t['table_schema'], t['table_name']).lower(), [])) >= 60]
    wide_bad = [t for t in wide if not _good_comment(t["comment"], t["table_name"])]
    add("L0.4", 0, "Tabelas largas com grão documentado",
        "Tabela larga não é problema; tabela larga com grãos misturados e sem definição é convite para o agente adivinhar.",
        (1 - len(wide_bad) / len(wide)) if wide else 1.0,
        f"{len(wide_bad)} de {len(wide)} tabelas curadas com 60+ colunas não descrevem o que são." if wide
        else "Nenhuma tabela curada com 60+ colunas.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]),
          "detalhe": f"{len(cols_by_table[fq(t['table_catalog'], t['table_schema'], t['table_name']).lower()])} colunas, sem descrição"}
         for t in wide_bad], fix="comments" if wide_bad else None,
        how="Descreva o grão no comentário ou exponha ao agente uma Metric View/view enxuta sobre ela.")

    # ---------------- Camada 1: metadados

    target = curated or tables
    no_desc = [t for t in target if not _good_comment(t["comment"], t["table_name"])]
    add("L1.1", 1, "Descrição nas tabelas curadas",
        "Descrever o que a tabela representa, o propósito de negócio e as ressalvas, escrevendo para um analista novo.",
        (1 - len(no_desc) / len(target)) if target else 0.0,
        f"{len(target) - len(no_desc)} de {len(target)} tabelas curadas têm descrição útil (15+ caracteres).",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]),
          "detalhe": "sem descrição" if not t["comment"] else f"descrição fraca: “{t['comment'][:60]}”"} for t in no_desc],
        fix="comments", how="Gere um primeiro rascunho com IA na aba Corrigir e revise antes de aplicar.", source="tables")

    tcols = [(k, c) for k in (fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower() for t in target)
             for c in cols_by_table.get(k, [])]
    no_ccom = [(k, c) for k, c in tcols if not (c["comment"] or "").strip()]
    by_t = defaultdict(list)
    for k, c in no_ccom:
        by_t[k].append(c["column_name"])
    add("L1.2", 1, "Comentário nas colunas",
        "rev_amt não diz nada; “receita reconhecida em BRL” dá ao agente algo real para raciocinar.",
        (1 - len(no_ccom) / len(tcols)) if tcols else 0.0,
        f"{len(tcols) - len(no_ccom)} de {len(tcols)} colunas das tabelas curadas têm comentário.",
        [{"objeto": k, "detalhe": f"{len(v)} coluna(s) sem comentário: {', '.join(v[:12])}{'…' if len(v) > 12 else ''}"}
         for k, v in sorted(by_t.items(), key=lambda x: -len(x[1]))],
        fix="comments", how="Mesmo fluxo da descrição: rascunho com IA, revisão humana, aplicar.", source="columns")

    user_tags = {k: {n: v for n, v in tags.items() if not n.startswith("system.")} for k, tags in ttags.items()}
    tagged = [t for t in target if user_tags.get(fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower())]
    add("L1.3", 1, "Tags de classificação nas tabelas",
        "Tags dão sinais estruturados de domínio, dono, função de negócio e sensibilidade.",
        len(tagged) / len(target) if target else 0.0,
        f"{len(tagged)} de {len(target)} tabelas curadas têm ao menos uma tag de negócio.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]), "detalhe": "sem tags"}
         for t in target if t not in tagged], fix="tags_domain",
        how="Comece por domínio e dono (ex.: dominio=vendas, dono=time-comercial) usando governed tags.",
        source="table_tags")

    sens = [(k, c) for k, cols in cols_by_table.items() if k in tmap for c in cols if SENSITIVE_RE.search(c["column_name"])]
    sens_untag = [(k, c) for k, c in sens if not ctags.get(f"{k}.{c['column_name']}".lower())]
    add("L1.4", 1, "Dados sensíveis classificados com tag",
        "Capturar sensibilidade (PII, dados financeiros) com tags, que depois alimentam políticas de acesso.",
        (1 - len(sens_untag) / len(sens)) if sens else 1.0,
        f"{len(sens) - len(sens_untag)} de {len(sens)} colunas com cara de dado pessoal têm tag." if sens
        else "Nenhuma coluna com nome de dado pessoal encontrada (heurística por nome).",
        [{"objeto": f"{k}.{c['column_name']}", "detalhe": "dado pessoal provável sem tag"} for k, c in sens_untag],
        fix="tags_pii", how="Ative Data Classification no catálogo ou aplique a tag pii pela aba Corrigir.",
        source="column_tags")

    policies = d.get("tag_policies") or {}
    used_keys: dict[str, int] = defaultdict(int)
    for tags in list(ttags.values()) + list(ctags.values()):
        for n in tags:
            if not n.startswith(("system.", "class.")):
                used_keys[n] += 1
    ungoverned = {k: n for k, n in used_keys.items() if k not in policies}
    if used_keys:
        s = 1 - len(ungoverned) / len(used_keys)
        summ = f"{len(used_keys) - len(ungoverned)} de {len(used_keys)} chaves de tag usadas no escopo são governed tags."
    else:
        s = 0.0
        summ = (f"Nenhuma tag de negócio no escopo. Há {len(policies)} governed tags na conta para usar."
                if policies else "Nenhuma tag de negócio no escopo e nenhuma governed tag visível.")
    add("L1.5", 1, "Tags governadas, não livres",
        "Governed tags definem chaves e valores aprovados, para a classificação não variar de time para time.",
        s, summ, [{"objeto": k, "detalhe": f"tag livre usada em {n} objeto(s)"} for k, n in ungoverned.items()],
        how="Peça ao admin uma governed tag para cada chave recorrente (domínio, dono, sensibilidade).",
        source="tag_policies")

    # ---------------- Camada 2: semântica

    pk_cand = [t for t in curated_base if not FACT_RE.search(t["table_name"])]
    pk_missing = [t for t in pk_cand if not pk_cols.get(fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower())]
    add("L2.1", 2, "Chave primária declarada em dimensões e entidades",
        "PKs informativas dizem ao agente como as tabelas se relacionam.",
        (1 - len(pk_missing) / len(pk_cand)) if pk_cand else 0.0,
        f"{len(pk_cand) - len(pk_missing)} de {len(pk_cand)} tabelas de entidade/dimensão têm PK declarada.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]), "detalhe": "sem PRIMARY KEY"}
         for t in pk_missing], fix="pk", how="A aba Corrigir testa unicidade e nulos antes de propor a PK.",
        source="constraints")

    guessed_pk: dict[str, str] = {}
    for t in curated_base:
        k = fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower()
        if pk_cols.get(k) and len(pk_cols[k]) == 1:
            guessed_pk[k] = pk_cols[k][0]
        elif not FACT_RE.search(t["table_name"]):
            stem = _stem(t["table_name"])
            for c in sorted(cols_by_table.get(k, []), key=lambda c: int(c["ordinal_position"] or 0)):
                n = c["column_name"].lower()
                if KEY_RE.match(n) and stem and (stem in n or n.replace("id_", "").replace("_id", "") in stem):
                    guessed_pk[k] = n
                    break
    fk_cand = []
    for t in curated_base:
        k = fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower()
        for c in cols_by_table.get(k, []):
            n = c["column_name"].lower()
            if not KEY_RE.match(n):
                continue
            for ref, pkc in guessed_pk.items():
                if ref != k and pkc == n:
                    fk_cand.append((k, n, ref))
    fk_missing = [(a, c, b) for a, c, b in fk_cand if (f"{a}.{c}", b) not in fk_pairs]
    col_type = {f"{k}.{c['column_name'].lower()}": c["data_type"] for k, cols in cols_by_table.items() for c in cols}
    add("L2.2", 2, "Relacionamentos (FK) declarados",
        "Se o agente precisa adivinhar como as tabelas se ligam, às vezes adivinha errado.",
        (1 - len(fk_missing) / len(fk_cand)) if fk_cand else (1.0 if fk_pairs else 0.0),
        f"{len(fk_cand) - len(fk_missing)} de {len(fk_cand)} relacionamentos prováveis estão declarados como FK."
        if fk_cand else "Nenhum relacionamento provável encontrado por nome de coluna.",
        [{"objeto": f"{a}.{c}", "detalhe": f"→ {b} (sem FOREIGN KEY)"} for a, c, b in fk_missing],
        fix="fk", how="Declare a FK depois da PK da dimensão. É informativa: não bloqueia carga, mas o agente usa.",
        source="constraints")

    mvs = d.get("metric_views") or []
    facts = [t for t in curated_base if FACT_RE.search(t["table_name"])]
    mv_sources = {str((m["spec"] or {}).get("source", "")).replace("`", "").lower() for m in mvs}
    facts_wo_mv = [t for t in facts if fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower() not in mv_sources]
    if facts:
        s = 1 - len(facts_wo_mv) / len(facts)
        summ = f"{len(facts) - len(facts_wo_mv)} de {len(facts)} tabelas fato têm uma Metric View por cima ({len(mvs)} Metric View(s) no escopo)."
    else:
        s = 1.0 if mvs else 0.0
        summ = f"{len(mvs)} Metric View(s) no escopo; nenhuma tabela fato identificada por nome."
    add("L2.3", 2, "KPIs críticos definidos em Metric Views",
        "Definir uma vez, como código governado, os números que não podem estar errados (receita, clientes ativos).",
        s, summ,
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]), "detalhe": "fato sem Metric View"}
         for t in facts_wo_mv], fix="metric_view",
        how="A aba Corrigir rascunha o YAML a partir da fato e das dimensões ligadas por FK.", source="tables")

    mv_issues = []
    mv_scores = []
    for m in mvs:
        items = _mv_items(m["spec"] or {})
        measures = [it for it in (m["spec"] or {}).get("measures") or [] if isinstance(it, dict)]
        n_items = len(items) or 1
        cov = {
            "comentário da view": 1.0 if (m["comment"] or "").strip() else 0.0,
            "comentários": sum(bool(it.get("comment")) for it in items) / n_items,
            "sinônimos": sum(bool(it.get("synonyms")) for it in items) / n_items,
            "display_name": sum(bool(it.get("display_name")) for it in items) / n_items,
            "format nas medidas": (sum(bool(it.get("format")) for it in measures) / len(measures)) if measures else 1.0,
        }
        mv_scores.append(sum(cov.values()) / len(cov))
        miss = [n if v == 0 else f"{n} em {round(v * 100)}%" for n, v in cov.items() if v < 0.8]
        if miss:
            mv_issues.append({"objeto": m["full_name"], "detalhe": f"{len(items)} itens; falta: " + ", ".join(miss)})
    add("L2.4", 2, "Metric Views com metadados para agentes",
        "Comentário na view e em cada dimensão e medida, sinônimos (até 10), display_name e format: é o que faz "
        "“vendas” cair na medida certa.",
        (sum(mv_scores) / len(mv_scores)) if mv_scores else 0.0,
        f"{len(mvs) - len(mv_issues)} de {len(mvs)} Metric Views têm comentário, sinônimos, display_name e format "
        f"em pelo menos 80% das dimensões e medidas." if mvs else "Nenhuma Metric View no escopo.",
        mv_issues, fix="mv_synonyms" if mv_issues else None,
        how="A nota é a cobertura: conta a fração de dimensões e medidas preenchidas, não basta um item. "
            "Comece pelas medidas mais perguntadas.")

    # Domains do Discover: um Domain é uma governed tag (tag_key). Vale na tabela, no schema ou no catálogo.
    domains_ok = d.get("domains") is not None
    domains = [x for x in (d.get("domains") or []) if x.get("domain_id") and not x.get("effective_draft")
               and not str(x["domain_id"]).startswith("system-")]
    dom_by_id = {x["domain_id"]: x for x in domains}
    dom_by_key = {str(x["tag_key"]).lower(): x["domain_id"] for x in domains if x.get("tag_key")}

    def dom_top(did: str) -> str:
        seen = set()
        while did in dom_by_id and dom_by_id[did].get("parent_domain_id") and did not in seen:
            seen.add(did)
            did = dom_by_id[did]["parent_domain_id"]
        return did

    def dom_label(did: str) -> str:
        x = dom_by_id.get(did) or {}
        return x.get("display_name") or x.get("tag_key") or did

    def domains_of(k: str) -> set[str]:
        cat, sch = k.split(".")[:2]
        names = set(ttags.get(k, {})) | set(stags.get(f"{cat}.{sch}", {})) | set(cattags.get(cat, {}))
        return {dom_by_key[n.lower()] for n in names if n.lower() in dom_by_key}

    in_dom = {fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower(): set() for t in target}
    used_top: set[str] = set()
    if not domains_ok:
        s, ev = None, []
        summ = (("Sem permissão para listar os Domains do Discover. No app publicado, o token do usuário não tem "
                 "escopo para essa API, então é o service principal do app que precisa de MANAGE DISCOVER. "
                 "O check não entra na nota.")
                if _http_status(errors.get("domains")) in (401, 403) else
                f"API de Domains indisponível neste workspace ({(errors.get('domains') or '')[:160]}). "
                f"O check não entra na nota.")
    elif not domains:
        s, ev, summ = 0.0, [], "Nenhum Domain publicado no Discover da conta."
    else:
        for k in in_dom:
            in_dom[k] = domains_of(k)
        used_top = {dom_top(i) for ids in in_dom.values() for i in ids}
        n_in = sum(1 for ids in in_dom.values() if ids)
        s = n_in / len(in_dom) if in_dom else 0.0
        per_schema: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for k, ids in in_dom.items():
            sk = ".".join(k.split(".")[:2])
            per_schema[sk][1] += 1
            per_schema[sk][0] += 0 if ids else 1
        summ = (f"{n_in} de {len(in_dom)} tabelas curadas estão num Domain do Discover, direto ou pelo schema ou catálogo "
                f"({len(domains)} Domains publicados na conta). Domains do escopo: "
                f"{', '.join(sorted(dom_label(x) for x in used_top)[:6]) or 'nenhum'}.")
        ev = [{"objeto": sk, "detalhe": f"{miss} de {tot} tabela(s) curada(s) sem Domain"}
              for sk, (miss, tot) in sorted(per_schema.items()) if miss]
    add("L2.5", 2, "Ativos do domínio atribuídos a um Domain do Discover",
        "Um Domain por área de negócio, com dono e descrição, e os ativos curados atribuídos a ele, de preferência "
        "pelo schema.", s, summ, ev,
        how="No Discover, crie o Domain (ou subdomínio) e atribua o schema do gold; a tabela herda. "
            "Domains estão em Public Preview.")

    pages_ok = d.get("pages") is not None
    if not domains_ok:
        s, ev, summ = None, [], "Depende da lista de Domains (L2.5), que não pôde ser lida."
    elif not pages_ok:
        st = _http_status(errors.get("pages"))
        s, ev = None, []
        summ = ("Sem permissão para listar as Pages: precisa de MANAGE DISCOVER. O check não entra na nota."
                if st in (401, 403) else
                "A conta tem mais de 20 mil Pages e a lista não foi lida inteira. O check não entra na nota."
                if st == 206 else
                "A API de Pages não respondeu (pode não estar habilitada neste workspace). O check não entra na nota.")
    elif not used_top:
        s, ev = 0.0, []
        summ = "Nenhuma tabela do escopo está num Domain, então não há onde publicar as Pages do negócio (veja L2.5)."
    else:
        pub: dict[str, int] = defaultdict(int)
        draft: dict[str, int] = defaultdict(int)
        for p in d.get("pages") or []:
            top = dom_top(str(p.get("domain") or "").removeprefix("domains/"))
            (pub if p.get("state") == "PUBLISHED" else draft)[top] += 1
        covered = [x for x in used_top if pub[x]]
        s = len(covered) / len(used_top)
        summ = (f"{len(covered)} de {len(used_top)} Domains do escopo têm Pages publicadas "
                f"({sum(pub[x] for x in used_top)} publicadas, {sum(draft[x] for x in used_top)} em rascunho).")
        ev = [{"objeto": dom_label(x), "detalhe": f"nenhuma Page publicada; {draft[x]} em rascunho"}
              for x in sorted(used_top, key=dom_label) if not pub[x]]
    add("L2.6", 2, "Pages com os termos do negócio em cada Domain",
        "Pages registram, em texto, o significado dos termos do domínio (o que é consultora ativa, ciclo, receita "
        "líquida) para pessoas e agentes.", s, summ, ev,
        how="Publique no Domain uma Page por grupo de termos, com definição, regra de cálculo e quem responde por ela. "
            "Rascunho não conta.")

    # ---------------- Camada 3: ativos

    consumers = sum(usage[k]["consumo"] for k in tmap
                    if scope.schema_kind(*k.split(".")[:2]) == "curado")
    add("L3.1", 3, "Base de ativos usada sobre o gold",
        "Mais dashboards, queries e Genie Agents bem usados dão mais material para o Ontology aprender.",
        min(1.0, consumers / 20), f"{consumers} consumidor(es) distintos de tabelas curadas em 90 dias "
                                  f"(dashboards, queries, notebooks, Genie). Referência: 20+.",
        [{"objeto": k, "detalhe": "sem consumo analítico em 90 dias"} for k in tmap
         if scope.schema_kind(*k.split(".")[:2]) == "curado" and usage[k]["consumo"] == 0],
        how="Publique dashboards e Genie Agents de referência sobre o gold do domínio piloto.", source="lineage")

    sp_rows, sp_scores = [], []
    for sp in spaces:
        ser = sp["serialized"] or {}
        ins = ser.get("instructions") or {}
        cfg = ser.get("config") or {}
        tables_sp = (ser.get("data_sources") or {}).get("tables") or []
        flags = {
            "descrição": bool((sp.get("description") or "").strip()),
            "instruções de texto": bool(ins.get("text_instructions")),
            "SQL de exemplo (3+)": len(ins.get("example_question_sqls") or []) >= 3,
            "joins ou snippets": bool(ins.get("join_specs") or ins.get("sql_snippets") or ins.get("sql_functions")),
            "perguntas de exemplo": len(cfg.get("sample_questions") or []) >= 3,
            "descrição das tabelas": bool(tables_sp) and all(t.get("description") or t.get("column_configs") for t in tables_sp),
        }
        sc = sum(flags.values()) / len(flags)
        sp_scores.append(sc)
        miss = [k for k, v in flags.items() if not v]
        if miss:
            sp_rows.append({"objeto": f"{sp['title']} ({sp['space_id']})", "detalhe": "falta: " + ", ".join(miss)})
    excl = d.get("genie_excluded") or {}
    excl_txt = " e ".join(t for t in (
        f"{len(excl['dashboard'])} Genie de dashboard" if excl.get("dashboard") else "",
        f"{len(excl['lixeira'])} space(s) na lixeira" if excl.get("lixeira") else "") if t)
    add("L3.2", 3, "Genie Agents ricos em contexto",
        "Definições, exemplos e instruções melhoram o agente e dão ao Ontology contexto forte para extrair.",
        (sum(sp_scores) / len(sp_scores)) if sp_scores else 0.0,
        (f"{len(spaces)} Genie Agent(s) sobre o escopo; riqueza média {round(100 * sum(sp_scores) / len(sp_scores))}%."
         if spaces else "Nenhum Genie Agent consultou o escopo em 14 dias (ou informe os IDs na tela).")
        + (f" Fora da conta: {excl_txt}." if excl_txt else ""),
        sp_rows, how="Use o Genie Workbench para nota e otimização detalhada de cada Genie Agent. "
                     "O Genie embutido em dashboard não entra: não é um Genie Agent publicado.")

    cert_target = curated
    certified = [t for t in cert_target if cert_of(fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower()) == "certified"]
    inherited = [t for t in certified if cert_origin(fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower()) != "tabela"]
    add("L3.3", 3, "Ativos confiáveis certificados",
        "Certificado e bem usado vale mais que não verificado: decide qual contexto prevalece num conflito.",
        min(1.0, len(certified) / max(1, round(len(cert_target) * 0.5))) if cert_target else 0.0,
        f"{len(certified)} de {len(cert_target)} tabelas/views curadas certificadas"
        f"{f' ({len(inherited)} herdando do schema ou catálogo)' if inherited else ''}. Referência: ao menos metade, "
        f"começando pelas mais usadas.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]),
          "detalhe": f"não certificada; {usage[fq(t['table_catalog'], t['table_schema'], t['table_name']).lower()]['consumo']} consumidor(es)"}
         for t in sorted(cert_target, key=lambda t: -usage[fq(t['table_catalog'], t['table_schema'], t['table_name']).lower()]['consumo'])
         if t not in certified], fix="certify", source="table_tags",
        how="Certifique as fontes que o dono garante; a tag é system.certification_status = certified. "
            "Certificar o schema do gold vale para todas as tabelas dele que não têm selo próprio.")

    stale = []
    if d.get("lineage") is not None:
        for t in tables:
            k = fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower()
            if cert_of(k) == "deprecated":
                continue
            altered = (t.get("last_altered") or "")[:10]
            if usage[k]["total"] == 0 and altered and altered < time.strftime("%Y-%m-%d", time.gmtime(time.time() - 90 * 86400)):
                stale.append((k, altered))
    add("L3.4", 3, "Ativos obsoletos depreciados",
        "Depreciar o que está parado afasta pessoas e agentes do conteúdo em que vocês não confiam mais.",
        (1 - len(stale) / len(tables)) if tables else 1.0,
        f"{len(stale)} tabela(s) sem leitura e sem alteração há 90+ dias e sem tag de depreciação.",
        [{"objeto": k, "detalhe": f"última alteração {a}, sem leitura em 90 dias"} for k, a in stale],
        fix="deprecate" if stale else None, source="lineage",
        how="Marque system.certification_status = deprecated ou retire o acesso.")

    dq_tabs = {fq(r["catalog_name"], r["schema_name"], r["table_name"]).lower() for r in (d.get("dq") or [])}
    add("L3.5", 3, "Qualidade monitorada nas tabelas curadas",
        "Monitorar qualidade pega deriva e anomalias antes de afetar pessoas e agentes.",
        (len([t for t in curated_base if fq(t['table_catalog'], t['table_schema'], t['table_name']).lower() in dq_tabs]) / len(curated_base))
        if curated_base else 0.0,
        f"{len(dq_tabs)} tabela(s) do escopo com resultado de Data Quality Monitoring em 30 dias.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]), "detalhe": "sem monitoramento"}
         for t in curated_base if fq(t["table_catalog"], t["table_schema"], t["table_name"]).lower() not in dq_tabs],
        how="Ative a detecção de anomalias (freshness e completeness) no schema curado.", source="dq")

    sizes = [(sp, len(set(_space_tables(sp)))) for sp in spaces]
    big = [(sp, n) for sp, n in sizes if n >= SPACE_SOURCE_LIMIT - 5]
    add("L3.6", 3, "Genie Agents focados num domínio",
        f"Um Genie Agent por domínio ou subdomínio, com no máximo {SPACE_SOURCE_LIMIT} fontes e uma descrição "
        f"do que ele responde.",
        (sum(1.0 if n < SPACE_SOURCE_LIMIT - 5 else (0.5 if n < SPACE_SOURCE_LIMIT else 0.0) for _, n in sizes)
         / len(sizes)) if sizes else 0.0,
        f"{len(sizes) - len(big)} de {len(sizes)} Genie Agent(s) com folga em relação ao limite de "
        f"{SPACE_SOURCE_LIMIT} fontes." if sizes else "Nenhum Genie Agent encontrado sobre o escopo.",
        [{"objeto": f"{sp['title']} ({sp['space_id']})",
          "detalhe": f"{n} fontes ({'no limite' if n >= SPACE_SOURCE_LIMIT else 'perto do limite'})"}
         for sp, n in sorted(big, key=lambda x: -x[1])],
        how="Divida por subdomínio (ex.: vendas_ciclo, vendas_canal) e troque grupos de tabelas por Metric Views.")

    mv_source = {m["full_name"].lower(): str((m["spec"] or {}).get("source", "")).replace("`", "").strip().lower()
                 for m in mvs}
    with_mv, dup_rows = 0, []
    for sp in spaces:
        srcs = set(_space_tables(sp))
        pairs = [(mv, mv_source[mv]) for mv in sorted(srcs) if mv_source.get(mv) in srcs]
        with_mv += any(mv in mv_source for mv in srcs)
        if pairs:
            dup_rows.append({"objeto": f"{sp['title']} ({sp['space_id']})",
                             "detalhe": "; ".join(f"{mv.split('.')[-1]} junto com {src}" for mv, src in pairs)})
    add("L3.7", 3, "Metric View sem a tabela de origem no mesmo agente",
        "Quando a Metric View entra no Genie Agent, a tabela de origem sai: o KPI passa a ter uma fonte só.",
        (1 - len(dup_rows) / with_mv) if with_mv else 1.0,
        f"{len(dup_rows)} de {with_mv} Genie Agent(s) com Metric View do escopo também têm a tabela de origem como fonte."
        if with_mv else "Nenhum Genie Agent usa uma Metric View do escopo.", dup_rows,
        how="Tire a tabela fato do agente e deixe só a Metric View; se faltar uma coluna, acrescente a dimensão na view.")

    # ---------------- Camada 4: governança

    grants = []
    for r in d.get("table_privs") or []:
        if not r.get("inherited_from") or r["inherited_from"] in ("NONE", None):
            grants.append((r["grantee"], fq(r["table_catalog"], r["table_schema"], r["table_name"]), r["privilege_type"]))
    for r in d.get("schema_privs") or []:
        if not r.get("inherited_from") or r["inherited_from"] in ("NONE", None):
            grants.append((r["grantee"], f"{r['catalog_name']}.{r['schema_name']}", r["privilege_type"]))
    for r in d.get("catalog_privs") or []:
        grants.append((r["grantee"], r["catalog_name"], r["privilege_type"]))
    grants = sorted(set(grants))
    indiv = [g for g in grants if "@" in g[0]]
    add("L4.1", 4, "Acesso concedido a grupos, não a pessoas",
        "Gerenciar acesso por grupos mantém as permissões sustentáveis ao escalar.",
        (1 - len(indiv) / len(grants)) if grants else 1.0,
        f"{len(indiv)} de {len(grants)} grants diretos no escopo são para usuários individuais.",
        [{"objeto": obj, "detalhe": f"{priv} para {who}"} for who, obj, priv in indiv],
        how="Troque por grupos de negócio (ex.: analistas-vendas) e remova os grants individuais.",
        source="table_privs")

    raw_keys = {f"{c}.{s}" for (c, s) in scope.pairs if scope.kind[f"{c}.{s}"] == "bruto"}
    raw_cats = {k.split(".")[0] for k in raw_keys}
    broad = []
    for who, obj, priv in grants:
        if who.lower() not in BROAD_PRINCIPALS or priv not in ("SELECT", "ALL PRIVILEGES", "USE SCHEMA", "USE CATALOG"):
            continue
        parts = obj.split(".")
        if (len(parts) == 2 and obj in raw_keys) or (len(parts) == 3 and ".".join(parts[:2]) in raw_keys) \
                or (len(parts) == 1 and obj in raw_cats and priv in ("SELECT", "ALL PRIVILEGES")):
            broad.append((who, obj, priv))
    raw_exposed_score = (1.0 if not broad else max(0.0, 1 - len(broad) / max(1, len(raw_keys) * 2))) if raw_keys else 1.0
    add("L4.2", 4, "Camada bruta fora do alcance do Genie de todos",
        "O Genie só usa o que quem pergunta pode ver; o que é experimental não deve estar visível para todos.",
        raw_exposed_score,
        f"{len(broad)} grant(s) amplos (account users/users) em schemas brutos ou intermediários." if raw_keys
        else "Nenhum schema bruto/intermediário no escopo. Inclua bronze/silver para avaliar a exposição.",
        [{"objeto": obj, "detalhe": f"{priv} para `{who}`"} for who, obj, priv in broad],
        fix="revoke_broad" if broad else None, source="schema_privs",
        how="Revogue o acesso amplo à bronze/silver e conceda só aos grupos de engenharia; o Genie One respeita isso.")

    masked = {f"{fq(r['table_catalog'], r['table_schema'], r['table_name'])}.{r['column_name']}".lower() for r in (d.get("masks") or [])}
    filtered = {fq(r["table_catalog"], r["table_schema"], r["table_name"]).lower() for r in (d.get("row_filters") or [])}
    abac = d.get("abac") or []
    abac_scopes = {(p.get("catalog_name") or "").lower() + "." + (p.get("schema_name") or "*").lower() for p in abac
                   if (p.get("policy_type") or "").upper().find("MASK") >= 0 or "COLUMN" in (p.get("policy_type") or "").upper()}

    def protected(k: str, col: str) -> bool:
        if f"{k}.{col}".lower() in masked:
            return True
        c, s = k.split(".")[:2]
        return f"{c}.{s}" in abac_scopes or f"{c}.*" in abac_scopes

    sens_unprot = [(k, c) for k, c in sens if not protected(k, c["column_name"])]
    add("L4.3", 4, "Dados sensíveis com máscara ou política",
        "Máscara de coluna e filtro de linha são aplicados na hora da consulta, inclusive para o Genie.",
        (1 - len(sens_unprot) / len(sens)) if sens else 1.0,
        f"{len(sens) - len(sens_unprot)} de {len(sens)} colunas sensíveis prováveis têm máscara ou política ABAC; "
        f"{len(filtered)} tabela(s) com filtro de linha.",
        [{"objeto": f"{k}.{c['column_name']}", "detalhe": "sem máscara"} for k, c in sens_unprot],
        fix="mask" if sens_unprot else None, source="masks",
        how="Prefira ABAC: uma política ligada à tag pii protege toda coluna que tiver a tag.")

    add("L4.4", 4, "ABAC dirigido por governed tags",
        "Uma política ligada a uma tag de sensibilidade vale em todo lugar que a tag aparece.",
        1.0 if abac else (0.4 if masked or filtered else 0.0),
        f"{len(abac)} política(s) ABAC nos catálogos do escopo." if abac else
        ("Há máscaras/filtros tabela a tabela, mas nenhuma política ABAC." if masked or filtered else
         "Nenhuma política ABAC, máscara ou filtro de linha no escopo."),
        [{"objeto": p.get("policy_name"), "detalhe": f"{p.get('policy_type')} em {p.get('catalog_name')}.{p.get('schema_name') or '*'}"}
         for p in abac], source="abac",
        how="Crie a política no catálogo, ligada às governed tags de PII, com exceção só para o grupo autorizado.")

    eps = d.get("serving") or []
    fm = [e for e in eps if (e.get("name") or "").startswith("databricks-") or
          any(se.get("foundation_model") or se.get("external_model") for se in
              (e.get("config") or {}).get("served_entities") or [])]
    gw = [e for e in fm if (e.get("ai_gateway") or {}).get("usage_tracking_config", {}).get("enabled")
          or (e.get("ai_gateway") or {}).get("rate_limits")]
    add("L4.5", 4, "AI Gateway governando modelos e custo",
        "Ponto central para acesso a modelos, limites, logs de payload e controle de custo.",
        len(gw) / len(fm) if fm else 0.0,
        f"{len(gw)} de {len(fm)} endpoints de modelos de fundação/externos com usage tracking ou rate limit "
        f"no AI Gateway (verificação do workspace inteiro, não só do escopo).",
        [{"objeto": e["name"], "detalhe": "sem usage tracking nem rate limit"} for e in fm if e not in gw][:50],
        source="serving",
        how="Ligue usage tracking e rate limits nos endpoints usados por Genie e agentes; acompanhe em system.serving.")

    # ---------------- Camada 5: avaliação

    bench = []
    for sp in spaces:
        n = len(((sp["serialized"] or {}).get("benchmarks") or {}).get("questions") or [])
        bench.append((sp, n))
    with_b = [x for x in bench if x[1] >= 5]
    add("L5.1", 5, "Benchmarks nos Genie Agents",
        "Validar antes do rollout: perguntas representativas com resposta esperada e critério de aceite.",
        len(with_b) / len(bench) if bench else 0.0,
        f"{len(with_b)} de {len(bench)} Genie Agents têm 5+ perguntas de benchmark." if bench else
        "Nenhum Genie Agent encontrado sobre o escopo.",
        [{"objeto": f"{sp['title']} ({sp['space_id']})", "detalhe": f"{n} benchmark(s)"} for sp, n in bench if n < 5],
        how="Cadastre benchmarks com SQL validado e use a aba Validar para o conjunto de perguntas do domínio.")

    aud = {r["space_id"]: r for r in (d.get("genie_audit") or [])}
    mon_ok, mon_rows = 0, []
    for sp in spaces:
        r = aud.get(sp["space_id"]) or {}
        fb, ev, qs = int(r.get("feedback") or 0), int(r.get("eval_runs") or 0), int(r.get("questions") or 0)
        if fb or ev:
            mon_ok += 1
        else:
            mon_rows.append({"objeto": f"{sp['title']} ({sp['space_id']})",
                             "detalhe": f"{qs} pergunta(s) em 14 dias, sem feedback nem rodada de avaliação"})
    add("L5.2", 5, "Feedback e avaliação em uso",
        "Fechar o ciclo: capturar feedback e reavaliar depois de mudanças nos dados ou nas instruções.",
        mon_ok / len(spaces) if spaces else 0.0,
        f"{mon_ok} de {len(spaces)} Genie Agents tiveram feedback ou rodada de avaliação em 14 dias." if spaces
        else "Nenhum Genie Agent encontrado sobre o escopo.", mon_rows,
        source="genie_audit" if spaces else None,
        how="Revise os polegares para baixo semanalmente e rode os benchmarks após cada mudança.")

    owners = [t for t in curated if t.get("table_owner")]
    indiv_owner = [t for t in owners if "@" in (t["table_owner"] or "")]
    add("L5.3", 5, "Donos definidos por grupo",
        "Estabelecer donos e cadência de revisão para os ativos de cada domínio crítico.",
        (1 - len(indiv_owner) / len(owners)) if owners else 0.0,
        f"{len(owners) - len(indiv_owner)} de {len(owners)} tabelas curadas têm um grupo ou SP como dono.",
        [{"objeto": fq(t["table_catalog"], t["table_schema"], t["table_name"]), "detalhe": f"dono: {t['table_owner']}"}
         for t in indiv_owner], fix="owner_group" if indiv_owner else None,
        how="Transfira a propriedade para o grupo do domínio (ALTER TABLE … OWNER TO).", source="tables")

    drift = []
    for sp in spaces:
        for ident in _space_tables(sp):
            parts = ident.split(".")
            if len(parts) != 3:
                continue
            in_scope = (parts[0], parts[1]) in {(c.lower(), s.lower()) for c, s in scope.pairs}
            if not in_scope:
                continue
            if ident not in tmap:
                drift.append({"objeto": f"{sp['title']}", "detalhe": f"aponta para {ident}, que não existe (ou você não vê)"})
            elif cert_of(ident) == "deprecated":
                drift.append({"objeto": f"{sp['title']}", "detalhe": f"usa {ident}, marcada como depreciada"})
            elif scope.schema_kind(parts[0], parts[1]) == "bruto":
                drift.append({"objeto": f"{sp['title']}", "detalhe": f"usa {ident}, da camada bruta"})
    for m in mvs:
        src = str((m["spec"] or {}).get("source", "")).replace("`", "").lower()
        if src in tmap and cert_of(src) == "deprecated":
            drift.append({"objeto": m["full_name"], "detalhe": f"Metric View sobre {src}, depreciada"})
        elif src.count(".") == 2 and scope.schema_kind(*src.split(".")[:2]) == "bruto" and \
                (src.split(".")[0], src.split(".")[1]) in {(c.lower(), s.lower()) for c, s in scope.pairs}:
            drift.append({"objeto": m["full_name"], "detalhe": f"Metric View sobre {src}, da camada bruta"})
    n_assets = len(spaces) + len(mvs)
    add("L5.4", 5, "Sem deriva entre ativos e fontes",
        "Deriva acontece em definições, joins, instruções e fontes; o que é recomendado precisa apontar para o que é confiável.",
        (1 - min(len(drift), n_assets) / n_assets) if n_assets else 1.0,
        f"{len(drift)} referência(s) de Genie Agents ou Metric Views a tabelas inexistentes, depreciadas ou brutas.",
        drift, how="Troque a fonte pela tabela curada equivalente e rode os benchmarks de novo.")

    # As perguntas da própria aba Validar também viram traces (canal MCP): ficam fora do uso real.
    own = app_conversations or set()
    all_turns = d.get("genie_one_traces") or []
    turns = [r for r in all_turns if not (r.get("conv") and r["conv"] in own)
             and not (APP_CLIENT_ID and APP_CLIENT_ID in (r.get("actor") or "").lower())]
    n_own = len(all_turns) - len(turns)
    raw_sch = {f"{c}.{s}".lower() for c, s in scope.pairs if scope.kind[f"{c}.{s}"] == "bruto"}
    raw_hits: dict[str, int] = defaultdict(int)
    n_raw, downs, errs, tr_rows = 0, 0, 0, []
    breakdown: dict[tuple[str, str, str], dict[str, int]] = {}
    for r in turns:
        text = f"{r.get('cites') or ''} {r.get('calls') or ''}"
        used = sorted({".".join(m) for m in re.findall(r"([\w\-]+)\.([\w\-]+)\.([\w\-]+)", text)
                       if f"{m[0]}.{m[1]}" in raw_sch})
        down = int(r.get("downs") or 0)
        downs += down
        if r.get("status_code") == "STATUS_CODE_ERROR":
            errs += 1
        key = (channel_label(r.get("channel")), client_label(r.get("actor")), str(r.get("workspace_id") or ""))
        b = breakdown.setdefault(key, {"total": 0, "bruta": 0, "downs": 0, "erros": 0})
        b["total"] += 1
        b["bruta"] += 1 if used else 0
        b["downs"] += down
        b["erros"] += 1 if r.get("status_code") == "STATUS_CODE_ERROR" else 0
        if used:
            n_raw += 1
            for k in used:
                raw_hits[k] += 1
        if down:
            tr_rows.append({"objeto": f"trace {r['trace_id']}",
                            "detalhe": f"polegar para baixo em {(r.get('t') or '')[:10]}, workspace {r.get('workspace_id')}, "
                                       f"{channel_label(r.get('channel'))} · {client_label(r.get('actor'))}"
                                       + (f"; usou a camada bruta ({', '.join(used[:3])})" if used else "")})
    tr_rows = ([{"objeto": k, "detalhe": f"usada em {n} resposta(s) do Genie One em 14 dias"}
                for k, n in sorted(raw_hits.items(), key=lambda x: -x[1])] + tr_rows)
    canais = [{"canal": ch, "cliente": cl, "workspace": ws, **v}
              for (ch, cl, ws), v in sorted(breakdown.items(), key=lambda x: -x[1]["total"])]
    if turns:
        s = 1 - n_raw / len(turns)
        mcp = sum(c["total"] for c in canais if c["canal"].startswith("MCP"))
        mcp_raw = sum(c["bruta"] for c in canais if c["canal"].startswith("MCP"))
        summ = (f"{len(turns) - n_raw} de {len(turns)} respostas reais do Genie One ligadas ao escopo em 14 dias "
                f"{'(as 500 mais recentes) ' if len(all_turns) >= 500 else ''}"
                f"ficaram na camada curada; {n_raw} usaram a bruta. {downs} polegar(es) para baixo, "
                f"{errs} resposta(s) com erro. Pelo MCP (Claude e outros clientes): {mcp}, {mcp_raw} na bruta"
                f"{f'; {n_own} pergunta(s) feitas pelo próprio app ficaram de fora' if n_own else ''}.")
    else:
        s = None
        summ = (f"Nenhuma resposta do Genie One ligada ao escopo em 14 dias em {d.get('genie_one_table')}. "
                "Confira se a preview Genie One Tracing está ligada nos workspaces onde o negócio pergunta; "
                "o check não entra na nota.")
    add("L5.5", 5, "Genie One responde com a camada curada no uso real",
        "Acompanhar o uso real, não só o gabarito: de onde vêm as respostas e o que os usuários reprovam.",
        s, summ, tr_rows, source="genie_one_traces", extra={"canais": canais[:40]},
        how="Cada trace citado abre a conversa inteira na tabela de traces do Unity Gateway. Leve as perguntas "
            "reprovadas para a aba Validar perguntas e tire a camada bruta do alcance de quem pergunta (L4.2).")

    # ---------------- notas

    layers = []
    for n, name, desc in LAYERS:
        cs = [c for c in checks if c["layer"] == n and c["score"] is not None]
        score = round(100 * sum(c["score"] for c in cs) / len(cs)) if cs else None
        layers.append({"layer": n, "name": name, "description": desc, "score": score,
                       "checks": len([c for c in checks if c["layer"] == n])})
    valid = [l["score"] for l in layers if l["score"] is not None]
    overall = round(sum(valid) / len(valid)) if valid else 0
    reached = -1
    for l in layers:
        if l["score"] is not None and l["score"] >= 60:
            reached = l["layer"]
        else:
            break

    # Mapa do domínio para a UI: tabelas, relacionamentos (declarados e prováveis) e Genie Agents.
    sens_by_table: dict[str, int] = defaultdict(int)
    for k, c in sens:
        sens_by_table[k] += 1
    nodes = []
    for k, t in tmap.items():
        cert = cert_of(k)
        nodes.append({
            "id": k, "name": t["table_name"], "schema": f"{t['table_catalog']}.{t['table_schema']}",
            "kind": scope.schema_kind(t["table_catalog"], t["table_schema"]), "type": t["table_type"],
            "described": _good_comment(t["comment"], t["table_name"]), "pk": bool(pk_cols.get(k)),
            "certified": cert == "certified", "deprecated": cert == "deprecated",
            "pii": sens_by_table.get(k, 0), "consumers": usage[k]["consumo"],
            "columns": len(cols_by_table.get(k, [])),
        })
    edges = [{"from": a.rsplit(".", 1)[0], "to": b, "column": a.rsplit(".", 1)[1], "declared": True}
             for a, b in fk_pairs if b in tmap and a.rsplit(".", 1)[0] in tmap]
    edges += [{"from": a, "to": b, "column": c, "declared": False} for a, c, b in fk_missing]
    for m in mvs:
        src = str((m["spec"] or {}).get("source", "")).replace("`", "").lower()
        if src in tmap and m["full_name"].lower() in tmap:
            edges.append({"from": m["full_name"].lower(), "to": src, "column": "source", "declared": True, "metric": True})
    for sp in spaces:
        nodes.append({"id": f"genie:{sp['space_id']}", "name": sp["title"], "schema": "Genie", "kind": "genie",
                      "type": "GENIE", "described": bool(sp.get("description")), "pk": False, "certified": False,
                      "deprecated": False, "pii": 0, "consumers": 0, "columns": 0})
        for ident_ in _space_tables(sp):
            if ident_ in tmap:
                edges.append({"from": f"genie:{sp['space_id']}", "to": ident_, "column": "", "declared": True, "genie": True})

    return {
        "graph": {"nodes": nodes, "edges": edges},
        "scope": [{"schema": f"{c}.{s}", "kind": scope.kind[f"{c}.{s}"]} for c, s in scope.pairs],
        "overall": overall,
        "reached_layer": reached,
        "layers": layers,
        "checks": checks,
        # Domains dos ativos do escopo (e a árvore de Domains), para a aba Termos dizer se a Page está no Domain certo.
        "scope_domains": [{"id": x, "name": dom_label(x)} for x in sorted(used_top)],
        "domain_parents": {k: v.get("parent_domain_id") for k, v in dom_by_id.items() if v.get("parent_domain_id")},
        # Domains e Pages saem do checklist manual quando a API respondeu (L2.5 e L2.6).
        "manual": [m for m in MANUAL_ITEMS if not (m["id"] == "M2.1" and domains_ok)
                   and not (m["id"] == "M2.2" and domains_ok and pages_ok)],
        "benchmarks": _benchmarks(spaces),
        "genie_excluded": {k: len(v) for k, v in excl.items()},
        "inventory": {
            "tabelas": len(tables), "curadas": len(curated), "brutas": len(raw),
            "colunas": sum(len(v) for k, v in cols_by_table.items() if k in tmap),
            "metric_views": len(mvs), "genie_agents": len(spaces),
            "certificadas": len(certified),
        },
        "spaces": [{"space_id": s["space_id"], "title": s["title"]} for s in spaces],
        "errors": errors,
        "timings": d["_timings"],
        "identity": ctx.identity_label(),
        "elapsed_s": round(time.time() - t0, 1),
        "_ctx": {  # usado pela aba Corrigir; o front devolve no pedido de correção
            "guessed_pk": guessed_pk,
            "fk_missing": [[a, c, b, col_type.get(f"{a}.{c}", ""), col_type.get(f"{b}.{c}", "")]
                           for a, c, b in fk_missing],
            "facts_wo_mv": [fq(t["table_catalog"], t["table_schema"], t["table_name"]) for t in facts_wo_mv],
            "table_types": {k: v["table_type"] for k, v in tmap.items()},
            "governed": {k: v for k, v in policies.items()
                         if k.startswith("class.") or k in used_keys or k in ("dominio", "domain", "pii", "dono")},
        },
    }
