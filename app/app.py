"""
Ontology Workbench: nota, diagnóstico e correção do ambiente para a Unity Ontology.

Abas:
  Scan       -> nota 0-100 por camada do guia "Operationalizing Genie Ontology" (checks.py)
  Análise IA -> plano priorizado, um domínio por vez
  Corrigir   -> propostas em SQL (IA ou heurística) aplicadas com a identidade do usuário (fixes.py)
  Validar    -> perguntas de negócio com gabarito (digitadas ou os benchmarks dos Genie Agents) no
                Genie One ou num Genie Agent; cada rodada fica no histórico de quem rodou
  Scans anteriores -> histórico no Lakebase, com visibilidade por scan (history.py)

Trabalhos demorados (scan, propostas, validação) rodam em thread e a UI consulta /api/jobs/{id}.
"""

from __future__ import annotations

import concurrent.futures as cf
import contextvars
import json
import os
import re
import threading
import time
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import caminhos
import projetos
import relatorio
import checks
import consumo
import fixes
import genie_one
import history
import termos
from core import LLM_ENDPOINT, WAREHOUSE_ID, Ctx, DatabricksError, host
from genie_one import GenieOne, Target

# Conversas abertas pela aba Validar nesta execução do app (complementa o histórico no Lakebase).
_own_convs: set[str] = set()


def _app_conversations() -> set[str]:
    out = set(_own_convs)
    if history.enabled():
        try:
            out |= history.app_conversation_ids()
        except Exception:  # noqa: BLE001 - sem histórico, vale só o que está em memória
            pass
    return out

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SCHEMAS = os.getenv("DEFAULT_SCHEMAS", "")
DEFAULT_SPACE = os.getenv("DEFAULT_GENIE_SPACE_ID", "")

app = FastAPI(title="Ontology Workbench")

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


_quem = contextvars.ContextVar("quem", default="")


def _ctx(request: Request) -> Ctx:
    # LOCAL_DEV_TOKEN so existe rodando fora do Databricks Apps (uvicorn local).
    _quem.set(request.headers.get("X-Forwarded-Email", ""))
    return Ctx(request.headers.get("X-Forwarded-Access-Token") or os.getenv("LOCAL_DEV_TOKEN"),
               request.headers.get("X-Forwarded-Email", ""))


def _start(fn: Callable[[], Any]) -> dict[str, str]:
    jid = uuid.uuid4().hex[:12]
    with _jobs_lock:
        # Mantem so os 200 mais recentes.
        if len(_jobs) > 200:
            for k in sorted(_jobs, key=lambda k: _jobs[k]["t"])[:50]:
                _jobs.pop(k, None)
        # Quem iniciou: só essa pessoa lê o resultado (que traz evidências e a identidade usada).
        _jobs[jid] = {"state": "running", "t": time.time(), "progress": "", "owner": _quem.get()}

    def run():
        try:
            res = fn()
            _jobs[jid].update(state="done", result=res)
        except (DatabricksError, ValueError) as e:
            _jobs[jid].update(state="error", error=getattr(e, "message", str(e)))
        except Exception as e:  # noqa: BLE001 - a UI precisa ver qualquer falha
            _jobs[jid].update(state="error", error=f"{type(e).__name__}: {e}")

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str, request: Request):
    j = _jobs.get(jid)
    if not j or (j.get("owner") and j["owner"] != request.headers.get("X-Forwarded-Email", "")):
        raise HTTPException(404, "Trabalho não encontrado (o app pode ter reiniciado).")
    return {k: v for k, v in j.items() if k not in ("t", "owner")}


@app.get("/api/config")
def config(request: Request):
    return {
        "warehouse_configured": bool(WAREHOUSE_ID),
        "llm_endpoint": LLM_ENDPOINT,
        "default_schemas": [s for s in DEFAULT_SCHEMAS.split(",") if s.strip()],
        "default_space": DEFAULT_SPACE,
        "user": request.headers.get("X-Forwarded-Email", ""),
        "host": host(),
        "obo": bool(request.headers.get("X-Forwarded-Access-Token")),
        "history": history.enabled(),
        "layers": [{"layer": n, "name": name, "description": d} for n, name, d in checks.LAYERS],
    }


@app.get("/api/schemas")
def schemas(request: Request, catalog: str):
    if not re.match(r"^[\w\-]+$", catalog):
        raise HTTPException(400, "Catálogo inválido.")
    try:
        rows = _ctx(request).sql(
            f"SELECT schema_name FROM system.information_schema.schemata WHERE catalog_name = '{catalog}' "
            f"AND schema_name <> 'information_schema' ORDER BY 1")
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    return [r["schema_name"] for r in rows]


class ScanIn(BaseModel):
    schemas: list[str]
    overrides: dict[str, str] = Field(default_factory=dict)
    spaces: list[str] = Field(default_factory=list)
    visibility: str = "private"


