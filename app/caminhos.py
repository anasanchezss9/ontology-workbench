"""
Caminhos do Genie One: o que muda a resposta quando a mesma pergunta vai sozinha, com as regras no texto ou
chamando uma Skill do assistente. E os textos que fazem isso: rascunho das instruções do workspace,
recomendações (o que o projeto do Claude mandaria junto) e a Skill.

Ideia e leitura do stream adaptadas do "Laboratório Genie One multissalas" (Lucas Thomaz, Field Toolbox).

Dois canais para perguntar:
- mcp:  o MCP gerenciado (system.ai.genie_one_mcp), o mesmo do Claude. É a medida oficial, mas só traz a resposta
        final e as consultas: não diz quais Genie Agents foram chamados nem se ele leu memória.
- chat: o serviço de chat que a CLI usa (/api/2.0/data-rooms/tools/onechat/responses). Não é documentado e pode
        mudar, mas devolve cada chamada de ferramenta: Genie Agents, SQL próprio, buscas e memória. Serve de
        diagnóstico do porquê.
"""

from __future__ import annotations

import json
import re
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import requests

import genie_one
from core import Ctx, DatabricksError
from genie_one import GenieOne, Target

ONECHAT = "/api/2.0/data-rooms/tools/onechat/responses"
SKILL_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MODOS = {"livre": "Só a pergunta", "recomendado": "Regras no texto", "skill": "Com a Skill"}
LIMITE_INSTRUCOES = 20000


# ------------------------------------------------------------------ textos
def _lista(agentes: list[dict[str, str]]) -> str:
    return "\n".join(f"- {a['space_id']} · {a['title']}" + (f": {a['nota']}" if a.get("nota") else "")
                     for a in agentes if a.get("space_id"))


def gerar(agentes: list[dict[str, str]], regras: str, assunto: str, skill: str) -> dict[str, Any]:
    """Os três textos a partir dos Genie Agents oficiais e das regras do negócio (mesmo formato do laboratório)."""
    skill = (skill or "").strip() or "responder-dominio"
    if not SKILL_RE.match(skill):
        raise DatabricksError(400, "O nome da Skill precisa ser minúsculo, com hífen (ex.: vendas-oficial).")
    assunto = (assunto or "").strip() or "os dados do domínio"
    regras = (regras or "").strip()
    lista = _lista(agentes)
    if not lista:
        raise DatabricksError(400, "Escolha ao menos um Genie Agent oficial.")
    rec = (f"# Recomendações para perguntas sobre {assunto}\n\n{regras}\n\n## Genie Agents oficiais (space_id)\n{lista}\n\n"
           "Use só os Genie Agents acima. Se nenhum tiver o dado, diga qual dado faltou.\n")
    skill_md = (f"---\nname: {skill}\ndescription: Responde perguntas sobre {assunto} pelos Genie Agents oficiais, "
                "com as regras do negócio, sem SQL próprio.\n---\n\n"
                f"# {assunto[:1].upper() + assunto[1:]} pelos Genie Agents oficiais\n\n"
                "Use esta skill sempre que a pergunta for sobre os dados deste domínio.\n\n## Passos\n"
                "1. Identifique qual Genie Agent oficial tem o dado (lista abaixo).\n"
                "2. Pergunte ao Genie Agent pelo space_id, com período, área e filtros explícitos.\n"
                "3. Siga as regras do negócio abaixo. Se a pergunta não disser a área ou o período e a regra exigir, pergunte.\n"
                "4. Se a conta cruzar dois Genie Agents, pergunte a cada um só o dado dele e faça a conta no final, mostrando a conta.\n"
                "5. Não escreva SQL próprio e não use tabelas, dashboards ou a camada bruta fora desses Genie Agents.\n"
                "6. Na resposta, cite o Genie Agent, o período e o valor.\n\n"
                f"{regras}\n\n## Genie Agents oficiais (space_id)\n{lista}\n")
    ws = (f"# Como responder perguntas sobre {assunto}\n\n## Onde buscar os dados\n"
          "- Responda perguntas sobre estes dados SEMPRE pelos Genie Agents oficiais abaixo, pelo space_id.\n"
          "- Não escreva SQL próprio sobre tabelas brutas ou de outras áreas.\n\n"
          f"## Genie Agents oficiais\n{lista}\n\n{regras}\n")
    avisos = []
    if len(ws) > LIMITE_INSTRUCOES:
        avisos.append(f"As instruções passam de {LIMITE_INSTRUCOES} caracteres: o que passar é ignorado sem aviso.")
    if not regras:
        avisos.append("Sem regras do negócio: os textos só apontam os Genie Agents.")
    return {"skill": skill, "recomendacoes": rec, "skill_md": skill_md, "instrucoes": ws,
            "chars": {"recomendacoes": len(rec), "skill_md": len(skill_md), "instrucoes": len(ws)},
            "skill_path": f"/Workspace/Users/<você>/.assistant/skills/{skill}/SKILL.md",
            "skill_path_ws": f"/Workspace/.assistant/skills/{skill}/SKILL.md",
            "avisos": avisos}


