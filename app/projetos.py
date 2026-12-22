"""
Projetos de avaliação: um escopo, um modo e um conjunto de perguntas que se avaliam de novo a cada mudança,
com o histórico das execuções para ver a tendência.

Modos:
  - dominio:    "este domínio está pronto?" Scan das 6 camadas nos schemas e, se houver perguntas, a validação
                no Genie One.
  - lancamento: "lançamos Genie Agents novos: o Genie One está usando?" Prontidão de cada agente novo (descrição,
                instruções, exemplos, benchmarks, joins, camada bruta) e roteamento: o Genie One responde pela sala
                nova ou por outra? As perguntas vêm do projeto ou dos benchmarks das próprias salas.
  - ambiente:   "como está o Genie One no workspace inteiro?" Os checks do workspace de consumo, a prontidão de
                todos os agentes visíveis, salas que competem pelas mesmas tabelas e uma amostra de roteamento.

Onde fica: no Lakebase, quando o histórico está ligado (tabelas ontology_workbench.projects e project_runs); sem
ele, num arquivo JSON local (PROJECTS_DIR), que serve para rodar o app fora do Databricks Apps e para os testes.
O token de outro workspace nunca é salvo: o projeto guarda só o host, e o token vai a cada execução.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import genie_one
import history
from core import Ctx, DatabricksError

MODOS = {
    "dominio": "Domínio",
    "lancamento": "Lançamento de Genie Agents",
    "ambiente": "Ambiente inteiro",
}
VISIBILIDADE = ("private", "shared")
P, R = "ontology_workbench.projects", "ontology_workbench.project_runs"
DDL = f"""
CREATE SCHEMA IF NOT EXISTS ontology_workbench;
CREATE TABLE IF NOT EXISTS {P} (
  id          TEXT PRIMARY KEY,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  owner       TEXT NOT NULL,
  visibility  TEXT NOT NULL DEFAULT 'private',
  name        TEXT NOT NULL,
  mode        TEXT NOT NULL,
  description TEXT,
  config      JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS {R} (
  id          TEXT PRIMARY KEY,
  project_id  TEXT NOT NULL REFERENCES {P}(id) ON DELETE CASCADE,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  owner       TEXT NOT NULL,
  summary     JSONB NOT NULL,
  result      JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS project_runs_idx ON {R} (project_id, created_at DESC);
"""
LIMITE_PERGUNTAS = 12
# Sobe quando o cálculo de uma métrica muda: execuções de versões diferentes não se comparam.
VERSAO_METRICAS = 2
LIMITE_AGENTES = 60


class ProjetoError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ------------------------------------------------------------------ onde guardar

class _Arquivo:
    """Guarda em JSON local. Um arquivo só, com trava: o app local tem um processo."""

    def __init__(self, pasta: str):
        self.path = Path(pasta) / "projetos.json"
        self.lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"projects": {}, "runs": {}}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, d: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def put_project(self, p: dict[str, Any]) -> None:
        with self.lock:
            d = self._load()
            d["projects"][p["id"]] = p
            self._save(d)

    def projects(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self._load()["projects"].values())

    def project(self, pid: str) -> dict[str, Any] | None:
        with self.lock:
            return self._load()["projects"].get(pid)

    def delete_project(self, pid: str) -> None:
        with self.lock:
            d = self._load()
            d["projects"].pop(pid, None)
            d["runs"] = {k: v for k, v in d["runs"].items() if v["project_id"] != pid}
            self._save(d)

    def put_run(self, r: dict[str, Any]) -> None:
        with self.lock:
            d = self._load()
            d["runs"][r["id"]] = r
            self._save(d)

    def runs(self, pid: str) -> list[dict[str, Any]]:
        with self.lock:
            return [r for r in self._load()["runs"].values() if r["project_id"] == pid]

    def run(self, rid: str) -> dict[str, Any] | None:
        with self.lock:
            return self._load()["runs"].get(rid)


class _Lakebase:
    def __init__(self):
        self.ready = False

    def _sql(self, sql: str, params: tuple = (), fetch: bool = True) -> list[dict[str, Any]]:
        if not self.ready:
            history._run(DDL, fetch=False)
            self.ready = True
        return history._run(sql, params, fetch)

    @staticmethod
    def _row(r: dict[str, Any]) -> dict[str, Any]:
        out = dict(r)
        for k in ("created_at", "updated_at"):
            if hasattr(out.get(k), "isoformat"):
                out[k] = out[k].isoformat()
        return out

    def put_project(self, p: dict[str, Any]) -> None:
        self._sql(f"INSERT INTO {P} (id, created_at, updated_at, owner, visibility, name, mode, description, config) "
                  "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET updated_at = EXCLUDED.updated_at, "
                  "visibility = EXCLUDED.visibility, name = EXCLUDED.name, description = EXCLUDED.description, "
                  "config = EXCLUDED.config",
                  (p["id"], p["created_at"], p["updated_at"], p["owner"], p["visibility"], p["name"], p["mode"],
                   p.get("description", ""), history._jsonb(p["config"])), fetch=False)

    def projects(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self._sql(f"SELECT * FROM {P} ORDER BY updated_at DESC LIMIT 300")]

    def project(self, pid: str) -> dict[str, Any] | None:
        rows = self._sql(f"SELECT * FROM {P} WHERE id = %s", (pid,))
        return self._row(rows[0]) if rows else None

    def delete_project(self, pid: str) -> None:
        self._sql(f"DELETE FROM {P} WHERE id = %s", (pid,), fetch=False)

    def put_run(self, r: dict[str, Any]) -> None:
        self._sql(f"INSERT INTO {R} (id, project_id, created_at, owner, summary, result) VALUES (%s, %s, %s, %s, %s, %s)",
                  (r["id"], r["project_id"], r["created_at"], r["owner"], history._jsonb(r["summary"]),
                   history._jsonb(r["result"])), fetch=False)

    def runs(self, pid: str) -> list[dict[str, Any]]:
        return [self._row(r) for r in self._sql(
            f"SELECT id, project_id, created_at, owner, summary FROM {R} WHERE project_id = %s "
            "ORDER BY created_at DESC LIMIT 100", (pid,))]

    def run(self, rid: str) -> dict[str, Any] | None:
        rows = self._sql(f"SELECT * FROM {R} WHERE id = %s", (rid,))
        return self._row(rows[0]) if rows else None


_store_obj: Any = None


def store():
    global _store_obj
    if _store_obj is None:
        _store_obj = _Lakebase() if history.enabled() else _Arquivo(
            os.getenv("PROJECTS_DIR", str(Path.home() / ".ontology_workbench")))
    return _store_obj


def onde() -> str:
    return "lakebase" if isinstance(store(), _Lakebase) else "arquivo local"


# ------------------------------------------------------------------ projetos

def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _dono(ctx: Ctx) -> str:
    return (ctx.user_email or "local").lower()


def _limpa_config(mode: str, cfg: dict[str, Any]) -> dict[str, Any]:
    def lista(k: str, n: int = 50) -> list[str]:
        v = cfg.get(k) or []
        if isinstance(v, str):
            v = re.split(r"[\n,\s]+", v)
        return [str(x).strip() for x in v if str(x).strip()][:n]

    perguntas = []
    for it in (cfg.get("perguntas") or [])[:LIMITE_PERGUNTAS]:
        if isinstance(it, dict) and str(it.get("question", "")).strip():
            perguntas.append({"question": str(it["question"]).strip(), "expected_sql": str(it.get("expected_sql") or "").strip(),
                              "expected_assets": [str(a) for a in (it.get("expected_assets") or [])][:5]})
    out: dict[str, Any] = {
        "schemas": lista("schemas"), "spaces": [s for s in lista("spaces") if re.match(r"^[0-9a-f]{32}$", s)],
        "perguntas": perguntas, "regras": str(cfg.get("regras") or "")[:8000],
        "workspace_host": str(cfg.get("workspace_host") or "").strip().rstrip("/"),
        "desde_dias": _inteiro(cfg, "desde_dias", 0, 0, 365),
        "por_agente": _inteiro(cfg, "por_agente", 2, 1, 5),
        "amostra": _inteiro(cfg, "amostra", 4, 0, 12),
    }
    if out["workspace_host"] and not genie_one.WS_HOST_RE.match(out["workspace_host"]):
        raise ProjetoError(400, "Host do workspace inválido: use https://<workspace>.cloud.databricks.com (ou Azure/GCP).")
    if mode == "dominio" and not out["schemas"]:
        raise ProjetoError(400, "O modo Domínio precisa de pelo menos um schema (catalogo.schema ou catalogo.*).")
    if mode == "lancamento" and not out["spaces"] and not out["desde_dias"]:
        raise ProjetoError(400, "O modo Lançamento precisa dos IDs dos Genie Agents novos ou de \"criados nos últimos N dias\".")
    return out


def _inteiro(cfg: dict[str, Any], k: str, padrao: int, mn: int, mx: int) -> int:
    """0 é um valor válido (ex.: amostra 0 = sem amostra); vazio usa o padrão."""
    v = cfg.get(k)
    if v is None or v == "":
        return padrao
    try:
        return max(mn, min(int(v), mx))
    except (TypeError, ValueError):
        raise ProjetoError(400, f"{k} precisa ser um número inteiro.") from None


def _pode_ver(ctx: Ctx, p: dict[str, Any]) -> bool:
    return p["owner"] == _dono(ctx) or p.get("visibility") == "shared"


def _resumo_projeto(p: dict[str, Any], me: str) -> dict[str, Any]:
    runs = sorted(store().runs(p["id"]), key=lambda r: r["created_at"], reverse=True)
    last = runs[0] if runs else None
    prev = runs[1] if len(runs) > 1 else None
    return {**{k: p.get(k) for k in ("id", "name", "mode", "description", "visibility", "owner", "created_at", "updated_at")},
            "modo_label": MODOS.get(p["mode"], p["mode"]), "mine": p["owner"] == me, "execucoes": len(runs),
            "ultima": last and {"id": last["id"], "created_at": last["created_at"], **(last.get("summary") or {})},
            "anterior": prev and {"id": prev["id"], "created_at": prev["created_at"], **(prev.get("summary") or {})}}


def listar(ctx: Ctx) -> list[dict[str, Any]]:
    me = _dono(ctx)
    return [_resumo_projeto(p, me) for p in store().projects() if _pode_ver(ctx, p)]


def criar(ctx: Ctx, name: str, mode: str, description: str, config: dict[str, Any], visibility: str) -> dict[str, Any]:
    if mode not in MODOS:
        raise ProjetoError(400, "Modo inválido.")
    name = (name or "").strip()[:120]
    if not name:
        raise ProjetoError(400, "Dê um nome ao projeto.")
    now = _agora()
    p = {"id": uuid.uuid4().hex[:12], "created_at": now, "updated_at": now, "owner": _dono(ctx),
         "visibility": visibility if visibility in VISIBILIDADE else "private", "name": name, "mode": mode,
         "description": (description or "").strip()[:500], "config": _limpa_config(mode, config)}
    store().put_project(p)
    return obter(ctx, p["id"])


def atualizar(ctx: Ctx, pid: str, name: str | None, description: str | None, config: dict[str, Any] | None,
              visibility: str | None) -> dict[str, Any]:
    p = _meu(ctx, pid)
    if name is not None and name.strip():
        p["name"] = name.strip()[:120]
    if description is not None:
        p["description"] = description.strip()[:500]
    if config is not None:
        p["config"] = _limpa_config(p["mode"], config)
    if visibility in VISIBILIDADE:
        p["visibility"] = visibility
    p["updated_at"] = _agora()
    store().put_project(p)
    return obter(ctx, pid)


def _meu(ctx: Ctx, pid: str) -> dict[str, Any]:
    p = store().project(pid)
    if not p or p["owner"] != _dono(ctx):
        raise ProjetoError(404, "Projeto não encontrado ou de outra pessoa (só quem criou altera).")
    return p


def obter(ctx: Ctx, pid: str) -> dict[str, Any]:
    p = store().project(pid)
    if not p or not _pode_ver(ctx, p):
        raise ProjetoError(404, "Projeto não encontrado.")
    runs = sorted(store().runs(pid), key=lambda r: r["created_at"])
    return {**_resumo_projeto(p, _dono(ctx)), "config": p["config"],
            "historico": [{"id": r["id"], "created_at": r["created_at"], "owner": r["owner"], **(r.get("summary") or {})}
                          for r in runs]}


def excluir(ctx: Ctx, pid: str) -> None:
    _meu(ctx, pid)
    store().delete_project(pid)


def execucao(ctx: Ctx, pid: str, rid: str) -> dict[str, Any]:
    obter(ctx, pid)
    r = store().run(rid)
    if not r or r["project_id"] != pid:
        raise ProjetoError(404, "Execução não encontrada.")
    return r


# ------------------------------------------------------------------ prontidão de um Genie Agent

def _txt(v: Any) -> str:
    if isinstance(v, list):
        return "".join(str(x) for x in v).strip()
    return str(v or "").strip()


def prontidao_agente(sp: dict[str, Any], raw_re: re.Pattern | None = None) -> dict[str, Any]:
    """O que o Genie One precisa de um Genie Agent para escolher e responder por ele. Nota de 0 a 100."""
    ser = sp.get("serialized") or {}
    ins = ser.get("instructions") or {}
    ds = ser.get("data_sources") or {}
    tabelas = [(t.get("identifier") or "").replace("`", "").lower() for t in (ds.get("tables") or []) + (ds.get("metric_views") or [])]
    tabelas = [t for t in tabelas if t]
    texto = " ".join(_txt(x.get("content")) for x in ins.get("text_instructions") or [] if isinstance(x, dict))
    bench = ((ser.get("benchmarks") or {}).get("questions") or [])
    exemplos = ins.get("example_question_sqls") or []
    joins = ins.get("join_specs") or []
    # Testa cada parte do nome (schema e tabela): a regex olha a palavra entre _ e o fim, não o "." do nome completo.
    brutas = [t for t in tabelas if raw_re and any(raw_re.search(p) for p in t.split(".")[1:])]
    mvs = len(ds.get("metric_views") or [])
    itens = [
        ("descricao", "Descrição que diz o que o agente responde", len((sp.get("description") or "").strip()) >= 40,
         "É por ela que o Genie One escolhe a sala: diga o assunto, as medidas e o período."),
        ("instrucoes", "Instruções com as regras do negócio", len(texto) >= 200,
         "Regras de período, status, medida oficial e o que fazer em termo ambíguo."),
        ("exemplos", "Perguntas de exemplo com SQL", len(exemplos) >= 3, "De 3 a 10 exemplos com o SQL validado."),
        ("benchmarks", "Benchmarks com gabarito", len(bench) >= 5, "5 ou mais perguntas com SQL de referência: é o que mede a sala."),
        ("joins", "Joins declarados", bool(joins) or len(tabelas) <= 1 or mvs == len(tabelas),
         "Com mais de uma tabela, declare os joins (ou use uma metric view)."),
        ("curado", "Só tabelas curadas", bool(tabelas) and not brutas, "Tire as tabelas brutas (bronze, raw, stg) da sala."),
    ]
    ok = sum(1 for _, _, v, _ in itens if v)
    return {"space_id": sp["space_id"], "title": sp.get("title", ""), "description": (sp.get("description") or "")[:300],
            "create_time": sp.get("create_time", ""), "tabelas": tabelas, "brutas": brutas,
            "n_benchmarks": len(bench), "n_exemplos": len(exemplos),
            "nota": round(100 * ok / len(itens)),
            "itens": [{"id": i, "label": l, "ok": v, "how": h} for i, l, v, h in itens]}


def concorrentes(agentes: list[dict[str, Any]], alvo: set[str] | None = None, limiar: float = 0.5,
                 limite: int | None = 30) -> list[dict[str, Any]]:
    """Pares de agentes que leem quase as mesmas tabelas: o Genie One pode escolher o errado entre eles."""
    out = []
    for i, a in enumerate(agentes):
        for b in agentes[i + 1:]:
            if alvo and a["space_id"] not in alvo and b["space_id"] not in alvo:
                continue
            ta, tb = set(a["tabelas"]), set(b["tabelas"])
            if not ta or not tb:
                continue
            j = len(ta & tb) / len(ta | tb)
            if j >= limiar:
                out.append({"a": a["title"], "a_id": a["space_id"], "b": b["title"], "b_id": b["space_id"],
                            "sobreposicao": round(100 * j), "comuns": sorted(ta & tb)[:6]})
    out.sort(key=lambda x: -x["sobreposicao"])
    return out[:limite] if limite else out


def grupos(pares: list[dict[str, Any]], agentes: list[dict[str, Any]], limiar: int = 60) -> list[dict[str, Any]]:
    """Agrupa as salas que competem: cada grupo parte da sala mais pronta e junta as que leem quase as mesmas
    tabelas que ela (sobreposição >= limiar%). Sem transitividade: A~B e B~C não juntam A e C."""
    viz: dict[str, set[str]] = {}
    for p in pares:
        if p["sobreposicao"] >= limiar:
            viz.setdefault(p["a_id"], set()).add(p["b_id"])
            viz.setdefault(p["b_id"], set()).add(p["a_id"])
    info = {a["space_id"]: a for a in agentes}
    usados: set[str] = set()
    out = []
    for a in sorted((x for x in agentes if x["space_id"] in viz), key=lambda x: (-x["nota"], x["title"])):
        if a["space_id"] in usados:
            continue
        membros = [a] + sorted((info[b] for b in viz[a["space_id"]] if b in info and b not in usados),
                               key=lambda x: (-x["nota"], x["title"]))
        if len(membros) < 2:
            continue
        usados.update(m["space_id"] for m in membros)
        comuns = set.intersection(*(set(m["tabelas"]) for m in membros))
        out.append({"salas": [{"space_id": m["space_id"], "title": m["title"], "nota": m["nota"]} for m in membros],
                    "tabelas_comuns": sorted(comuns)[:6], "mais_pronta": a["title"]})
    return sorted(out, key=lambda g: -len(g["salas"]))


_AMB = {"dev": "dev", "desenv": "dev", "develop": "dev", "hml": "hml", "hom": "hml", "homolog": "hml", "qa": "hml",
        "stg": "hml", "staging": "hml", "uat": "hml", "prd": "prd", "prod": "prd", "producao": "prd", "test": "teste",
        "teste": "teste", "sandbox": "dev"}
_AMB_RE = re.compile(r"[\s_\-·(\[]*\b(" + "|".join(sorted(_AMB, key=len, reverse=True)) + r")\b[)\]]*", re.I)


def _ambiente(a: dict[str, Any]) -> str:
    """Ambiente da sala pelo título ou, se não disser, pelos schemas que ela lê (bricksstore_dev)."""
    m = _AMB_RE.search(a.get("title") or "")
    if m:
        return _AMB[m.group(1).lower()]
    for t in a.get("tabelas") or []:
        for parte in t.split(".")[:2]:
            for tok in re.split(r"[_\-]", parte.lower()):
                if tok in _AMB:
                    return _AMB[tok]
    return ""


def copias_ambiente(agentes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A mesma sala em ambientes diferentes (dev, hml, prd): o mesmo título sem o marcador de ambiente e os
    mesmos nomes de tabela. Para o negócio, só a de produção deveria estar visível."""
    por: dict[str, list[dict[str, Any]]] = {}
    for a in agentes:
        base = re.sub(r"\s+", " ", _AMB_RE.sub(" ", a.get("title") or "")).strip(" -·").lower()
        if base:
            por.setdefault(base, []).append(a)
    out = []
    for base, xs in por.items():
        if len(xs) < 2:
            continue
        nomes = [{t.split(".")[-1] for t in x.get("tabelas") or []} for x in xs]
        if nomes[0] and not all(n & nomes[0] for n in nomes[1:]):
            continue
        salas = [{"space_id": x["space_id"], "title": x["title"], "nota": x["nota"], "ambiente": _ambiente(x) or "?"}
                 for x in sorted(xs, key=lambda x: x["title"])]
        out.append({"assunto": xs[0]["title"], "salas": salas,
                    "ambientes": sorted({x["ambiente"] for x in salas})})
    return sorted(out, key=lambda g: -len(g["salas"]))


def _sem_repetir(perguntas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    vistos, out = set(), []
    for p in perguntas:
        k = " ".join(p["question"].lower().split())
        if k not in vistos:
            vistos.add(k)
            out.append(p)
    return out


# ------------------------------------------------------------------ execução

class Ferramentas:
    """O que o executor usa do resto do app; injetado para poder testar sem chamar o Databricks."""

    def __init__(self, listar_agentes: Callable[[], list[dict[str, Any]]],
                 detalhar: Callable[[list[str]], list[dict[str, Any]]],
                 perguntar: Callable[[dict[str, Any], set[str]], dict[str, Any]],
                 scan: Callable[[list[str], list[str]], dict[str, Any]] | None = None,
                 consumo: Callable[[], dict[str, Any]] | None = None,
                 raw_re: re.Pattern | None = None):
        self.listar_agentes, self.detalhar, self.perguntar = listar_agentes, detalhar, perguntar
        self.scan, self.consumo, self.raw_re = scan, consumo, raw_re


def _desde(agentes: list[dict[str, Any]], dias: int) -> list[str]:
    if not dias:
        return []
    corte = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)
    out = []
    for s in agentes:
        try:
            ct = dt.datetime.fromisoformat((s.get("create_time") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if ct >= corte:
            out.append(s["space_id"])
    return out


def _perguntas_de(agentes: list[dict[str, Any]], detalhes: dict[str, dict], por_agente: int) -> list[dict[str, Any]]:
    """Benchmarks das salas como perguntas: o asset esperado é a própria sala."""
    out = []
    for a in agentes:
        ser = (detalhes.get(a["space_id"]) or {}).get("serialized") or {}
        n = 0
        for it in ((ser.get("benchmarks") or {}).get("questions") or []):
            if not isinstance(it, dict):
                continue
            qtxt = _txt(it.get("question"))
            sql = next((_txt(x.get("content")) for x in it.get("answer") or []
                        if isinstance(x, dict) and str(x.get("format") or "SQL").upper() == "SQL"), "")
            if qtxt:
                out.append({"question": qtxt, "expected_sql": sql, "expected_assets": [f"genie:{a['space_id']}"],
                            "agente": a["title"], "space_id": a["space_id"], "origem": "benchmark da sala"})
                n += 1
            if n >= por_agente:
                break
    return out


def _rodar_perguntas(f: Ferramentas, perguntas: list[dict[str, Any]], scope_spaces: set[str],
                     progresso: Callable[[str], None]) -> list[dict[str, Any]]:
    res: list[dict[str, Any]] = [None] * len(perguntas)  # type: ignore[list-item]
    feitos = [0]

    def um(i: int):
        p = perguntas[i]
        try:
            r = f.perguntar(p, scope_spaces)
        except DatabricksError as e:
            r = {"verdict": "erro", "detail": e.message[:300]}
        usados = [s.get("label") or s.get("title") or "" for s in r.get("sources") or [] if s.get("type") == "agente"]
        alvo = p.get("space_id")
        roteou = None
        if alvo:
            roteou = any(a.get("used") for a in r.get("assets") or [])
        res[i] = {**{k: p.get(k) for k in ("question", "expected_sql", "agente", "space_id", "origem")},
                  "verdict": r.get("verdict"), "value_verdict": r.get("value_verdict"), "detail": r.get("detail", ""),
                  "roteou": roteou, "agentes_usados": usados, "deep_link": r.get("deep_link", ""),
                  "conversation_id": r.get("conversation_id", ""), "genie_text": (r.get("genie_text") or "")[:1500],
                  "genie_sql": (r.get("genie_sql") or "")[:3000],
                  "official": r.get("official")}
        feitos[0] += 1
        progresso(f"{feitos[0]} de {len(perguntas)} pergunta(s) no Genie One")

    progresso(f"0 de {len(perguntas)} pergunta(s) no Genie One (cada uma leva de 30 a 90 s, 3 por vez)")
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(um, range(len(perguntas))))
    return res


def desvios(rs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Para cada sala nova, quem respondeu as perguntas dela quando não foi ela: é a sala que compete de verdade."""
    por: dict[str, dict[str, Any]] = {}
    for r in rs:
        if r.get("roteou") is None or not r.get("agente"):
            continue
        d = por.setdefault(r["agente"], {"sala": r["agente"], "perguntas": 0, "pela_sala": 0, "outras": {}})
        d["perguntas"] += 1
        if r["roteou"]:
            d["pela_sala"] += 1
        else:
            for u in r.get("agentes_usados") or ["tabelas, sem Genie Agent"]:
                d["outras"][u] = d["outras"].get(u, 0) + 1
    return [{**d, "outras": sorted(d["outras"].items(), key=lambda x: -x[1])} for d in por.values()]


def _metricas_perguntas(rs: list[dict[str, Any]]) -> dict[str, Any]:
    com_valor = [r for r in rs if r.get("value_verdict") not in (None, "")]
    certas = [r for r in com_valor if r["value_verdict"] == "igual"]
    rot = [r for r in rs if r.get("roteou") is not None]
    return {"perguntas": len(rs), "certas": len(certas), "com_gabarito": len(com_valor),
            "acerto": round(100 * len(certas) / len(com_valor)) if com_valor else None,
            "roteamento": round(100 * sum(1 for r in rot if r["roteou"]) / len(rot)) if rot else None,
            "roteadas": sum(1 for r in rot if r["roteou"]), "com_alvo": len(rot)}


def executar(ctx: Ctx, p: dict[str, Any], f: Ferramentas, progresso: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    t0 = time.time()
    cfg, mode = p["config"], p["mode"]
    out: dict[str, Any] = {"mode": mode, "modo_label": MODOS[mode], "avisos": []}
    summary: dict[str, Any] = {}

    if mode == "dominio":
        progresso("Scan das 6 camadas")
        scan = f.scan(cfg["schemas"], cfg["spaces"]) if f.scan else {}
        # Sem a identidade (e-mail) de quem rodou: o projeto pode ser compartilhado.
        out["scan"] = {k: scan.get(k) for k in ("overall", "layers", "scope", "spaces", "elapsed_s")}
        summary["nota"] = scan.get("overall")
        if cfg["perguntas"]:
            scope_spaces = {s.get("space_id") for s in scan.get("spaces") or [] if s.get("space_id")}
            out["perguntas"] = _rodar_perguntas(f, cfg["perguntas"], scope_spaces, progresso)
            summary.update(_metricas_perguntas(out["perguntas"]))

    elif mode == "lancamento":
        progresso("Procurando os Genie Agents novos")
        todos = f.listar_agentes()
        ids = list(dict.fromkeys(cfg["spaces"] + _desde(todos, cfg["desde_dias"])))[:20]
        if not ids:
            raise ProjetoError(400, f"Nenhum Genie Agent criado nos últimos {cfg['desde_dias']} dias e nenhum ID informado.")
        det = {d["space_id"]: d for d in f.detalhar(ids)}
        meta = {s["space_id"]: s for s in todos}
        novos = [prontidao_agente({**meta.get(i, {}), **det[i]}, f.raw_re) for i in ids if i in det]
        faltam = [i for i in ids if i not in det]
        if faltam:
            out["avisos"].append(f"{len(faltam)} Genie Agent(s) sem acesso para quem rodou: {', '.join(faltam[:5])}.")
        # Concorrentes: os outros agentes visíveis que leem as mesmas tabelas.
        outros_ids = [s["space_id"] for s in todos if s["space_id"] not in det][:LIMITE_AGENTES]
        outros = [prontidao_agente({**meta.get(d["space_id"], {}), **d}, f.raw_re) for d in f.detalhar(outros_ids)]
        out["agentes"] = novos
        out["concorrentes"] = concorrentes(novos + outros, alvo={a["space_id"] for a in novos})
        perguntas = [{**q, "origem": "projeto"} for q in cfg["perguntas"]]
        if not perguntas:
            perguntas = _perguntas_de(novos, det, cfg["por_agente"])
        if not perguntas:
            out["avisos"].append("As salas novas não têm benchmarks e o projeto não tem perguntas: só a prontidão foi medida.")
        out["perguntas"] = _rodar_perguntas(f, perguntas[:LIMITE_PERGUNTAS], set(ids), progresso) if perguntas else []
        summary.update(_metricas_perguntas(out["perguntas"]))
        out["desvios"] = desvios(out["perguntas"])
        summary["agentes"] = len(novos)
        summary["prontidao"] = round(sum(a["nota"] for a in novos) / len(novos)) if novos else None
        summary["concorrentes"] = len(out["concorrentes"])

    elif mode == "ambiente":
        progresso("Checks do workspace de consumo")
        cons = f.consumo() if f.consumo else {}
        # Guarda só o resumo de cada check, sem evidências nem a identidade de quem rodou.
        out["consumo"] = {**{k: cons.get(k) for k in ("workspace", "score", "persona", "remote")},
                          "checks": [{k: c.get(k) for k in ("id", "title", "status", "score", "summary", "how")}
                                     for c in cons.get("checks") or []]}
        progresso("Lendo os Genie Agents visíveis")
        todos = f.listar_agentes()
        if len(todos) > LIMITE_AGENTES:
            out["avisos"].append(f"{len(todos)} Genie Agents visíveis: a prontidão foi medida nos {LIMITE_AGENTES} atualizados mais recentemente.")
        todos_ord = sorted(todos, key=lambda s: s.get("update_time") or "", reverse=True)[:LIMITE_AGENTES]
        meta = {s["space_id"]: s for s in todos_ord}
        det = f.detalhar([s["space_id"] for s in todos_ord])
        agentes = [prontidao_agente({**meta.get(d["space_id"], {}), **d}, f.raw_re) for d in det]
        agentes.sort(key=lambda a: a["nota"])
        out["agentes"] = agentes
        pares = concorrentes(agentes, limiar=0.6, limite=None)
        out["grupos"] = grupos(pares, agentes)
        out["copias"] = copias_ambiente(agentes)
        out["concorrentes"] = []
        # Amostra de roteamento: um benchmark de cada um dos agentes mais prontos (o que o negócio mais usaria).
        detm = {d["space_id"]: d for d in det}
        # Salas do mesmo grupo têm os mesmos benchmarks: uma de cada grupo, e sem pergunta repetida.
        no_grupo = {s["space_id"]: i for i, g in enumerate(out["grupos"]) for s in g["salas"]}
        escolhidas, usados = [], set()
        for a in sorted([a for a in agentes if a["n_benchmarks"]], key=lambda a: -a["nota"]):
            g = no_grupo.get(a["space_id"], a["space_id"])
            if g in usados:
                continue
            usados.add(g)
            escolhidas.append(a)
            if len(escolhidas) >= cfg["amostra"]:
                break
        prontos = escolhidas
        perguntas = [{**q, "origem": "amostra"} for q in cfg["perguntas"]] or _sem_repetir(_perguntas_de(prontos, detm, 1))
        out["perguntas"] = _rodar_perguntas(f, perguntas[:LIMITE_PERGUNTAS], {a["space_id"] for a in agentes}, progresso) if perguntas else []
        summary.update(_metricas_perguntas(out["perguntas"]))
        out["desvios"] = desvios(out["perguntas"])
        summary["nota"] = cons.get("score")
        summary["agentes"] = len(todos)
        summary["prontidao"] = round(sum(a["nota"] for a in agentes) / len(agentes)) if agentes else None
        summary["sem_descricao"] = sum(1 for x in todos if len((x.get("description") or "").strip()) < 40)
        summary["medidas"] = len(agentes)
        summary["concorrentes"] = len(out["grupos"])
        summary["copias"] = len(out["copias"])

    out["elapsed_s"] = round(time.time() - t0, 1)
    summary["elapsed_s"] = out["elapsed_s"]
    summary["versao"] = VERSAO_METRICAS
    summary["perguntas_id"] = history.question_set([q["question"] for q in out.get("perguntas") or []])
    out["conclusao"], out["acoes"] = conclusao(mode, summary, out)
    return {"summary": summary, "result": out}


def salvar_execucao(ctx: Ctx, pid: str, res: dict[str, Any]) -> dict[str, Any]:
    r = {"id": uuid.uuid4().hex[:12], "project_id": pid, "created_at": _agora(), "owner": _dono(ctx),
         "summary": res["summary"], "result": res["result"]}
    store().put_run(r)
    p = store().project(pid)
    if p:
        p["updated_at"] = r["created_at"]
        store().put_project(p)
    return r


def comparar(atual: dict[str, Any] | None, anterior: dict[str, Any] | None) -> dict[str, Any]:
    """Diferença das métricas (atual menos anterior). Só compara execuções da mesma versão de métricas; acerto e
    roteamento, só com o mesmo conjunto de perguntas."""
    if not atual or not anterior or atual.get("versao") != anterior.get("versao"):
        return {}
    out = {}
    mesmas = atual.get("perguntas_id") and atual.get("perguntas_id") == anterior.get("perguntas_id")
    for k in ("nota", "acerto", "roteamento", "prontidao", "concorrentes", "sem_descricao"):
        if k in ("acerto", "roteamento") and not mesmas:
            continue
        a, b = atual.get(k), anterior.get(k)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            out[k] = a - b
    return out


def _lista(xs: list[str], n: int = 3) -> str:
    xs = list(dict.fromkeys(x for x in xs if x))
    if not xs:
        return ""
    corpo = ", ".join(xs[:n]) + (f" e mais {len(xs) - n}" if len(xs) > n else "")
    return corpo


def conclusao(mode: str, s: dict[str, Any], out: dict[str, Any]) -> tuple[str, list[str]]:
    """Uma frase com o veredito e as ações, em linguagem de negócio: é o que a pessoa leva para o time."""
    acoes: list[str] = []
    frase = ""
    if mode == "lancamento":
        novos = out.get("agentes") or []
        prontas = sum(1 for a in novos if a["nota"] >= 80)
        ds = out.get("desvios") or []
        tot = sum(d["perguntas"] for d in ds)
        pela = sum(d["pela_sala"] for d in ds)
        outras = [n for d in ds for n, _ in d["outras"]]
        if tot:
            frase = (f"{prontas} de {len(novos)} sala(s) nova(s) com o cadastro pronto. O Genie One respondeu {pela} de {tot} "
                     f"pergunta(s) pela sala nova")
            frase += (f"; as outras foram respondidas por {_lista(outras)}." if pela < tot else ".")
            if s.get("acerto") == 100 and pela < tot:
                frase += " O número veio certo, mas de outra sala: quando a outra mudar, a resposta muda sem aviso."
        else:
            frase = f"{prontas} de {len(novos)} sala(s) nova(s) com o cadastro pronto. Sem perguntas para medir o uso."
        for d in ds:
            if d["pela_sala"] < d["perguntas"] and d["outras"]:
                acoes.append(f"Certificar {d['sala']} e deprecar ou tirar o compartilhamento de {_lista([n for n, _ in d['outras']], 2)}, "
                             "ou dizer na descrição de cada uma quando usar.")
        for a in novos:
            falta = [i["label"].lower() for i in a["itens"] if not i["ok"]]
            if falta:
                acoes.append(f"Completar em {a['title']}: {_lista(falta, 4)}.")
    elif mode == "ambiente":
        gs = out.get("grupos") or []
        cs = out.get("copias") or []
        frase = (f"{s.get('agentes', 0)} sala(s) visível(is); {s.get('sem_descricao', 0)} sem descrição útil, "
                 f"{len(gs)} assunto(s) com mais de uma sala e {len(cs)} sala(s) repetida(s) em mais de um ambiente.")
        if s.get("com_alvo"):
            frase += f" Na amostra, o Genie One respondeu {s.get('roteadas', 0)} de {s['com_alvo']} pergunta(s) pela sala de origem."
        for g in gs[:3]:
            acoes.append(f"Escolher a oficial entre {len(g['salas'])} salas ({_lista([x['title'] for x in g['salas']], 2)}): "
                         f"em geral, {g['mais_pronta']}; deprecar as outras.")
        for c in cs[:2]:
            acoes.append(f"\"{c['assunto']}\" existe em {len(c['salas'])} ambientes ({', '.join(c['ambientes'])}): deixe "
                         "visível para o negócio só a de produção e tire o compartilhamento das de dev e homologação.")
        piores = [a for a in (out.get("agentes") or []) if a["nota"] < 50][:3]
        if piores:
            acoes.append(f"Completar o cadastro das menos prontas: {_lista([a['title'] for a in piores])}.")
        ruins = [c for c in (out.get("consumo") or {}).get("checks") or [] if c.get("status") in ("falha", "parcial")]
        for c in ruins[:2]:
            como = (c.get("how") or c.get("summary") or "").split(". ")[0].rstrip(".")
            acoes.append(f"Workspace de consumo ({c['id']}, {c['title']}): {como}." if como else
                         f"Workspace de consumo ({c['id']}): revise \"{c['title']}\".")
    else:
        frase = f"Nota {s.get('nota')} nas 6 camadas."
        if s.get("com_gabarito"):
            frase += f" O Genie One acertou {s.get('certas', 0)} de {s['com_gabarito']} pergunta(s) com gabarito."
        layers = sorted((l for l in (out.get("scan") or {}).get("layers") or [] if l.get("score") is not None),
                        key=lambda l: l["score"])[:2]
        for l in layers:
            acoes.append(f"Camada {l['layer']} ({l['name']}), nota {l['score']}: abrir o diagnóstico completo e corrigir.")
    return frase, acoes[:6]