@app.post("/api/scan")
def scan(body: ScanIn, request: Request):
    ctx = _ctx(request)
    checks.Scope(body.schemas, body.overrides)  # valida antes de abrir o trabalho
    visibility = body.visibility if body.visibility in history.VISIBILITY else "private"

    def run():
        res = checks.run_scan(ctx, body.schemas, body.overrides, body.spaces, _app_conversations())
        if history.enabled():
            # Falha ao salvar não derruba o scan: a UI mostra o aviso e o resultado segue na tela.
            try:
                res["_history"] = history.save(ctx, visibility, body.schemas, body.spaces, body.overrides, res)
            except Exception as e:  # noqa: BLE001
                res["_history"] = {"error": f"O scan não foi salvo no histórico: {type(e).__name__}: {e}"}
        return res

    return _start(run)


class AnalyzeIn(BaseModel):
    scan: dict[str, Any]
    manual: dict[str, str] = Field(default_factory=dict)
    consumo: dict | None = None
    termos: dict | None = None
    validacao: dict | None = None
    anterior: dict | None = None


def _extras_digest(body: AnalyzeIn) -> str:
    """Matriz de esforço e resultado, evolução e o que Termos e Validação acharam, para o plano usar."""
    try:
        r = relatorio.gerar(body.scan, body.consumo, body.termos, body.validacao, anterior=body.anterior)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return "{}"
    acoes = [{"id": a["id"], "origem": a["origem"], "titulo": a["titulo"][:90], "quadrante": a["quadrante"],
              "esforco": a["esforco"], "resultado": a["valor"]} for a in r["acoes"][:40]]
    ev = r.get("evolucao")
    if ev:
        ev = {k: [x["id"] for x in ev[k]] for k in ("feito", "melhorou", "piorou", "novo")} | {
            "nota_antes": ev["nota_antes"], "nota_agora": ev["nota_agora"], "pendentes": len(ev["pendente"])}
    termos_ = [{"termo": x.get("term"), "veredito": x.get("verdict"), "detalhe": (x.get("detail") or "")[:200]}
               for x in ((body.termos or {}).get("results") or [])[:15]]
    val = [{"pergunta": (x.get("question") or "")[:120], "veredito": x.get("verdict"), "detalhe": (x.get("detail") or "")[:160]}
           for x in ((body.validacao or {}).get("results") or [])[:10]]
    return json.dumps({"acoes_matriz": acoes, "evolucao": ev, "termos": termos_, "validacao": val}, ensure_ascii=False)


ANALYZE_PROMPT = """Você é especialista em Databricks e ajuda um time de dados a preparar o ambiente para a Unity Ontology,
seguindo o guia "Operationalizing Genie Ontology in Your Data Stack". O guia tem 6 camadas progressivas:
0 fundação de dados, 1 metadados, 2 camada semântica (PK/FK, Metric Views, Domains, Pages), 3 ativos ricos em contexto
(uso, Genie Agents, certificação, depreciação, qualidade), 4 governança (grupos, máscaras, ABAC, AI Gateway) e
5 avaliação e melhoria (perguntas com gabarito, benchmarks, feedback, donos, deriva). A recomendação central é começar
por UM domínio e um KPI, endurecer o "head" (o que precisa estar certo) e deixar o Ontology inferir o "tail".

Metodologia de referência, em cinco fases (use para ordenar e justificar o plano):
1. Preparar: um domínio e de 3 a 5 KPIs; para cada KPI, a tabela de origem, a regra de cálculo e quem responde por ela.
2. Construir: uma Metric View por fonte, com comentário na view e em cada dimensão e medida, até 10 sinônimos,
   display_name e format. KPI que cruza fatos começa por uma view base. Validar uma medida de cada vez contra o número
   que o negócio já usa.
3. Organizar: um Genie Agent por domínio ou subdomínio, com até 30 fontes, descrição do que responde e nome no padrão
   subdominio_grupo_de_kpi. Quando a Metric View entra no agente, a tabela de origem sai. Instruções no formato
   gatilho, ação e exemplo. Domain do Discover com dono, ativos certificados e Pages com os termos do negócio.
4. Testar: benchmarks com 2 a 4 formas de fazer a mesma pergunta e o SQL de referência, rodados de novo a cada mudança.
5. Validar: perguntas com gabarito no Genie One, onde a Unity Ontology escolhe a fonte, conferindo número e fonte;
   revisão periódica com o dono do domínio.

Resultado do scan (JSON resumido; "impacto" diz o que a Unity Ontology perde quando o check falha):
{scan}

Respostas manuais (itens sem API): {manual}

Ações já classificadas na matriz de esforço e resultado (quadrantes: ganho_rapido = pouco esforço e muito resultado,
estrategico, ajuste, depois; esforço e resultado de 1 a 3), a evolução desde o scan anterior (checks feitos,
que melhoraram, pioraram ou viraram problema) e o que as abas Termos na Ontology e Validar no Genie acharam:
{extras}

Escreva em português do Brasil, em Markdown, sem emojis, com estas seções:
## Diagnóstico
Três a cinco frases: em que camada o ambiente está, o que mais pesa contra a qualidade das respostas e o risco principal.
## Por onde começar
Domínio e KPI piloto sugeridos a partir dos nomes das tabelas, e por quê.
## O que já foi feito e o que falta
Se houver evolução, diga em duas a quatro frases o que melhorou desde o scan anterior (cite os checks), o que piorou e
quantos itens ainda faltam. Sem scan anterior, diga que esta é a linha de base e que o próximo scan mostra a evolução.
## Ganhos rápidos (pouco esforço, muito resultado)
Lista de 3 a 5 ações do quadrante ganho_rapido da matriz, com o objeto real e o efeito na resposta do Genie One.
Se Termos ou Validação acharam termo ambíguo, Page faltando ou resposta errada, diga aqui ou no plano qual ação resolve.
## Plano em ordem
Lista numerada de 5 a 8 ações. Para cada uma: o que fazer, em quais objetos (cite nomes reais do scan), a camada, o
check (ex.: L2.2), a fase da metodologia, o efeito esperado na resposta do Genie e se a aba "Corrigir" do app já gera
o SQL. Ordene pelo impacto na resposta do Genie, respeitando que camadas de baixo sustentam as de cima.
## O que validar com o time
Itens que o scan não consegue medir: os do checklist manual (golden records, perguntas com gabarito, cadência de
revisão e, se aparecerem lá, Domains e Pages) e os checks sem acesso.
Seja direto e específico; não repita a descrição dos checks."""