def texto(modo: str, pergunta: str, textos: dict[str, Any]) -> str:
    if modo == "recomendado":
        return f"{textos['recomendacoes']}\n\n## Pergunta do usuário\n{pergunta}"
    if modo == "skill":
        return f"/{textos['skill']} {pergunta}"
    return pergunta


# ------------------------------------------------------------------ stream do chat
def classificar(nome: str) -> str:
    n = (nome or "").lower()
    if n == "ask_genie_space":
        return "agente"
    if "memory" in n or n == "episode_fetch":
        return "memoria"
    if ("sql" in n or "query" in n) and "search" not in n:
        return "sql"
    if n.startswith("search") or n in ("get_asset_info", "list_assets"):
        return "busca"
    if "skill" in n or n in ("read_file", "read_workspace_file"):
        return "skill"
    return "outra"


def _args(it: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(it.get("arguments") or "{}")
    except ValueError:
        return {}


def ask_chat(target: Target, pergunta: str, nomes: dict[str, str], timeout_s: int = 600) -> dict[str, Any]:
    t0 = time.time()
    run: dict[str, Any] = {"calls": [], "texto": "", "comentarios": [], "erro": "", "conversation_id": ""}
    body = {"enable_viz": False, "source": "databricks_cli",
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": pergunta}]}]}
    try:
        with requests.post(f"{target.host}{ONECHAT}", json=body, stream=True, timeout=(30, timeout_s),
                           headers={"Authorization": f"Bearer {target.token}", "Content-Type": "application/json",
                                    "Accept": "text/event-stream"}) as r:
            if r.status_code != 200:
                raise DatabricksError(r.status_code, f"chat do Genie One: {r.text[:300]}")
            r.encoding = "utf-8"
            msgs: list[str] = []
            for line in r.iter_lines(decode_unicode=True):
                line = (line or "").strip()
                if line.startswith("data:"):
                    line = line[5:].strip()
                if not line or line == "[DONE]":
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                run["conversation_id"] = run["conversation_id"] or ev.get("conversation_id") or ""
                it = ev.get("item") or {}
                if it.get("type") == "function_call":
                    cid = it.get("call_id") or it.get("id")
                    c = next((x for x in run["calls"] if x["id"] == cid), None)
                    if c is None:
                        c = {"id": cid, "name": it.get("name"), "tipo": classificar(it.get("name")),
                             "t": round(time.time() - t0, 1)}
                        run["calls"].append(c)
                    a = _args(it)
                    if a:
                        sid = a.get("space_id") or ""
                        c["agente"] = nomes.get(sid, sid) if sid else ""
                        c["detalhe"] = str(a.get("question") or a.get("query") or a.get("sql") or a.get("asset")
                                           or a.get("path") or a.get("conversation_id") or "")[:600]
                elif it.get("type") == "function_call_output":
                    c = next((x for x in run["calls"] if x["id"] == it.get("call_id")), None)
                    if c is not None:
                        c["status"] = it.get("status")
                        c["saida"] = str(it.get("output", ""))[:300]
                elif it.get("type") == "message" and ev.get("type") in ("response.output_item.added", "response.output_item.done"):
                    txt = "".join(p.get("text", "") for p in it.get("content", []) if p.get("type") == "output_text")
                    if txt and (not msgs or msgs[-1] != txt):
                        msgs.append(txt)
                        run["after"] = len(run["calls"])
                if time.time() - t0 > timeout_s:
                    run["erro"] = "tempo esgotado"
                    break
            # Resposta final = última mensagem depois da última chamada; as anteriores são comentários.
            if msgs:
                run["texto"] = msgs[-1]
                run["comentarios"] = [m[:300] for m in msgs[:-1]][-6:]
    except DatabricksError as e:
        run["erro"] = e.message
    except requests.RequestException as e:
        run["erro"] = str(e)[:300]
    run["secs"] = round(time.time() - t0)
    run.pop("after", None)
    return run


def ask_mcp(ctx: Ctx, target: Target, pergunta: str, scope: list[dict[str, str]], scope_spaces: set[str]) -> dict[str, Any]:
    """Pelo MCP: sem o passo a passo, mas com as fontes que a resposta cita e as consultas que rodaram."""
    t0 = time.time()
    run: dict[str, Any] = {"calls": [], "texto": "", "comentarios": [], "erro": "", "conversation_id": ""}
    try:
        ans = GenieOne(ctx, target).ask(pergunta)
        run["conversation_id"] = ans.get("conversation_id", "")
        run["texto"] = ans["text"]
        srcs = genie_one.sources(ans, scope, scope_spaces)
        for s in srcs:
            if s["type"] == "agente":
                run["calls"].append({"id": s["label"], "name": "genie_agent", "tipo": "agente", "agente": s["label"]})
        for q in ans["queries"]:
            if q.get("sql"):
                run["calls"].append({"id": q["sql"][:40], "name": "query", "tipo": "sql_resposta", "detalhe": q["sql"][:600]})
        run["fontes"] = [{"label": s["label"], "type": s["type"], "scope": s.get("scope", "")} for s in srcs]
        run["deep_link"] = ans.get("deep_link", "")
    except DatabricksError as e:
        run["erro"] = e.message
    run["secs"] = round(time.time() - t0)
    return run


# ------------------------------------------------------------------ avaliação
NUM = re.compile(r"(?<![\w])(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d+|\d+(?:\.\d+)?)")


def numeros(txt: str) -> list[float]:
    out = []
    for m in NUM.finditer(txt or ""):
        s = m.group(1)
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
            s = s.replace(".", "")
        try:
            out.append(float(s))
        except ValueError:
            pass
    return out


_ANO = re.compile(r"^(19|20)\d{2}$")


def _nao_ano(v: str) -> bool:
    return not _ANO.match(v.strip())


def principal(txt: str) -> str | None:
    """O número que a resposta destaca: o primeiro em negrito, senão o primeiro em R$, senão o primeiro número grande.
    Anos soltos (2026) não contam como valor."""
    for m in re.finditer(r"\*\*([^*]*\d[^*]*)\*\*", txt or ""):
        for n in re.finditer(r"(R\$\s?)?-?\d[\d.,]*\s?%?", m.group(1)):
            if _nao_ano(n.group(0)):
                return n.group(0).strip()
    m = re.search(r"R\$\s?\d[\d.]*(?:,\d+)?", txt or "")
    if m:
        return m.group(0)
    m = re.search(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d+", txt or "")
    return m.group(0) if m else None


def pediu_esclarecimento(txt: str, val: str | None) -> bool:
    """Sem valor em destaque e terminando em pergunta: o Genie devolveu uma pergunta em vez de responder."""
    t = (txt or "").strip()
    return bool(t) and val is None and "?" in t[-300:]


def bate(run: dict[str, Any], esperado: float | None) -> bool | None:
    """Vale o número em destaque (até 1% do oficial); sem destaque, qualquer número do texto que não seja um ano.
    Se o Genie pediu esclarecimento, não há o que comparar."""
    if esperado is None or not run.get("texto") or run.get("esclarecimento"):
        return None
    cand = numeros(run.get("principal") or "") or [n for n in numeros(run["texto"]) if not (1900 <= n <= 2099 and n == int(n))]
    return any((n == esperado == 0) or (esperado and abs(n - esperado) / abs(esperado) <= 0.01) for n in cand)


def _resumo(run: dict[str, Any]) -> dict[str, Any]:
    calls = run.get("calls") or []
    return {"agentes": sorted({c.get("agente") for c in calls if c["tipo"] == "agente" and c.get("agente")}),
            "sql_proprio": sum(1 for c in calls if c["tipo"] == "sql"),
            "memoria": sum(1 for c in calls if c["tipo"] == "memoria"),
            "skill": any(c["tipo"] == "skill" for c in calls)}


def comparativo(runs: list[dict[str, Any]], modos: list[str]) -> list[dict[str, Any]]:
    out = []
    for m in modos:
        rs = [r for r in runs if r["modo"] == m and r.get("status") == "ok"]
        if not rs:
            continue
        avaliadas = [r for r in rs if r.get("certa") is not None]
        vals = [r.get("principal") for r in rs if r.get("principal")]
        out.append({"modo": m, "label": MODOS[m], "rodadas": len(rs),
                    "certas": sum(1 for r in avaliadas if r["certa"]), "avaliadas": len(avaliadas),
                    "agentes_media": round(statistics.mean(len(r["resumo"]["agentes"]) for r in rs), 1),
                    "com_sql_proprio": sum(1 for r in rs if r["resumo"]["sql_proprio"]),
                    "com_memoria": sum(1 for r in rs if r["resumo"]["memoria"]),
                    "com_skill": sum(1 for r in rs if r["resumo"]["skill"]),
                    "tempo_medio": round(statistics.mean(r["secs"] for r in rs)),
                    "valores": sorted(set(vals)), "estavel": len(set(vals)) <= 1})
    return out


# ------------------------------------------------------------------ execução
def run(ctx: Ctx, target: Target, pergunta: str, esperado_sql: str, modos: list[str], repeticoes: int,
        textos: dict[str, Any], canal: str, scope: list[dict[str, str]], scope_spaces: set[str],
        nomes: dict[str, str], on_partial: Callable[[list[dict[str, Any]]], None] | None = None,
        on_conv: Callable[[str], None] | None = None) -> dict[str, Any]:
    modos = [m for m in modos if m in MODOS] or ["livre"]
    repeticoes = max(1, min(int(repeticoes or 1), 5))
    esperado, esperado_txt = None, ""
    if esperado_sql.strip():
        rows = ctx.sql(esperado_sql.strip().rstrip(";"))
        vals = [list(r.values()) for r in rows]
        if len(vals) == 1 and len(vals[0]) == 1 and vals[0][0] is not None:
            try:
                esperado = float(vals[0][0])
                esperado_txt = str(vals[0][0])
            except (TypeError, ValueError):
                esperado_txt = str(vals[0][0])
        else:
            esperado_txt = f"{len(vals)} linha(s): a nota compara só um valor único"
    runs = [{"rep": i + 1, "modo": m, "status": "na fila"} for i in range(repeticoes) for m in modos]
    lock = threading.Lock()

    def one(r: dict[str, Any]) -> None:
        with lock:
            r["status"] = "rodando"
        q = texto(r["modo"], pergunta, textos)
        res = ask_chat(target, q, nomes) if canal == "chat" else ask_mcp(ctx, target, q, scope, scope_spaces)
        if res.get("conversation_id") and on_conv:
            on_conv(res["conversation_id"])
        res["principal"] = principal(res.get("texto", ""))
        res["esclarecimento"] = pediu_esclarecimento(res.get("texto", ""), res["principal"])
        res["certa"] = bate(res, esperado)
        res["resumo"] = _resumo(res)
        with lock:
            r.update(res, status="erro" if res.get("erro") and not res.get("texto") else "ok")
            if on_partial:
                on_partial([dict(x) for x in runs])

    # Paralelo moderado: o Genie One responde em 30 a 90 s e cada rodada é uma conversa nova.
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(one, runs))
    return {"pergunta": pergunta, "canal": canal, "esperado": esperado_txt, "esperado_num": esperado,
            "workspace": target.label(), "rodadas": runs, "comparativo": comparativo(runs, modos),
            "skill": textos.get("skill"),
            "aviso_memoria": any(r.get("resumo", {}).get("memoria") for r in runs)}
