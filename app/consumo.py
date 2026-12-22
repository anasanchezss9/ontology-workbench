"""
Prontidão do workspace de consumo: o workspace de onde o negócio pergunta ao Genie One (pela interface ou
pelo MCP, de um cliente como o Claude). Pode ser o próprio workspace do app ou outro, informado com host e
token. Com o token de uma persona (um diretor de teste), a resposta mostra o que essa pessoa enxerga.

Por que existe: a camada aprendida da Unity Ontology (snippets) vem do uso e dos ativos de cada workspace,
e a configuração do Genie One (instruções do workspace, Genie Agents compartilhados) também. Um workspace
isolado, só de consumo, começa sem nada disso. O conhecimento modelado no Unity Catalog (Pages, Domains,
Metric Views, comentários, certificação) acompanha o metastore, desde que o workspace enxergue o catálogo.

Os checks C1 a C7 ficam fora da nota das 6 camadas: são um painel à parte, com nota própria.
"""

from __future__ import annotations

import base64
import concurrent.futures as cf
import re
import time
from typing import Any

from checks import RAW_RE, _trace_table, channel_label, client_label
from core import Ctx, DatabricksError, ident, q
from genie_one import GenieOne, Target

INSTRUCTIONS_PATH = "/Workspace/.genie_workspace_instructions.md"
INSTRUCTIONS_LIMIT = 20000
MAX_CATALOGS = 40


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _ok(cid: str, title: str, practice: str, score: float | None, summary: str,
        evidence: list[dict[str, str]] | None = None, how: str = "") -> dict[str, Any]:
    if score is None:
        status = "sem_acesso"
    elif score >= 0.999:
        status = "ok"
    elif score > 0:
        status = "parcial"
    else:
        status = "falha"
    return {"id": cid, "title": title, "practice": practice, "score": score, "status": status,
            "summary": summary, "evidence": (evidence or [])[:200], "how": how}


def _whoami(t: Target) -> str:
    try:
        me = t.api("GET", "/api/2.0/preview/scim/v2/Me")
        return me.get("userName") or me.get("displayName") or ""
    except DatabricksError:
        return ""


def _mcp(ctx: Ctx, t: Target) -> tuple[dict[str, Any], str]:
    try:
        g = GenieOne(ctx, t)
        tools = g.tools()
        org = g.org_id
    except DatabricksError as e:
        msg = e.message
        hint = ("Dê EXECUTE em system.ai.genie_one_mcp (e USE CATALOG system, USE SCHEMA system.ai) ao grupo "
                "dos diretores, confirme o Genie One ligado no workspace e, no cliente OAuth, o escopo ai-gateway.")
        return _ok("C1", "MCP do Genie One responde", "O cliente (Claude, Cursor, um agente) chega ao Genie One "
                   "pelo endpoint gerenciado system.ai.genie_one_mcp, com o login de quem pergunta.", 0,
                   f"O MCP não respondeu: {msg[:220]}", how=hint), ""
    onto = [x for x in tools if x.startswith("ontology_")]
    evid = [{"objeto": x, "detalhe": "ferramenta exposta pelo MCP"} for x in tools]
    summ = (f"O MCP respondeu com {len(tools)} ferramenta(s): "
            f"{'inclui' if onto else 'não inclui'} as da Unity Ontology ({', '.join(onto) or 'nenhuma'}).")
    return _ok("C1", "MCP do Genie One responde", "O cliente (Claude, Cursor, um agente) chega ao Genie One pelo "
               "endpoint gerenciado system.ai.genie_one_mcp, com o login de quem pergunta.",
               1.0 if "genie_ask" in tools else 0.5, summ, evid,
               how="Confirme no cliente que a URL é /ai-gateway/mcp-services/system.ai.genie_one_mcp; o endpoint "
                   "Beta /api/2.0/mcp/genie deixou de funcionar em 30/11/2026."), org