def _scan_digest(scan: dict) -> str:
    slim = {
        "nota_geral": scan.get("overall"),
        "camada_alcancada": ("nenhuma camada com nota 60+" if scan.get("reached_layer", -1) < 0
                             else scan.get("reached_layer")),
        "escopo": scan.get("scope"), "inventario": scan.get("inventory"),
        "camadas": [{k: l[k] for k in ("layer", "name", "score")} for l in scan.get("layers", [])],
        "checks": [{"id": c["id"], "titulo": c["title"], "status": c["status"], "resumo": c["summary"],
                    "impacto": c.get("impact", "") if c["status"] in ("falha", "parcial") else "",
                    "exemplos": [e["objeto"] + " (" + e["detalhe"] + ")" for e in c["evidence"][:6]],
                    "correcao_no_app": c.get("fix")} for c in scan.get("checks", [])],
        "itens_manuais": [m["id"] + " " + m["title"] for m in scan.get("manual", [])],
    }
    return json.dumps(slim, ensure_ascii=False)[:30000]


@app.post("/api/analyze")
def analyze(body: AnalyzeIn, request: Request):
    ctx = _ctx(request)
    prompt = ANALYZE_PROMPT.format(scan=_scan_digest(body.scan),
                                   manual=json.dumps(body.manual, ensure_ascii=False) or "{}",
                                   extras=_extras_digest(body))
    return _start(lambda: {"markdown": ctx.llm([{"role": "user", "content": prompt}], max_tokens=3500, temperature=0.3)})


class ProposeIn(BaseModel):
    kind: str
    evidence: list[dict[str, Any]]
    meta: dict[str, Any] = Field(default_factory=dict)


@app.post("/api/fix/propose")
def propose(body: ProposeIn, request: Request):
    if body.kind not in fixes.GENERATORS:
        raise HTTPException(400, f"Correção desconhecida: {body.kind}")
    ctx = _ctx(request)
    return _start(lambda: {"proposals": fixes.propose(ctx, body.kind, body.evidence, body.meta)})


class ApplyIn(BaseModel):
    statements: list[str]


@app.post("/api/fix/validate")
def validate_sql(body: ApplyIn):
    return [{"sql": s, "error": fixes.validate_statement(s)} for s in body.statements]


@app.post("/api/fix/apply")
def apply_fix(body: ApplyIn, request: Request):
    ctx = _ctx(request)
    if not ctx.user_token:
        raise HTTPException(401, "Aplicar exige o login do usuário (OBO). Abra o app pelo workspace.")
    return {"results": fixes.apply(ctx, body.statements), "identity": "usuário logado"}


# ------------------------------------------------------------------ validar perguntas

class Question(BaseModel):
    question: str
    expected_sql: str = ""
    # Onde a resposta deveria buscar: tabela ou metric view (catalogo.schema.nome) ou genie:<id ou título>.
    expected_assets: list[str] = Field(default_factory=list)


class Workspace(BaseModel):
    """Onde perguntar. Vazio = workspace do app com o login de quem abriu. Com host e token = outro workspace
    (o de consumo), com a identidade dona do token. O token nunca é salvo."""
    host: str = ""
    token: str = ""


class ValidateIn(BaseModel):
    target: str = "one"  # one = Genie One; agent = um Genie Agent; ambos = os dois, lado a lado
    space_id: str = ""
    workspace: Workspace = Field(default_factory=Workspace)
    questions: list[Question]
    scope: list[dict[str, str]] = Field(default_factory=list)
    scope_spaces: list[str] = Field(default_factory=list)
    save: bool = True


def _norm_val(v: Any) -> str:
    if v is None:
        return "∅"
    s = str(v).strip()
    try:
        d = Decimal(s)
        return format(d.quantize(Decimal("0.01")), "f")
    except (InvalidOperation, ValueError):
        return s.lower()


