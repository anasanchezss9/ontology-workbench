"""
Genie One pelo MCP gerenciado do Unity Gateway (system.ai.genie_one_mcp).

É no Genie One que a Unity Ontology decide onde buscar: qual Genie Agent, tabela ou Page usar.
Por isso a validação pergunta a ele, e não só a um Genie Agent, e registra de onde veio a resposta.
Sempre com o token de quem está logado: a resposta depende do que essa pessoa enxerga.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import requests

from core import Ctx, DatabricksError, host

MCP_PATH = "/ai-gateway/mcp-services/system.ai.genie_one_mcp"
# Só hosts de workspace Databricks: o app não chama endereços arbitrários com o token informado.
WS_HOST_RE = re.compile(r"^https://[a-z0-9][a-z0-9\-.]*\.(cloud\.databricks\.com|azuredatabricks\.net|"
                        r"gcp\.databricks\.com|cloud\.databricks\.us|databricks\.azure\.us)$", re.I)


class Target:
    """Workspace onde perguntar. Sem host, é o workspace do app com o login de quem abriu o app (OBO).
    Com host e token, é outro workspace (o de consumo) com a identidade dona do token, que pode ser a
    persona de um diretor. O token só vive na requisição: não vai para o histórico nem para o log."""

    def __init__(self, ctx: Ctx, ws_host: str = "", token: str = ""):
        ws_host = (ws_host or "").strip().rstrip("/")
        if ws_host and not ws_host.startswith("http"):
            ws_host = f"https://{ws_host}"
        if ws_host and ws_host.lower() != host().lower():
            if not WS_HOST_RE.match(ws_host):
                raise DatabricksError(400, "Host do workspace de consumo inválido. Use https://<workspace>.cloud.databricks.com.")
            if not (token or "").strip():
                raise DatabricksError(400, "Informe um token do workspace de consumo para perguntar lá.")
            self.host, self.token, self.remote = ws_host, token.strip(), True
        else:
            if not ctx.user_token and not (token or "").strip():
                raise DatabricksError(401, "O teste no Genie One exige o login do usuário (OBO).")
            self.host = host()
            self.token = (token or "").strip() or ctx.user_token
            self.remote = False
            if not (token or "").strip():
                ctx._mark("user")
        self.persona = bool((token or "").strip())

    def label(self) -> str:
        where = self.host.replace("https://", "")
        return f"{where} ({'token informado' if self.persona else 'seu login'})"

    def api(self, method: str, path: str, **kw) -> dict[str, Any]:
        r = requests.request(method, f"{self.host}{path}", headers={"Authorization": f"Bearer {self.token}"},
                             timeout=kw.pop("timeout", 60), **kw)
        if r.status_code >= 400:
            raise DatabricksError(r.status_code, f"{path}: {r.text[:300]}")
        self.org_id = r.headers.get("x-databricks-org-id") or getattr(self, "org_id", "")
        return json.loads(r.text, strict=False) if r.text else {}
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
TABLE_SQL_RE = re.compile(r"\b(?:from|join)\s+(`?[\w\-]+`?\.`?[\w\-]+`?\.`?[\w\-]+`?)", re.I)
BR_NUM_RE = re.compile(r"^-?\d{1,3}(\.\d{3})+(,\d+)?$|^-?\d+,\d+$")


class GenieOne:
    def __init__(self, ctx: Ctx, target: Target | None = None):
        self.target = target or Target(ctx)
        self.token = self.target.token
        self.host = self.target.host
        self.sid: str | None = None
        self.org_id = ""
        self._id = 0
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "ontology-workbench", "version": "1"}})

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._id += 1
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        r = requests.post(f"{self.host}{MCP_PATH}", headers=headers, timeout=120,
                          json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        if r.status_code >= 400:
            raise DatabricksError(r.status_code, f"Genie One (MCP): {r.text[:300]}")
        self.sid = r.headers.get("mcp-session-id") or self.sid
        self.org_id = r.headers.get("x-databricks-org-id") or self.org_id
        m = re.search(r"^data: (\{.*\})\s*$", r.text, re.M)
        out = json.loads(m.group(1) if m else r.text)
        if out.get("error"):
            raise DatabricksError(400, f"Genie One (MCP): {out['error'].get('message', out['error'])}")
        return out.get("result") or {}

    def _tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        res = self._rpc("tools/call", {"name": name, "arguments": args})
        if res.get("isError"):
            text = "".join(c.get("text", "") for c in res.get("content") or [])
            raise DatabricksError(400, f"Genie One ({name}): {text[:300]}")
        return res.get("structuredContent") or {}

    def ask(self, question: str, timeout_s: int = 240) -> dict[str, Any]:
        s = self._tool("genie_ask", {"question": question})
        conv, resp = s.get("conversation_id"), s.get("response_id")
        deadline = time.time() + timeout_s
        while s.get("status") not in ("completed", "failed", "cancelled"):
            if time.time() > deadline:
                raise DatabricksError(504, "O Genie One não respondeu a tempo.")
            time.sleep(4)
            s = self._tool("genie_poll_response", {"conversation_id": conv, "response_id": resp})
        queries = []
        for it in s.get("query_items") or []:
            q = {"sql": it.get("sql") or "", "rows": None}
            try:
                qr = self._tool("genie_get_query_result",
                                {"conversation_id": conv, "response_id": resp, "item_id": it.get("item_id")})
                q["rows"] = qr.get("rows") or []
            except DatabricksError as e:
                q["error"] = e.message[:200]
            queries.append(q)
        text = s.get("final_answer") or ""
        return {"status": s.get("status"), "text": text, "deep_link": s.get("deep_link") or "",
                "queries": queries, "tables_md": markdown_tables(text), "links": LINK_RE.findall(text),
                "conversation_id": conv or "", "workspace": self.target.label(), "workspace_id": self.org_id}

    def tools(self) -> list[str]:
        return [t.get("name", "") for t in (self._rpc("tools/list", {}).get("tools") or [])]

    def search(self, question: str, query: str, max_results: int = 8) -> dict[str, Any]:
        """O que a Unity Ontology devolve para um termo: snippets aprendidos (com o ativo de origem) e Pages."""
        return self._tool("ontology_search", {"user_question": question, "search_query": query,
                                              "max_results": max_results})


def _br(v: str) -> str:
    v = v.replace("R$", "").replace("%", "").replace("*", "").strip()
    return v.replace(".", "").replace(",", ".") if BR_NUM_RE.match(v) else v


def markdown_tables(text: str) -> list[list[list[str]]]:
    """Tabelas em markdown da resposta (quando o Genie One delega a um Genie Agent, o número vem só no texto)."""
    tables, cur = [], []
    for line in text.splitlines() + [""]:
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cur.append([c.strip() for c in s.strip("|").split("|")])
            continue
        if len(cur) >= 3 and set("".join(cur[1])) <= set("-: "):
            tables.append([[_br(c) for c in row] for row in cur[2:]])
        cur = []
    return tables


def headline_numbers(text: str) -> list[str]:
    """Números em negrito da primeira parte da resposta, que é onde o Genie One afirma o resultado."""
    linhas = [l for l in text.splitlines() if not l.strip().startswith("|")]
    for head in ("\n".join(linhas[:6]), "\n".join(linhas)):
        out = [_br(tok.rstrip(".,")) for frag in re.findall(r"\*\*([^*]+)\*\*", head)
               for tok in re.findall(r"-?\d[\d.,]*", frag)]
        if out:
            return out
    return []


def sources(ans: dict[str, Any], scope: list[dict[str, str]], scope_spaces: set[str]) -> list[dict[str, str]]:
    """Agentes, tabelas e outras fontes que o Genie One usou, com a posição de cada uma no escopo do scan."""
    kinds = {s["schema"].lower(): s["kind"] for s in scope}
    out: dict[str, dict[str, str]] = {}

    def table(fq: str, label: str = ""):
        fq = fq.replace("`", "").lower()
        if ".information_schema." in fq or fq.startswith("system."):
            return
        sch = ".".join(fq.split(".")[:2])
        where = kinds.get(sch, "fora")
        out.setdefault(f"t:{fq}", {"type": "tabela", "name": fq, "label": label or fq, "scope": where})

    for q in ans["queries"]:
        for m in TABLE_SQL_RE.findall(q["sql"]):
            table(m)
    for label, href in ans["links"]:
        if m := re.search(r"/genie/rooms/([0-9a-f]{32})", href):
            out.setdefault(f"g:{m.group(1)}", {"type": "agente", "name": m.group(1), "label": label,
                                               "scope": "escopo" if m.group(1) in scope_spaces else "fora"})
        elif m := re.search(r"/explore/data/([\w\-]+)/([\w\-]+)/([\w\-]+)", href):
            table(".".join(m.groups()), label)
        elif href.startswith("#snippet"):
            out.setdefault("s:snippet", {"type": "conhecimento", "name": "snippet", "label": label, "scope": "-"})
        elif "page" in href.lower():
            out.setdefault(f"p:{href}", {"type": "page", "name": href, "label": label, "scope": "-"})
    return list(out.values())


CERT_TAG = "system.certification_status"
CERT_KEYS = f"'{CERT_TAG}', 'certification_status'"


def enrich(ctx: Ctx, srcs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Selo de certificação das tabelas (próprio ou herdado do schema ou do catálogo) e, para cada
    Genie Agent, o título e as tabelas que ele usa."""
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for s in srcs:
        if s["type"] == "tabela" and s["name"].count(".") == 2:
            by_cat.setdefault(s["name"].split(".")[0], []).append(s)
    for cat, items in by_cat.items():
        names = ", ".join("'" + s["name"].replace("'", "") + "'" for s in items)
        schemas = ", ".join(sorted({"'" + ".".join(s["name"].split(".")[:2]).replace("'", "") + "'" for s in items}))
        isch = f"`{cat.replace('`', '')}`.information_schema"
        try:
            rows = ctx.sql(
                f"SELECT 0 lvl, lower(concat_ws('.', catalog_name, schema_name, table_name)) k, lower(tag_value) v "
                f"FROM {isch}.table_tags WHERE tag_name IN ({CERT_KEYS}) "
                f"AND lower(concat_ws('.', catalog_name, schema_name, table_name)) IN ({names}) "
                f"UNION ALL SELECT 1, lower(concat_ws('.', catalog_name, schema_name)), lower(tag_value) "
                f"FROM {isch}.schema_tags WHERE tag_name IN ({CERT_KEYS}) "
                f"AND lower(concat_ws('.', catalog_name, schema_name)) IN ({schemas}) "
                f"UNION ALL SELECT 2, lower(catalog_name), lower(tag_value) "
                f"FROM {isch}.catalog_tags WHERE tag_name IN ({CERT_KEYS})")
        except DatabricksError:
            continue
        cert = {(int(r["lvl"]), r["k"]): r["v"] or "" for r in rows}
        for s in items:
            c, sch = s["name"].split(".")[:2]
            s["cert"] = cert.get((0, s["name"])) or cert.get((1, f"{c}.{sch}")) or cert.get((2, c)) or ""
    for s in srcs:
        if s["type"] != "agente":
            continue
        try:
            sp = ctx.api("GET", f"/api/2.0/genie/spaces/{s['name']}", params={"include_serialized_space": "true"})
            s["label"] = sp.get("title") or s["label"]
            ser = json.loads(sp.get("serialized_space") or "{}")
            s["tables"] = [t["identifier"].replace("`", "").lower()
                           for t in (ser.get("data_sources") or {}).get("tables") or []]
        except (DatabricksError, ValueError):
            s["tables"] = []
    return srcs