def _instructions(t: Target) -> dict[str, Any]:
    title = "Instruções do Genie One neste workspace"
    practice = ("As instruções do workspace (/Workspace/.genie_workspace_instructions.md, Can View para todos) "
                "são do workspace: o de consumo precisa ter o próprio arquivo.")
    try:
        t.api("GET", "/api/2.0/workspace/get-status", params={"path": INSTRUCTIONS_PATH})
    except DatabricksError as e:
        if e.status == 404 or "doesn't exist" in e.message or "RESOURCE_DOES_NOT_EXIST" in e.message:
            return _ok("C2", title, practice, 0,
                       "O arquivo de instruções não existe neste workspace (ou a identidade testada não consegue "
                       "lê-lo, e aí ele é ignorado sem aviso).",
                       how="Gere o rascunho na aba Caminhos (a partir dos Genie Agents oficiais e das regras do negócio), "
                           "leve o arquivo pela esteira junto com os Genie Agents e compartilhe com o grupo users "
                           "(Can View). Regras de formato, período fiscal, LGPD e quando pedir a área do termo.")
        return _ok("C2", title, practice, None, f"Não deu para conferir: {e.message[:200]}")
    size = None
    try:
        ex = t.api("GET", "/api/2.0/workspace/export", params={"path": INSTRUCTIONS_PATH, "format": "AUTO"})
        size = len(base64.b64decode(ex.get("content") or "").decode("utf-8", "ignore"))
    except (DatabricksError, ValueError):
        pass
    if size is not None and size > INSTRUCTIONS_LIMIT:
        return _ok("C2", title, practice, 0.5,
                   f"O arquivo existe, mas tem {fmt(size)} caracteres; o limite é {fmt(INSTRUCTIONS_LIMIT)}.",
                   how="Enxugue: o que é regra de dado vai para comentários, Metric Views e Pages.")
    extra = f" ({fmt(size)} caracteres)" if size is not None else ""
    return _ok("C2", title, practice, 1.0, f"O arquivo existe e a identidade testada consegue lê-lo{extra}.")


def _spaces(t: Target) -> tuple[dict[str, Any], list[dict[str, str]]]:
    title = "Genie Agents ao alcance de quem pergunta"
    practice = ("Genie Agent é objeto do workspace: o Genie One só roteia para os agentes do workspace de consumo "
                "compartilhados com quem pergunta. Sem eles, ele vai direto nas tabelas.")
    try:
        out, token, spaces = {}, None, []
        for _ in range(10):
            out = t.api("GET", "/api/2.0/genie/spaces", params={"page_size": 100, **({"page_token": token} if token else {})})
            spaces += out.get("spaces") or []
            token = out.get("next_page_token")
            if not token:
                break
    except DatabricksError as e:
        return _ok("C3", title, practice, None, f"Não deu para listar: {e.message[:200]}"), []
    sp = [{"space_id": s["space_id"], "title": s.get("title", ""), "description": s.get("description") or ""}
          for s in spaces]
    if not sp:
        return _ok("C3", title, practice, 0, "Nenhum Genie Agent visível para a identidade testada neste workspace.",
                   how="Publique os Genie Agents curados do domínio no workspace de consumo (DABs) e compartilhe "
                       "com o grupo dos diretores; certifique os oficiais."), sp
    sem_desc = [s for s in sp if not s["description"].strip()]
    evid = [{"objeto": s["title"] or s["space_id"],
             "detalhe": "sem descrição: o Genie One não sabe quando chamar" if not s["description"].strip()
             else s["description"][:140]} for s in sp]
    score = 1 - len(sem_desc) / len(sp) * 0.5
    many = len(sp) > 25
    summ = (f"{len(sp)} Genie Agent(s) visível(is); {len(sem_desc)} sem descrição."
            + (" Muitos agentes para um público de diretores: poucos e certificados roteiam melhor." if many else ""))
    return _ok("C3", title, practice, score * (0.8 if many else 1), summ, evid,
               how="A descrição diz o que o agente responde: é por ela que o Genie One escolhe. A certificação "
                   "de Genie Agents se confere na tela (sem API pública lida pelo app)."), sp