def _compare(expected: list[list[Any]], got: list[list[Any]]) -> tuple[str, str]:
    if not expected and not got:
        return "igual", "Ambos sem linhas."
    if len(expected) == 1 and len(got) == 1 and len(expected[0]) == 1:
        try:
            e = Decimal(str(expected[0][0]))
            cells = []
            for c in got[0]:
                try:
                    cells.append(Decimal(str(c)))
                except (InvalidOperation, ValueError):
                    pass
            for g in cells:
                if e == g or (e != 0 and abs((g - e) / e) <= Decimal("0.01")):
                    return "igual", f"Valor {g} confere com o esperado ({e})."
            if cells:
                return "diferente", f"Genie respondeu {cells[0]}; o esperado é {e}."
        except (InvalidOperation, ValueError, IndexError):
            pass
    ne = sorted(tuple(sorted(_norm_val(x) for x in r)) for r in expected)
    ng = sorted(tuple(sorted(_norm_val(x) for x in r)) for r in got)
    if ne == ng:
        return "igual", f"{len(ne)} linha(s) idênticas."
    # Genie as vezes traz colunas extras: aceita se cada linha esperada estiver contida na do Genie.
    if len(ne) == len(ng) and all(set(a) <= set(b) for a, b in zip(ne, ng)):
        return "igual", f"{len(ne)} linha(s) conferem (Genie trouxe colunas a mais)."
    return "diferente", f"Esperado {len(ne)} linha(s), Genie trouxe {len(ng)}; os valores não batem."


def _ask_genie(ctx: Ctx, space_id: str, question: str) -> dict[str, Any]:
    base = f"/api/2.0/genie/spaces/{space_id}"
    start = ctx.api("POST", f"{base}/start-conversation", json={"content": question})
    conv = start.get("conversation_id") or start.get("conversation", {}).get("id")
    msg = start.get("message_id") or start.get("message", {}).get("id")
    deadline = time.time() + 150
    m: dict[str, Any] = {}
    while time.time() < deadline:
        m = ctx.api("GET", f"{base}/conversations/{conv}/messages/{msg}")
        if m.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
            break
        time.sleep(3)
    out: dict[str, Any] = {"status": m.get("status"), "sql": "", "text": "", "rows": None}
    for att in m.get("attachments") or []:
        if att.get("text"):
            out["text"] = att["text"].get("content", "")
        if att.get("query"):
            out["sql"] = att["query"].get("query", "")
            try:
                qr = ctx.api("GET", f"{base}/conversations/{conv}/messages/{msg}/attachments/"
                                    f"{att['attachment_id']}/query-result")
                out["rows"] = (qr.get("statement_response", {}).get("result", {}) or {}).get("data_array") or []
            except DatabricksError as e:
                out["text"] += f" (sem resultado: {e.message[:120]})"
    if m.get("error"):
        out["text"] = str(m["error"])[:300]
    return out


def _agent_one(ctx: Ctx, space_id: str, item: Question) -> dict[str, Any]:
    r: dict[str, Any] = {"question": item.question, "expected_sql": item.expected_sql, "target": "agent"}
    try:
        g = _ask_genie(ctx, space_id, item.question)
        r.update(genie_sql=g["sql"], genie_text=g["text"], genie_status=g["status"])
        if not item.expected_sql.strip():
            r.update(verdict="sem_gabarito", detail="Sem SQL esperado: revise a resposta manualmente.")
        elif g["rows"] is None:
            r.update(verdict="sem_sql", detail="O Genie não gerou SQL para a pergunta.")
        else:
            exp = ctx.sql(item.expected_sql.strip().rstrip(";"))
            exp_rows = [list(x.values()) for x in exp]
            r["verdict"], r["detail"] = _compare(exp_rows, g["rows"])
    except DatabricksError as e:
        r.update(verdict="erro", detail=e.message[:300])
    return r


