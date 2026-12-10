"""
Ontology Workbench: nota, diagnóstico e correção do ambiente para o Genie Ontology.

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

import checks
import fixes
import genie_one
import history
from core import LLM_ENDPOINT, WAREHOUSE_ID, Ctx, DatabricksError
from genie_one import GenieOne

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SCHEMAS = os.getenv("DEFAULT_SCHEMAS", "")
DEFAULT_SPACE = os.getenv("DEFAULT_GENIE_SPACE_ID", "")

app = FastAPI(title="Ontology Workbench")

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


def _ctx(request: Request) -> Ctx:
    # LOCAL_DEV_TOKEN so existe rodando fora do Databricks Apps (uvicorn local).
    return Ctx(request.headers.get("X-Forwarded-Access-Token") or os.getenv("LOCAL_DEV_TOKEN"),
               request.headers.get("X-Forwarded-Email", ""))


def _start(fn: Callable[[], Any]) -> dict[str, str]:
    jid = uuid.uuid4().hex[:12]
    with _jobs_lock:
        # Mantem so os 200 mais recentes.
        if len(_jobs) > 200:
            for k in sorted(_jobs, key=lambda k: _jobs[k]["t"])[:50]:
                _jobs.pop(k, None)
        _jobs[jid] = {"state": "running", "t": time.time(), "progress": ""}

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
def job(jid: str):
    j = _jobs.get(jid)
    if not j:
        raise HTTPException(404, "Trabalho não encontrado (o app pode ter reiniciado).")
    return {k: v for k, v in j.items() if k != "t"}


@app.get("/api/config")
def config(request: Request):
    return {
        "warehouse_configured": bool(WAREHOUSE_ID),
        "llm_endpoint": LLM_ENDPOINT,
        "default_schemas": [s for s in DEFAULT_SCHEMAS.split(",") if s.strip()],
        "default_space": DEFAULT_SPACE,
        "user": request.headers.get("X-Forwarded-Email", ""),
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
        res = checks.run_scan(ctx, body.schemas, body.overrides, body.spaces)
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


ANALYZE_PROMPT = """Você é especialista em Databricks e ajuda um time de dados a preparar o ambiente para o Genie Ontology,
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
5. Validar: perguntas com gabarito no Genie One, onde o Genie Ontology escolhe a fonte, conferindo número e fonte;
   revisão periódica com o dono do domínio.

Resultado do scan (JSON resumido; "impacto" diz o que o Genie Ontology perde quando o check falha):
{scan}

Respostas manuais (itens sem API): {manual}

Escreva em português do Brasil, em Markdown, sem emojis, com estas seções:
## Diagnóstico
Três a cinco frases: em que camada o ambiente está, o que mais pesa contra a qualidade das respostas e o risco principal.
## Por onde começar
Domínio e KPI piloto sugeridos a partir dos nomes das tabelas, e por quê.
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
                                   manual=json.dumps(body.manual, ensure_ascii=False) or "{}")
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


class ValidateIn(BaseModel):
    target: str = "one"  # one = Genie One (onde o Genie Ontology atua); agent = um Genie Agent
    space_id: str = ""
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


def _validate_one(ctx: Ctx, item: Question, scope: list[dict[str, str]], scope_spaces: set[str]) -> dict[str, Any]:
    """No Genie One, o teste é da Ontology: ele achou o asset certo, a fonte é oficial e, se houver gabarito, o valor confere."""
    r: dict[str, Any] = {"question": item.question, "expected_sql": item.expected_sql,
                         "expected_assets": item.expected_assets, "target": "one"}
    try:
        ans = GenieOne(ctx).ask(item.question)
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
        parts = []
        if assets:
            if used:
                parts.append("Usou " + ", ".join(a["label"] + (f" (pelo agente {a['via']})" if a["via"] else "") for a in used) + ".")
            else:
                got = ", ".join(s["label"].split(".")[-1] for s in srcs if s["type"] in ("tabela", "agente")) or "nenhuma fonte de dados"
                parts.append(f"Esperava {', '.join(a['label'] for a in assets)}; usou {got}.")
        deprecated = [s["label"].split(".")[-1] for s in srcs if s.get("cert") == "deprecated"]
        if deprecated:
            parts.append("Também consultou tabela depreciada: " + ", ".join(deprecated) + ".")
        if vdetail:
            parts.append(vdetail)
        if not assets and value is None:
            verdict = "sem_gabarito"
            parts.append("Sem asset esperado nem SQL: revise a resposta manualmente.")
        elif assets and not used:
            verdict = "fonte_errada"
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
    if body.target == "agent" and not body.space_id:
        raise HTTPException(400, "Escolha o Genie Agent.")
    jid_holder: dict[str, str] = {}

    def summary(results: list[dict[str, Any]]) -> dict[str, Any]:
        ok = len([r for r in results if r.get("verdict") == "igual"])
        graded = len([r for r in results if r.get("verdict") in
                      ("igual", "diferente", "sem_sql", "fonte_errada", "sem_fonte_oficial")])
        with_assets = [r for r in results if r.get("assets")]
        with_value = [r for r in results if r.get("value_verdict")]
        return {"results": results, "accuracy": round(100 * ok / graded) if graded else None, "target": body.target,
                "assets_ok": len([r for r in with_assets if any(a["used"] for a in r["assets"])]),
                "assets_total": len(with_assets),
                "official_ok": len([r for r in results if r.get("official")]),
                "value_ok": len([r for r in with_value if r["value_verdict"] == "igual"]),
                "value_total": len(with_value)}

    def run_one():
        done = [0]
        spaces = set(body.scope_spaces)

        def one(item: Question):
            res = _validate_one(ctx, item, body.scope, spaces)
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
            r: dict[str, Any] = {"question": item.question, "expected_sql": item.expected_sql, "target": "agent"}
            try:
                g = _ask_genie(ctx, body.space_id, item.question)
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
            results.append(r)
        return summary(results)

    def run_and_save():
        out = run_one() if body.target == "one" else run()
        if body.save and history.enabled():
            # Igual ao scan: falha ao salvar não derruba a validação.
            try:
                out["_history"] = history.save_validation(
                    ctx, body.target, body.space_id if body.target == "agent" else "",
                    [s.get("schema", "") for s in body.scope], out)
            except Exception as e:  # noqa: BLE001
                out["_history"] = {"error": f"A validação não foi salva no histórico: {type(e).__name__}: {e}"}
        return out

    res = _start(run_and_save)
    jid_holder["id"] = res["job_id"]
    return res


@app.get("/api/spaces")
def list_spaces(request: Request):
    try:
        out = _ctx(request).api("GET", "/api/2.0/genie/spaces", params={"page_size": 100})
    except DatabricksError as e:
        raise HTTPException(e.status, e.message)
    return [{"space_id": s["space_id"], "title": s.get("title", "")} for s in out.get("spaces", [])]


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