def match_assets(expected: list[str], srcs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Para cada asset esperado (tabela, metric view, genie:<id ou título> ou page:<título>), se o Genie One o usou e como."""
    agents = [s for s in srcs if s["type"] == "agente"]
    pages = [s for s in srcs if s["type"] == "page"]
    tables = {s["name"] for s in srcs if s["type"] == "tabela"}
    out = []
    for e in expected:
        key = e.strip().lower()
        if not key:
            continue
        if key.startswith("page:"):
            ref = key[5:].strip()
            hit = next((pg for pg in pages if ref and (ref in pg["label"].lower() or pg["label"].lower() in ref
                                                       or ref in pg["name"].lower())), None)
            out.append({"asset": e, "used": bool(hit), "via": "", "label": hit["label"] if hit else e[5:].strip()})
        elif key.startswith("genie:"):
            ref = key[6:]
            hit = next((a for a in agents if ref in (a["name"].lower(), a["label"].lower())), None)
            out.append({"asset": e, "used": bool(hit), "via": "", "label": hit["label"] if hit else e[6:]})
        elif key in tables:
            out.append({"asset": e, "used": True, "via": "", "label": key.split(".")[-1]})
        else:
            via = next((a for a in agents if key in a.get("tables", [])), None)
            out.append({"asset": e, "used": bool(via), "via": via["label"] if via else "", "label": key.split(".")[-1]})
    return out


def official(srcs: list[dict[str, Any]], assets: list[dict[str, Any]]) -> bool:
    """A resposta saiu de uma tabela ou metric view certificada ou do Genie Agent esperado para a pergunta."""
    agentes_esperados = {a["label"].lower() for a in assets if a["used"] and a["asset"].lower().startswith("genie:")}
    return any(s.get("cert") == "certified" or (s["type"] == "agente" and s["label"].lower() in agentes_esperados)
               for s in srcs)


def source_flag(srcs: list[dict[str, str]]) -> str:
    data = [s for s in srcs if s["type"] in ("tabela", "agente")]
    if not data:
        return "desconhecida"
    if any(s["scope"] == "bruto" for s in data):
        return "bruta"
    if all(s["scope"] == "fora" for s in data):
        return "fora"
    return "escopo"