def _validate_one(ctx: Ctx, item: Question, scope: list[dict[str, str]], scope_spaces: set[str],
                  target: Target | None = None) -> dict[str, Any]:
    """No Genie One, o teste é da Ontology: ele achou o asset certo, a fonte é oficial e, se houver gabarito, o valor confere."""
    r: dict[str, Any] = {"question": item.question, "expected_sql": item.expected_sql,
                         "expected_assets": item.expected_assets, "target": "one"}
    try:
        ans = GenieOne(ctx, target).ask(item.question)
        if ans.get("conversation_id"):
            _own_convs.add(ans["conversation_id"])
        r.update(conversation_id=ans.get("conversation_id", ""), workspace=ans.get("workspace", ""))
        srcs = genie_one.enrich(ctx, genie_one.sources(ans, scope, scope_spaces))
        assets = genie_one.match_assets(item.expected_assets, srcs)
        r.update(genie_text=ans["text"], genie_status=ans["status"], deep_link=ans["deep_link"],
                 genie_sql="\n\n".join(q["sql"] for q in ans["queries"] if q["sql"]),
                 sources=srcs, source_flag=genie_one.source_flag(srcs), assets=assets,
                 official=genie_one.official(srcs, assets))
        candidates = [q["rows"] for q in ans["queries"] if q.get("rows")] + ans["tables_md"]
        destaque = genie_one.headline_numbers(ans["text"])
        value, vdetail = None, ""
        if item.expected_sql.strip():
            exp_rows = [list(x.values()) for x in ctx.sql(item.expected_sql.strip().rstrip(";"))]
            # Valor único: vale o número que o Genie One afirma em destaque, não um número qualquer das tabelas auxiliares.
            if len(exp_rows) == 1 and len(exp_rows[0]) == 1 and destaque:
                candidates = [[destaque]]
            if candidates:
                verdicts = [_compare(exp_rows, c) for c in candidates]
                value, vdetail = next((v for v in verdicts if v[0] == "igual"), verdicts[0])
            else:
                value, vdetail = "sem_sql", "Não chegou a um número (pode ter pedido esclarecimento)."
        r["value_verdict"] = value
        used = [a for a in assets if a["used"]]
        # Page esperada é definição, não fonte de dados: a falta dela não é "buscou no lugar errado".
        pages_esp = [a for a in assets if str(a.get("asset", "")).lower().startswith("page:")]
        dados_esp = [a for a in assets if a not in pages_esp]
        pages_faltou = [a for a in pages_esp if not a["used"]]
        dados_ok = not dados_esp or any(a["used"] for a in dados_esp)
        got = ", ".join(s["label"].split(".")[-1] for s in srcs if s["type"] in ("tabela", "agente")) or "nenhuma fonte de dados"
        esclareceu = not destaque and caminhos.pediu_esclarecimento(ans.get("text", ""), None)
        parts = []
        if assets:
            if used:
                parts.append("Usou " + ", ".join(a["label"] + (f" (pelo agente {a['via']})" if a["via"] else "") for a in used) + ".")
            if pages_faltou:
                parts.append(f"A Page {', '.join(chr(34) + a['label'] + chr(34) for a in pages_faltou)} não foi citada; "
                             f"ele usou {got}.")
            if dados_esp and not dados_ok:
                parts.append(f"Esperava {', '.join(a['label'] for a in dados_esp)}; usou {got}.")
        if esclareceu:
            parts.append("O Genie One devolveu uma pergunta em vez de responder: falta contexto (período, área ou "
                         "definição) que uma Page ou a instrução do workspace pode dar.")
        deprecated = [s["label"].split(".")[-1] for s in srcs if s.get("cert") == "deprecated"]
        if deprecated:
            parts.append("Também consultou tabela depreciada: " + ", ".join(deprecated) + ".")
        if vdetail:
            parts.append(vdetail)
        if not assets and value is None:
            verdict = "sem_gabarito"
            parts.append("Sem asset esperado nem SQL: revise a resposta manualmente.")
        elif esclareceu:
            verdict = "pediu_esclarecimento"
        elif dados_esp and not dados_ok:
            verdict = "fonte_errada"
        elif value in ("diferente", "sem_sql"):
            verdict = value
        elif pages_faltou:
            verdict = "page_nao_citada"
        elif value in ("diferente", "sem_sql"):
            verdict = value
        elif not r["official"]:
            verdict = "sem_fonte_oficial"
            parts.append("A fonte não é certificada nem o Genie Agent esperado: o Genie One escolheu por conta própria.")
        else:
            verdict = "igual"
        r.update(verdict=verdict, detail=" ".join(parts))
    except DatabricksError as e:
        r.update(verdict="erro", detail=e.message[:300])
    return r


@app.post("/api/validate")
def validate(body: ValidateIn, request: Request):
    ctx = _ctx(request)
    qs = [x for x in body.questions if x.question.strip()][:15]
    if not qs:
        raise HTTPException(400, "Informe ao menos uma pergunta.")
    if body.target in ("agent", "ambos") and not body.space_id:
        raise HTTPException(400, "Escolha o Genie Agent.")
    try:
        target = Target(ctx, body.workspace.host, body.workspace.token)
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    if body.target in ("agent", "ambos") and target.remote:
        raise HTTPException(400, "O Genie Agent é testado no workspace do app; para o workspace de consumo, use o Genie One.")
    jid_holder: dict[str, str] = {}
    partial: list[dict[str, Any]] = []

    def publish(res: dict[str, Any]) -> None:
        """Resultado parcial: a tela mostra cada pergunta assim que ela termina."""
        partial.append(res)
        if jid_holder.get("id") in _jobs:
            _jobs[jid_holder["id"]]["partial"] = list(partial)

    def summary(results: list[dict[str, Any]]) -> dict[str, Any]:
        ok = len([r for r in results if r.get("verdict") == "igual"])
        graded = len([r for r in results if r.get("verdict") in
                      ("igual", "diferente", "sem_sql", "fonte_errada", "sem_fonte_oficial", "page_nao_citada",
                       "pediu_esclarecimento")])
        with_assets = [r for r in results if r.get("assets")]
        with_value = [r for r in results if r.get("value_verdict")]
        out = {"results": results, "accuracy": round(100 * ok / graded) if graded else None, "target": body.target,
               "workspace": target.label(),
                "assets_ok": len([r for r in with_assets if any(a["used"] for a in r["assets"])]),
                "assets_total": len(with_assets),
                "official_ok": len([r for r in results if r.get("official")]),
                "value_ok": len([r for r in with_value if r["value_verdict"] == "igual"]),
                "value_total": len(with_value)}
        agents = [r["agent"] for r in results if r.get("agent")]
        if agents:
            a_ok = len([a for a in agents if a.get("verdict") == "igual"])
            a_graded = len([a for a in agents if a.get("verdict") in ("igual", "diferente", "sem_sql")])
            out["agent_accuracy"] = round(100 * a_ok / a_graded) if a_graded else None
        return out

    def run_one():
        done = [0]
        spaces = set(body.scope_spaces)

        def one(item: Question):
            res = _validate_one(ctx, item, body.scope, spaces, target)
            if body.target == "ambos":
                res["agent"] = _agent_one(ctx, body.space_id, item)
            publish(res)
            done[0] += 1
            if jid_holder.get("id") in _jobs:
                _jobs[jid_holder["id"]]["progress"] = f"{done[0]} de {len(qs)} respondida(s) pelo Genie One"
            return res

        with cf.ThreadPoolExecutor(max_workers=3) as pool:
            return summary(list(pool.map(one, qs)))

    def run():
        results = []
        for i, item in enumerate(qs, 1):
            if jid_holder.get("id") in _jobs:
                _jobs[jid_holder["id"]]["progress"] = f"Pergunta {i} de {len(qs)}"
            r = _agent_one(ctx, body.space_id, item)
            results.append(r)
            publish(r)
        return summary(results)

    def run_and_save():
        out = run_one() if body.target in ("one", "ambos") else run()
        if body.save and history.enabled():
            # Igual ao scan: falha ao salvar não derruba a validação.
            try:
                out["_history"] = history.save_validation(
                    ctx, body.target, body.space_id if body.target in ("agent", "ambos") else "",
                    [s.get("schema", "") for s in body.scope], out)
            except Exception as e:  # noqa: BLE001
                out["_history"] = {"error": f"A validação não foi salva no histórico: {type(e).__name__}: {e}"}
        return out

    res = _start(run_and_save)
    jid_holder["id"] = res["job_id"]
    return res