def _catalogs(t: Target, scope_catalogs: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    try:
        cats = t.api("GET", "/api/2.1/unity-catalog/catalogs").get("catalogs") or []
    except DatabricksError as e:
        na = _ok("C4", "O domínio curado chega a este workspace", "", None, f"Não deu para listar catálogos: {e.message[:200]}")
        return [na, _ok("C5", "Camada bruta fora do alcance de quem pergunta", "", None, "Sem a lista de catálogos.")], []
    names = {c["name"].lower() for c in cats}
    out = []
    title4 = "O domínio curado chega a este workspace"
    p4 = ("O workspace só enxerga catálogos OPEN ou ligados a ele (binding). Se o catálogo do domínio não chega, "
          "a Ontology não tem o que citar e o Genie One responde com o que sobrou.")
    if scope_catalogs:
        missing = [c for c in scope_catalogs if c.lower() not in names]
        evid = [{"objeto": c, "detalhe": "não visível neste workspace (binding ou falta de USE CATALOG)"} for c in missing]
        evid += [{"objeto": c["name"], "detalhe": f"{c.get('isolation_mode') or '?'} · visível"}
                 for c in cats if c["name"].lower() in {x.lower() for x in scope_catalogs}]
        s4 = 1 - len(missing) / len(scope_catalogs)
        out.append(_ok("C4", title4, p4, s4,
                       f"{len(scope_catalogs) - len(missing)} de {len(scope_catalogs)} catálogo(s) do escopo do scan "
                       f"visíveis para a identidade testada.", evid,
                       how="Faça o binding do catálogo curado ao workspace de consumo e dê USE CATALOG ao grupo."))
    else:
        out.append(_ok("C4", title4, p4, None, "Rode um scan para comparar o escopo com o que este workspace enxerga."))

    # Camada bruta visível: schemas com nome de bruto nos catálogos que a identidade enxerga.
    title5 = "Camada bruta fora do alcance de quem pergunta"
    p5 = ("O Genie One usa tudo o que quem pergunta enxerga. No workspace de consumo, os diretores deveriam ver só "
          "o curado: bronze, silver, staging e sandbox fora do alcance.")
    own = [c for c in cats if (c.get("catalog_type") or "") not in ("DELTASHARING_CATALOG", "SYSTEM_CATALOG")
           and c["name"] not in ("system", "samples", "hive_metastore")]
    own = sorted(own, key=lambda c: (c["name"].lower() not in {x.lower() for x in scope_catalogs}, c["name"]))[:MAX_CATALOGS]

    def schemas_of(c: dict[str, Any]) -> tuple[str, list[str], str]:
        try:
            rows = t.api("GET", "/api/2.1/unity-catalog/schemas", params={"catalog_name": c["name"]}).get("schemas") or []
            return c["name"], [r["name"] for r in rows if r["name"] != "information_schema"], ""
        except DatabricksError as e:
            return c["name"], [], e.message[:120]

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        res = list(pool.map(schemas_of, own))
    raw = [(c, s) for c, ss, _ in res for s in ss if RAW_RE.search(s)]
    total = sum(len(ss) for _, ss, _ in res)
    evid = [{"objeto": f"{c}.{s}", "detalhe": "schema com nome de camada bruta visível"} for c, s in raw]
    evid += [{"objeto": f"catálogo {c['name']}", "detalhe": "OPEN: visível em todos os workspaces do metastore"}
             for c in own if (c.get("isolation_mode") or "") == "OPEN"][:30]
    s5 = (1 - min(len(raw), total) / total) if total else None
    out.append(_ok("C5", title5, p5, s5 if not raw else min(s5 or 0, 0.5),
                   f"{len(own)} catálogo(s) próprios visíveis, {total} schema(s); {len(raw)} com nome de camada bruta"
                   + (f" (só os {MAX_CATALOGS} primeiros catálogos foram lidos)." if len(cats) > MAX_CATALOGS else "."),
                   evid,
                   how="Tire BROWSE/USE SCHEMA da bronze e da silver do grupo dos diretores, ou faça o binding só do "
                       "catálogo curado ao workspace de consumo. Catálogo OPEN aparece em todos os workspaces."))
    return out, cats


def _usage(ctx: Ctx, org_id: str) -> list[dict[str, Any]]:
    """Sinais de uso no workspace de consumo, lidos das system tables do workspace do app (são da conta)."""
    title6 = "Uso que alimenta a camada aprendida"
    p6 = ("Os snippets da Unity Ontology vêm do uso e dos ativos. Um workspace só de consumo começa praticamente "
          "vazio: o que garante a resposta lá é o conhecimento modelado (Pages, Metric Views, certificação).")
    title7 = "Respostas do Genie One por canal neste workspace"
    p7 = "De onde vêm as perguntas (interface, MCP/Claude, API) e quantas reprovadas, nos últimos 14 dias."
    if not org_id.isdigit():
        return [_ok("C6", title6, p6, None, "Não deu para descobrir o ID do workspace de consumo."),
                _ok("C7", title7, p7, None, "Não deu para descobrir o ID do workspace de consumo.")]
    out = []
    try:
        rows = ctx.sql(f"""SELECT count(*) n, count(DISTINCT executed_by) people,
                                  count_if(query_source.genie_space_id IS NOT NULL) genie
                           FROM system.query.history
                           WHERE workspace_id = '{q(org_id)}' AND start_time >= current_date() - INTERVAL 30 DAYS""")
        n, people, genie = (int(rows[0][k] or 0) for k in ("n", "people", "genie")) if rows else (0, 0, 0)
        s6 = min(1.0, genie / 500)
        out.append(_ok("C6", title6, p6, s6,
                       f"{fmt(n)} consulta(s) SQL em 30 dias neste workspace, de {people} pessoa(s); {fmt(genie)} vieram de Genie Agents.",
                       how="Pouco uso é esperado num workspace novo: não espere a Ontology aprender. Leve Pages, "
                           "Metric Views e agentes certificados pela esteira e use o Ontology Manager (saúde e "
                           "lacunas por domínio) para ver o que falta."))
    except DatabricksError as e:
        out.append(_ok("C6", title6, p6, None, f"Sem acesso a system.query.history: {e.message[:160]}"))
    try:
        table, _ = _trace_table(ctx)
        if not table:
            raise DatabricksError(404, "Tabela de traces do Unity Gateway não encontrada (GENIE_TRACE_TABLE).")
        rows = ctx.sql(f"""SELECT attributes:['databricks.genie.channel']::string channel,
                                  attributes:['databricks.actor.resource']::string actor,
                                  count(*) n, count_if(status.code = 'STATUS_CODE_ERROR') errs
                           FROM {ident(*table.split('.'))}
                           WHERE service_name IN ('Genie One', 'data-rooms') AND name = 'invoke_agent GenieOne'
                             AND attributes:workspace_id::string = '{q(org_id)}'
                             AND time >= current_timestamp() - INTERVAL 14 DAYS
                           GROUP BY ALL ORDER BY n DESC""")

        agg: dict[tuple[str, str], list[int]] = {}
        for r in rows:
            k = (channel_label(r.get("channel")), client_label(r.get("actor")))
            a = agg.setdefault(k, [0, 0])
            a[0] += int(r["n"] or 0)
            a[1] += int(r["errs"] or 0)
        total = sum(v[0] for v in agg.values())
        evid = [{"objeto": f"{ch} · {cl}", "detalhe": f"{n} resposta(s), {e} com erro"}
                for (ch, cl), (n, e) in sorted(agg.items(), key=lambda x: -x[1][0])]
        mcp = sum(v[0] for (ch, _), v in agg.items() if ch.startswith("MCP"))
        errs = sum(v[1] for v in agg.values())
        out.append(_ok("C7", title7, p7, None if not total else round(1 - errs / total, 2),
                       (f"{total} resposta(s) do Genie One em 14 dias; {mcp} pelo MCP; {errs} com erro." if total else
                        "Nenhuma resposta do Genie One registrada neste workspace em 14 dias (a preview Genie One "
                        "Tracing precisa estar ligada nele)."), evid,
                       how="Leve as perguntas reprovadas para a aba Validar, com este workspace como destino."))
    except DatabricksError as e:
        out.append(_ok("C7", title7, p7, None, e.message[:200]))
    return out


LENTO_S = 60      # p95 até aqui: nota cheia
MUITO_LENTO_S = 180


def _latencia(ctx: Ctx, org_id: str, excluir: set[str] | None = None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Tempo de resposta do Genie One no workspace, pelo Genie One Tracing: p50/p95 por canal, tempo por passo
    (chamada a Genie Agent, SQL, Skill...) e as perguntas mais lentas, com quantos Genie Agents cada uma chamou.
    Tira da conta as perguntas que o próprio app fez (validações e testes)."""
    title = "Tempo de resposta do Genie One"
    practice = ("O tempo de uma resposta é a soma dos passos: cada chamada a um Genie Agent costuma levar de 10 a 20 s, "
                "o SQL depende do warehouse. Pergunta que passa por vários agentes, ou que cai num warehouse frio, oscila.")
    if not org_id.isdigit():
        return _ok("C8", title, practice, None, "Não deu para descobrir o ID do workspace de consumo."), None
    try:
        table, _ = _trace_table(ctx)
        if not table:
            raise DatabricksError(404, "Tabela de traces do Unity Gateway não encontrada (GENIE_TRACE_TABLE).")
        t = ident(*table.split("."))
        fora = ", ".join(f"'{q(c)}'" for c in sorted(excluir or [])[:500])
        sem_app = f"AND coalesce(attributes:['gen_ai.conversation.id']::string, '') NOT IN ({fora})" if fora else ""
        # Como no L5.5: parte dos workspaces grava os turnos como 'data-rooms'; o turno do Genie One é
        # identificado pelo span raiz invoke_agent GenieOne.
        base = f"""service_name IN ('Genie One', 'data-rooms') AND attributes:workspace_id::string = '{q(org_id)}'
                   AND time >= current_timestamp() - INTERVAL 14 DAYS"""
        raizes = f"""SELECT trace_id FROM {t} WHERE {base} AND name = 'invoke_agent GenieOne'
                     AND (parent_span_id IS NULL OR parent_span_id = '') {sem_app}"""
        turnos = ctx.sql(f"""
            WITH raiz AS (
              SELECT trace_id, time, attributes:['databricks.genie.channel']::string canal,
                     attributes:['gen_ai.conversation.id']::string conv,
                     substr(attributes:['gen_ai.input.messages']::string, 1, 400) pergunta,
                     status.code st, (end_time_unix_nano - start_time_unix_nano) / 1e9 seg
              FROM {t} WHERE {base} AND name = 'invoke_agent GenieOne' AND (parent_span_id IS NULL OR parent_span_id = '') {sem_app}),
            passos AS (
              SELECT trace_id, count_if(attributes:['gen_ai.tool.name']::string = 'ask_genie_space') agentes,
                     sum(CASE WHEN attributes:['gen_ai.tool.name']::string = 'ask_genie_space'
                              THEN (end_time_unix_nano - start_time_unix_nano) / 1e9 END) seg_agentes,
                     sum(CASE WHEN attributes:['gen_ai.tool.name']::string = 'execute_sql_query'
                              THEN (end_time_unix_nano - start_time_unix_nano) / 1e9 END) seg_sql
              FROM {t} WHERE {base} AND name LIKE 'execute_tool %' AND trace_id IN (SELECT trace_id FROM raiz) GROUP BY trace_id)
            SELECT r.*, coalesce(p.agentes, 0) agentes, coalesce(p.seg_agentes, 0) seg_agentes, coalesce(p.seg_sql, 0) seg_sql
            FROM raiz r LEFT JOIN passos p USING (trace_id)""")
        ferramentas = ctx.sql(f"""
            SELECT attributes:['gen_ai.tool.name']::string passo, count(*) n,
                   percentile_approx((end_time_unix_nano - start_time_unix_nano) / 1e9, 0.5) p50,
                   percentile_approx((end_time_unix_nano - start_time_unix_nano) / 1e9, 0.95) p95,
                   count_if(status.code = 'STATUS_CODE_ERROR') erros
            FROM {t} WHERE {base} AND name LIKE 'execute_tool %'
              AND trace_id IN ({raizes})
            GROUP BY 1 ORDER BY n DESC LIMIT 12""")
    except DatabricksError as e:
        return _ok("C8", title, practice, None, e.message[:200]), None
    return _avaliar_latencia(turnos, ferramentas, title, practice)


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))], 1)


def _avaliar_latencia(turnos: list[dict[str, Any]], ferramentas: list[dict[str, Any]], title: str,
                      practice: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Separado da consulta para testar sem workspace."""
    f = lambda v: float(v or 0)  # noqa: E731
    seg = [f(r["seg"]) for r in turnos]
    if not seg:
        return _ok("C8", title, practice, None, "Nenhuma resposta do Genie One registrada neste workspace em 14 dias "
                   "(o preview Genie One Tracing precisa estar ligado nele)."), None
    por_canal: dict[str, list[dict[str, Any]]] = {}
    for r in turnos:
        por_canal.setdefault(channel_label(r.get("canal")), []).append(r)
    canais = sorted(({"canal": c, "perguntas": len(rs), "p50": _pct([f(x["seg"]) for x in rs], .5),
                      "p95": _pct([f(x["seg"]) for x in rs], .95)} for c, rs in por_canal.items()),
                    key=lambda x: -x["perguntas"])
    por_agentes: dict[str, list[float]] = {}
    for r in turnos:
        k = "nenhum" if not int(r["agentes"] or 0) else "1" if int(r["agentes"]) == 1 else "2 ou mais"
        por_agentes.setdefault(k, []).append(f(r["seg"]))
    agentes = [{"agentes": k, "perguntas": len(v), "p50": _pct(v, .5), "p95": _pct(v, .95)}
               for k, v in sorted(por_agentes.items(), key=lambda x: ["nenhum", "1", "2 ou mais"].index(x[0]))]
    lentas = sorted(turnos, key=lambda r: -f(r["seg"]))[:8]
    lentas = [{"quando": str(r.get("time") or "")[:16], "canal": channel_label(r.get("canal")),
               "segundos": round(f(r["seg"]), 1), "agentes": int(r["agentes"] or 0),
               "seg_agentes": round(f(r["seg_agentes"]), 1), "seg_sql": round(f(r["seg_sql"]), 1),
               "erro": r.get("st") == "STATUS_CODE_ERROR", "conversa": r.get("conv") or "",
               "pergunta": _texto_pergunta(r.get("pergunta") or "")} for r in lentas]
    passos = [{"passo": r["passo"], "chamadas": int(r["n"] or 0), "p50": round(f(r["p50"]), 1),
               "p95": round(f(r["p95"]), 1), "erros": int(r["erros"] or 0)} for r in ferramentas if r.get("passo")]
    p50, p95 = _pct(seg, .5), _pct(seg, .95)
    score = 1.0 if p95 <= LENTO_S else max(0.0, round(1 - (p95 - LENTO_S) / (MUITO_LENTO_S - LENTO_S), 2))
    multi = next((a for a in agentes if a["agentes"] == "2 ou mais"), None)
    um = next((a for a in agentes if a["agentes"] == "1"), None)
    resumo = f"{len(seg)} resposta(s) em 14 dias: metade em até {p50} s e 95% em até {p95} s."
    if multi and um:
        resumo += (f" Com 1 Genie Agent: p50 {um['p50']} s e p95 {um['p95']} s; com 2 ou mais: p50 {multi['p50']} s "
                   f"e p95 {multi['p95']} s.")
    fora = [x for x in turnos if f(x["seg"]) >= (p95 or 0)]
    if fora:
        rastreado = sum(f(x["seg_agentes"]) + f(x["seg_sql"]) for x in fora)
        total = sum(f(x["seg"]) for x in fora) or 1
        resumo += (f" Nas 5% mais lentas, {round(100 * (1 - rastreado / total))}% do tempo fica fora das chamadas a "
                   "Genie Agents e do SQL (busca, planejamento e escrita da resposta, que o trace não detalha).")
    ev = [{"objeto": f"canal {c['canal']}", "detalhe": f"{c['perguntas']} pergunta(s), p50 {c['p50']} s, p95 {c['p95']} s"}
          for c in canais]
    ev += [{"objeto": f"passo {p['passo']}", "detalhe": f"{p['chamadas']} chamada(s), p50 {p['p50']} s, p95 {p['p95']} s"
                                                         + (f", {p['erros']} com erro" if p["erros"] else "")} for p in passos[:5]]
    check = _ok("C8", title, practice, score, resumo, ev,
                how="Abra as perguntas mais lentas: se o tempo está nas chamadas a Genie Agents, a pergunta passou por "
                    "salas demais (deixe uma sala oficial por assunto e descrições que digam quando usar cada uma); se "
                    "está no SQL, olhe o warehouse (serverless, tamanho, fila) e as Metric Views. Repita a medida depois.")
    return check, {"p50": p50, "p95": p95, "perguntas": len(seg), "canais": canais, "por_agentes": agentes,
                   "passos": passos, "lentas": lentas}


def _texto_pergunta(raw: str) -> str:
    """gen_ai.input.messages vem como JSON; basta o texto da pergunta, curto."""
    m = re.search(r'"(?:content|text)"\s*:\s*"((?:[^"\\]|\\.)*)', raw or "")
    t = m.group(1) if m else raw
    return re.sub(r"\s+", " ", t.replace("\\n", " ")).strip()[:160]


def run(ctx: Ctx, ws_host: str = "", token: str = "", scope_catalogs: list[str] | None = None,
        excluir_conversas: set[str] | None = None) -> dict[str, Any]:
    t0 = time.time()
    t = Target(ctx, ws_host, token)
    who = _whoami(t)
    c1, org = _mcp(ctx, t)
    if not org:
        try:
            t.api("GET", "/api/2.0/preview/scim/v2/Me")
            org = getattr(t, "org_id", "") or ""
        except DatabricksError:
            org = ""
    checks = [c1, _instructions(t)]
    c3, spaces = _spaces(t)
    checks.append(c3)
    cat_checks, _ = _catalogs(t, scope_catalogs or [])
    checks += cat_checks
    checks += _usage(ctx, org)
    c8, latencia = _latencia(ctx, org, excluir_conversas)
    checks.append(c8)
    scored = [c["score"] for c in checks if c["score"] is not None and c["id"] not in ("C7", "C8")]
    score = round(100 * sum(scored) / len(scored)) if scored else None
    return {"workspace": t.label(), "workspace_id": org, "identity": who or ("token informado" if t.persona else ctx.user_email),
            "remote": t.remote, "persona": t.persona, "score": score, "checks": checks,
            "spaces": spaces[:100], "latencia": latencia, "elapsed_s": round(time.time() - t0, 1)}