class ConsumoIn(BaseModel):
    workspace: Workspace = Field(default_factory=Workspace)
    scope_catalogs: list[str] = Field(default_factory=list)


@app.post("/api/consumo")
def consumo_check(body: ConsumoIn, request: Request):
    ctx = _ctx(request)
    try:
        Target(ctx, body.workspace.host, body.workspace.token)
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    cats = [c for c in body.scope_catalogs if re.match(r"^[\w\-]+$", c)][:50]
    return _start(lambda: consumo.run(ctx, body.workspace.host, body.workspace.token, cats, _app_conversations()))


class Term(BaseModel):
    term: str
    question: str = ""
    expected: str = ""  # título da Page ou catalogo.schema.ativo esperado


class TermsIn(BaseModel):
    terms: list[Term]
    scope: list[dict[str, str]] = Field(default_factory=list)
    scope_domains: list[dict[str, str]] = Field(default_factory=list)
    domain_parents: dict[str, str] = Field(default_factory=dict)
    workspace: Workspace = Field(default_factory=Workspace)


@app.post("/api/terms")
def terms_check(body: TermsIn, request: Request):
    ctx = _ctx(request)
    try:
        Target(ctx, body.workspace.host, body.workspace.token)
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    items = [t.model_dump() for t in body.terms]
    return _start(lambda: termos.run(ctx, items, body.scope, body.workspace.host, body.workspace.token,
                                     body.scope_domains[:50], dict(list(body.domain_parents.items())[:5000])))


class Agente(BaseModel):
    space_id: str
    title: str = ""
    nota: str = ""


class TextosIn(BaseModel):
    agentes: list[Agente]
    regras: str = ""
    assunto: str = ""
    skill: str = ""


@app.post("/api/caminhos/textos")
def caminhos_textos(body: TextosIn):
    """Rascunho das instruções do workspace, das recomendações e da Skill. Não grava nada no workspace."""
    try:
        return caminhos.gerar([a.model_dump() for a in body.agentes[:30]], body.regras[:12000],
                              body.assunto[:200], body.skill[:60])
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)


class CaminhosIn(BaseModel):
    pergunta: str
    esperado_sql: str = ""
    modos: list[str] = Field(default_factory=lambda: ["livre", "recomendado"])
    repeticoes: int = 1
    canal: str = "chat"  # chat = passo a passo (serviço da CLI); mcp = o caminho do Claude
    textos: TextosIn
    workspace: Workspace = Field(default_factory=Workspace)
    scope: list[dict[str, str]] = Field(default_factory=list)
    scope_spaces: list[str] = Field(default_factory=list)


@app.post("/api/caminhos")
def caminhos_run(body: CaminhosIn, request: Request):
    ctx = _ctx(request)
    if len(body.pergunta.strip()) < 3:
        raise HTTPException(400, "Escreva a pergunta.")
    try:
        target = Target(ctx, body.workspace.host, body.workspace.token)
        t = body.textos
        textos = caminhos.gerar([a.model_dump() for a in t.agentes[:30]], t.regras[:12000], t.assunto[:200], t.skill[:60])
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    nomes = {a.space_id: a.title for a in t.agentes}
    jid_holder: dict[str, str] = {}

    def partial(runs: list[dict[str, Any]]) -> None:
        if jid_holder.get("id") in _jobs:
            j = _jobs[jid_holder["id"]]
            j["partial"] = runs
            j["progress"] = f"{len([r for r in runs if r['status'] in ('ok', 'erro')])} de {len(runs)} rodada(s)"

    res = _start(lambda: caminhos.run(ctx, target, body.pergunta.strip()[:2000], body.esperado_sql, body.modos,
                                      body.repeticoes, textos, "mcp" if body.canal == "mcp" else "chat",
                                      body.scope, set(body.scope_spaces), nomes, partial, _own_convs.add))
    jid_holder["id"] = res["job_id"]
    return res


@app.get("/api/pages")
def list_pages(request: Request, q: str = ""):
    """Pages para marcar como esperadas na validação. A conta pode ter milhares, então a busca vai pela
    própria Unity Ontology (ontology_search do MCP do Genie One): devolve as Pages que o Genie One acharia."""
    q = q.strip()[:200]
    if len(q) < 2:
        return {"items": []}
    ctx = _ctx(request)
    try:
        res = genie_one.GenieOne(ctx, genie_one.Target(ctx)).search(q, q, 12)
    except DatabricksError as e:
        return {"items": [], "error": f"{e.status} {e.message[:200]}"}
    out, vistos = [], set()
    for p in res.get("pages") or []:
        t = p.get("display_name") or p.get("name") or ""
        if t and t.lower() not in vistos:
            vistos.add(t.lower())
            out.append({"id": p.get("name") or "", "title": t, "domain": "", "description": (p.get("description") or "")[:160]})

    # A busca não traz o Domain; a API de Pages traz (para distinguir duas Pages com o mesmo nome).
    def detalhe(it):
        if not it["id"].startswith("pages/"):
            return
        try:
            d = ctx.api("GET", f"/api/2.0/knowledge/{it['id']}")
        except DatabricksError:
            return
        dom = str(d.get("domain") or "")
        it["domain"] = "" if termos._sem_dominio(dom) else dom
        it["description"] = it["description"] or (d.get("description") or "")[:160]

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(detalhe, out))
    return {"items": out}


class RelatorioIn(BaseModel):
    anterior: dict | None = None
    scan: dict | None = None
    consumo: dict | None = None
    termos: dict | None = None
    validacao: dict | None = None


@app.post("/api/relatorio")
def relatorio_gerar(body: RelatorioIn):
    if not (body.scan or body.consumo or body.termos or body.validacao):
        raise HTTPException(400, "Rode ao menos o scan para gerar o relatório.")
    n = sum(len((x or {}).get(k) or []) for x, k in ((body.scan, "checks"), (body.consumo, "checks"),
                                                      (body.termos, "results"), (body.validacao, "results")))
    if n > 600:
        raise HTTPException(400, "Resultados demais para um relatório.")
    try:
        return relatorio.gerar(body.scan, body.consumo, body.termos, body.validacao, anterior=body.anterior)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise HTTPException(400, "Os resultados enviados não estão no formato do app: rode as abas de novo.") from None


@app.get("/api/spaces")
def list_spaces(request: Request):
    try:
        out = _ctx(request).api("GET", "/api/2.0/genie/spaces", params={"page_size": 100})
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    return [{"space_id": s["space_id"], "title": s.get("title", "")} for s in out.get("spaces", [])]


# ------------------------------------------------------------------ projetos de avaliação

class ProjetoIn(BaseModel):
    name: str
    mode: str
    description: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    visibility: str = "private"


class ProjetoPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    config: dict[str, Any] | None = None
    visibility: str | None = None


_rodando: set[str] = set()


class ExecutarIn(BaseModel):
    workspace: Workspace = Field(default_factory=Workspace)


def _proj(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except projetos.ProjetoError as e:
        raise HTTPException(e.status, e.message)
    except history.HistoryError as e:
        raise HTTPException(e.status, e.message)


def _ferramentas(ctx: Ctx, ws: Workspace, scope_spaces_ref: list[set[str]] | None = None) -> projetos.Ferramentas:
    t = Target(ctx, ws.host, ws.token)

    def listar() -> list[dict[str, Any]]:
        out, token = [], None
        for _ in range(20):
            d = t.api("GET", "/api/2.0/genie/spaces", params={"page_size": 100, **({"page_token": token} if token else {})})
            out += d.get("spaces") or []
            token = d.get("next_page_token")
            if not token:
                break
        return out

    def detalhar(ids: list[str]) -> list[dict[str, Any]]:
        def one(sid: str):
            try:
                sp = t.api("GET", f"/api/2.0/genie/spaces/{sid}", params={"include_serialized_space": "true"})
                return {**{k: sp.get(k) for k in ("space_id", "title", "description", "create_time", "update_time")},
                        "space_id": sid, "serialized": json.loads(sp.get("serialized_space") or "{}")}
            except (DatabricksError, ValueError):
                return None
        with cf.ThreadPoolExecutor(max_workers=6) as pool:
            return [r for r in pool.map(one, ids) if r]

    def perguntar(p: dict[str, Any], scope_spaces: set[str]) -> dict[str, Any]:
        item = Question(question=p["question"], expected_sql=p.get("expected_sql") or "",
                        expected_assets=p.get("expected_assets") or [])
        return _validate_one(ctx, item, [], scope_spaces, t)

    return projetos.Ferramentas(
        listar, detalhar, perguntar,
        scan=lambda schemas, spaces: checks.run_scan(ctx, schemas, {}, spaces, _app_conversations()),
        consumo=lambda: consumo.run(ctx, ws.host, ws.token, []),
        raw_re=checks.RAW_RE)


@app.get("/api/projetos")
def projetos_list(request: Request):
    ctx = _ctx(request)
    return {"onde": projetos.onde(), "modos": projetos.MODOS, "items": _proj(lambda: projetos.listar(ctx))}


@app.post("/api/projetos")
def projetos_create(body: ProjetoIn, request: Request):
    ctx = _ctx(request)
    return _proj(lambda: projetos.criar(ctx, body.name, body.mode, body.description, body.config, body.visibility))


@app.get("/api/projetos/{pid}")
def projetos_get(pid: str, request: Request):
    ctx = _ctx(request)
    return _proj(lambda: projetos.obter(ctx, pid))


@app.patch("/api/projetos/{pid}")
def projetos_patch(pid: str, body: ProjetoPatch, request: Request):
    ctx = _ctx(request)
    return _proj(lambda: projetos.atualizar(ctx, pid, body.name, body.description, body.config, body.visibility))


@app.delete("/api/projetos/{pid}")
def projetos_delete(pid: str, request: Request):
    ctx = _ctx(request)
    _proj(lambda: projetos.excluir(ctx, pid))
    return {"ok": True}


@app.get("/api/projetos/{pid}/execucoes/{rid}")
def projetos_run_get(pid: str, rid: str, request: Request):
    ctx = _ctx(request)
    return _proj(lambda: projetos.execucao(ctx, pid, rid))


@app.post("/api/projetos/{pid}/executar")
def projetos_run(pid: str, body: ExecutarIn, request: Request):
    ctx = _ctx(request)
    proj = _proj(lambda: projetos.obter(ctx, pid))
    if not proj["mine"]:
        # A execução pergunta com o login de quem executa e fica gravada no projeto: só o dono executa.
        raise HTTPException(403, "Só quem criou o projeto executa a avaliação. Peça ao dono ou crie um projeto seu com o mesmo escopo.")
    with _jobs_lock:
        if pid in _rodando:
            raise HTTPException(409, "Este projeto já está sendo executado. Espere terminar.")
        _rodando.add(pid)
    p = {"id": pid, "mode": proj["mode"], "config": proj["config"]}
    host_cfg = proj["config"].get("workspace_host") or ""
    ws = body.workspace if (body.workspace.host or not host_cfg) else Workspace(host=host_cfg, token=body.workspace.token)
    try:
        f = _ferramentas(ctx, ws)
    except DatabricksError as e:
        _rodando.discard(pid)
        raise HTTPException(e.status, e.message)
    jid_holder: dict[str, str] = {}

    def prog(s: str) -> None:
        if jid_holder.get("id") in _jobs:
            _jobs[jid_holder["id"]]["progress"] = s

    def run():
        time.sleep(0.3)  # o id do trabalho já está no jid_holder quando o progresso começa
        try:
            res = projetos.executar(ctx, p, f, prog)
        finally:
            _rodando.discard(pid)
        for q_ in res["result"].get("perguntas") or []:
            if q_.get("conversation_id"):
                _own_convs.add(q_["conversation_id"])
        anterior = (proj.get("historico") or [None])[-1]
        r = projetos.salvar_execucao(ctx, pid, res)
        return {**r, "delta": projetos.comparar(res["summary"], anterior), "anterior": anterior}

    res = _start(run)
    jid_holder["id"] = res["job_id"]
    return res


# ------------------------------------------------------------------ scans anteriores

def _history_call(fn: Callable[[], Any]) -> Any:
    if not history.enabled():
        raise HTTPException(404, "Histórico desligado: o app não tem o recurso Lakebase.")
    try:
        return fn()
    except history.HistoryError as e:
        raise HTTPException(e.status, e.message)
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)


@app.get("/api/scans")
def scans_list(request: Request):
    if not history.enabled():
        return {"enabled": False, "items": []}
    ctx = _ctx(request)
    try:
        return {"enabled": True, "items": history.list_for(ctx)}
    except Exception as e:  # noqa: BLE001 - a UI mostra o motivo no lugar da lista
        return {"enabled": True, "items": [], "error": f"{type(e).__name__}: {getattr(e, 'message', e)}"}


@app.get("/api/scans/{scan_id}")
def scans_get(scan_id: int, request: Request):
    ctx = _ctx(request)
    return _history_call(lambda: history.get(ctx, scan_id))


class VisibilityIn(BaseModel):
    visibility: str


@app.patch("/api/scans/{scan_id}")
def scans_visibility(scan_id: int, body: VisibilityIn, request: Request):
    ctx = _ctx(request)
    return _history_call(lambda: history.set_visibility(ctx, scan_id, body.visibility))


@app.delete("/api/scans/{scan_id}")
def scans_delete(scan_id: int, request: Request):
    ctx = _ctx(request)
    _history_call(lambda: history.delete(ctx, scan_id))
    return {"deleted": scan_id}


@app.get("/api/validations")
def validations_list(request: Request):
    if not history.enabled():
        return {"enabled": False, "items": []}
    ctx = _ctx(request)
    try:
        return {"enabled": True, "items": history.list_validations(ctx)}
    except Exception as e:  # noqa: BLE001 - a UI mostra o motivo no lugar da lista
        return {"enabled": True, "items": [], "error": f"{type(e).__name__}: {getattr(e, 'message', e)}"}


@app.get("/api/validations/{vid}")
def validations_get(vid: int, request: Request):
    ctx = _ctx(request)
    return _history_call(lambda: history.get_validation(ctx, vid))


app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(APP_DIR, "static", "index.html"))
