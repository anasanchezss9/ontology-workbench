"""
Histórico de scans no Lakebase (Postgres). Opcional.

Fica ligado quando o app tem o recurso Lakebase (que injeta PGHOST e PGUSER) e LAKEBASE_ENDPOINT
no app.yaml. Sem isso, o app funciona igual e só não guarda os scans.

Quem lê e grava no Postgres é o service principal do app. A regra de quem vê cada scan fica aqui,
porque o resultado mostra o que a pessoa que rodou enxergava no Unity Catalog:
  - private: só quem rodou;
  - shared:  quem rodou e quem enxerga, com o próprio login, todos os schemas e Genie Agents do scan.

As validações de perguntas (aba Validar) ficam em outra tabela e só quem rodou vê.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Any

from core import Ctx, DatabricksError, q

ENDPOINT = os.getenv("LAKEBASE_ENDPOINT", "")
VISIBILITY = ("private", "shared")
T = "ontology_workbench.scans"
SUMMARY = ("id, created_at, owner, visibility, identity, schemas, scope_schemas, spaces, space_ids, "
           "overall, layers, elapsed_s")
# Validações de perguntas: só quem rodou vê, porque a resposta depende do que essa pessoa enxerga.
V = "ontology_workbench.validations"
V_SUMMARY = "id, created_at, target, space_id, scope_schemas, questions, accuracy, summary"

DDL = f"""
CREATE SCHEMA IF NOT EXISTS ontology_workbench;
CREATE TABLE IF NOT EXISTS {T} (
  id            BIGSERIAL PRIMARY KEY,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  owner         TEXT NOT NULL,
  visibility    TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'shared')),
  identity      TEXT,
  schemas       JSONB NOT NULL,  -- o que foi pedido (catalogo.schema ou catalogo.*)
  scope_schemas JSONB NOT NULL,  -- os schemas que o scan resolveu e leu
  spaces        JSONB NOT NULL,  -- Genie Agents pedidos
  space_ids     JSONB NOT NULL,  -- Genie Agents que o scan leu
  overrides     JSONB NOT NULL,
  overall       INTEGER,
  layers        JSONB,
  elapsed_s     DOUBLE PRECISION,
  result        JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS scans_owner_idx ON {T} (owner, created_at DESC);
CREATE INDEX IF NOT EXISTS scans_shared_idx ON {T} (created_at DESC) WHERE visibility = 'shared';
CREATE TABLE IF NOT EXISTS {V} (
  id            BIGSERIAL PRIMARY KEY,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  owner         TEXT NOT NULL,
  target        TEXT NOT NULL,   -- one (Genie One) ou agent
  space_id      TEXT,
  scope_schemas JSONB NOT NULL,
  questions     INTEGER NOT NULL,
  accuracy      INTEGER,
  summary       JSONB NOT NULL,  -- contagens, veredito por pergunta e a assinatura do conjunto de perguntas
  result        JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS validations_owner_idx ON {V} (owner, created_at DESC);
"""

_pool = None
_pool_lock = threading.Lock()


class HistoryError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def enabled() -> bool:
    return bool(ENDPOINT and os.getenv("PGHOST") and os.getenv("PGUSER"))


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is not None:
            return _pool
        import psycopg
        from databricks.sdk import WorkspaceClient
        from psycopg_pool import ConnectionPool

        w = WorkspaceClient()

        class OAuthConnection(psycopg.Connection):
            # O token do Lakebase vale 1 hora; cada conexão nova pede um.
            @classmethod
            def connect(cls, conninfo="", **kwargs):
                kwargs["password"] = w.postgres.generate_database_credential(endpoint=ENDPOINT).token
                return super().connect(conninfo, **kwargs)

        conninfo = (f"host={os.environ['PGHOST']} port={os.getenv('PGPORT', '5432')} "
                    f"dbname={os.getenv('PGDATABASE', 'databricks_postgres')} user={os.environ['PGUSER']} "
                    f"sslmode={os.getenv('PGSSLMODE', 'require')}")
        pool = ConnectionPool(conninfo=conninfo, connection_class=OAuthConnection, min_size=0, max_size=4,
                              max_lifetime=2700, kwargs={"autocommit": True}, open=False)
        pool.open(wait=False)
        try:
            # A conexão pode demorar alguns segundos quando o Lakebase está suspenso.
            with pool.connection(timeout=60) as conn:
                conn.execute(DDL)
        except Exception:
            pool.close()
            raise
        _pool = pool
        return _pool


def _run(sql: str, params: tuple = (), fetch: bool = True) -> list[dict[str, Any]]:
    import psycopg

    for attempt in (1, 2):
        try:
            with _get_pool().connection(timeout=60) as conn:
                cur = conn.execute(sql, params)
                if not fetch or cur.description is None:
                    return [{"rowcount": cur.rowcount}]
                cols = [c.name for c in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]
        except psycopg.OperationalError:
            if attempt == 2:
                raise
    return []


def _jsonb(value: Any):
    from psycopg.types.json import Jsonb

    # O jsonb do Postgres recusa \u0000, e as descrições das tag policies às vezes trazem caracteres de controle.
    return Jsonb(value, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str).replace("\\u0000", ""))


def _owner(ctx: Ctx) -> str:
    return (ctx.user_email or "local").lower()


def _meta(row: dict[str, Any], me: str) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "result"}
    out["created_at"] = row["created_at"].isoformat()
    out["mine"] = row["owner"] == me
    return out


def save(ctx: Ctx, visibility: str, schemas: list[str], spaces: list[str],
         overrides: dict[str, str], scan: dict[str, Any]) -> dict[str, Any]:
    scope = sorted({s["schema"].lower() for s in scan.get("scope", [])})
    space_ids = sorted({s["space_id"] for s in scan.get("spaces", []) if s.get("space_id")})
    layers = [{k: l.get(k) for k in ("layer", "name", "score")} for l in scan.get("layers", [])]
    row = _run(
        f"INSERT INTO {T} (owner, visibility, identity, schemas, scope_schemas, spaces, space_ids, overrides, "
        f"overall, layers, elapsed_s, result) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        f"RETURNING {SUMMARY}",
        (_owner(ctx), visibility, scan.get("identity"), _jsonb(schemas), _jsonb(scope), _jsonb(spaces),
         _jsonb(space_ids), _jsonb(overrides), scan.get("overall"), _jsonb(layers), scan.get("elapsed_s"),
         _jsonb(scan)))[0]
    return _meta(row, _owner(ctx))


def _access(ctx: Ctx, rows: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """Schemas e Genie Agents que a pessoa logada enxerga, entre os citados nos scans."""
    schemas = {s for r in rows for s in r["scope_schemas"]}
    spaces = {s for r in rows for s in r["space_ids"]}
    if not ctx.user_token:
        return set(), set()
    seen: set[str] = set()
    if schemas:
        lits = ", ".join(f"'{q(s)}'" for s in sorted(schemas))
        found = ctx.sql("SELECT lower(catalog_name) || '.' || lower(schema_name) AS s "
                        "FROM system.information_schema.schemata "
                        f"WHERE lower(catalog_name) || '.' || lower(schema_name) IN ({lits})", user_only=True)
        seen = {r["s"] for r in found}
    ok_spaces: set[str] = set()
    for sid in spaces:
        try:
            ctx.api("GET", f"/api/2.0/genie/spaces/{sid}", user_only=True)
            ok_spaces.add(sid)
        except DatabricksError:
            pass
    return seen, ok_spaces


def _visible(ctx: Ctx, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    seen, ok_spaces = _access(ctx, rows)
    return [r for r in rows if set(r["scope_schemas"]) <= seen and set(r["space_ids"]) <= ok_spaces]


def list_for(ctx: Ctx, limit: int = 100) -> list[dict[str, Any]]:
    me = _owner(ctx)
    own = _run(f"SELECT {SUMMARY} FROM {T} WHERE owner = %s ORDER BY created_at DESC LIMIT %s", (me, limit))
    shared = _run(f"SELECT {SUMMARY} FROM {T} WHERE visibility = 'shared' AND owner <> %s "
                  f"ORDER BY created_at DESC LIMIT %s", (me, limit))
    items = own + _visible(ctx, shared)
    items.sort(key=lambda r: r["created_at"], reverse=True)
    return [_meta(r, me) for r in items]


def get(ctx: Ctx, scan_id: int) -> dict[str, Any]:
    rows = _run(f"SELECT {SUMMARY}, overrides, result FROM {T} WHERE id = %s", (scan_id,))
    if not rows:
        raise HistoryError(404, "Scan não encontrado.")
    row, me = rows[0], _owner(ctx)
    if row["owner"] != me and (row["visibility"] != "shared" or not _visible(ctx, [row])):
        # Mesma resposta de "não existe" para não revelar scans de outras pessoas.
        raise HistoryError(404, "Scan não encontrado.")
    out = _meta(row, me)
    out["result"] = row["result"]
    return out


def set_visibility(ctx: Ctx, scan_id: int, visibility: str) -> dict[str, Any]:
    if visibility not in VISIBILITY:
        raise HistoryError(400, "Visibilidade inválida.")
    rows = _run(f"UPDATE {T} SET visibility = %s WHERE id = %s AND owner = %s RETURNING {SUMMARY}",
                (visibility, scan_id, _owner(ctx)))
    if not rows:
        raise HistoryError(404, "Só quem rodou o scan pode mudar quem vê.")
    return _meta(rows[0], _owner(ctx))


def delete(ctx: Ctx, scan_id: int) -> None:
    res = _run(f"DELETE FROM {T} WHERE id = %s AND owner = %s", (scan_id, _owner(ctx)), fetch=False)
    if not res or not res[0]["rowcount"]:
        raise HistoryError(404, "Só quem rodou o scan pode excluir.")


def question_set(questions: list[str]) -> str:
    """Assinatura do conjunto de perguntas: acurácia só se compara entre rodadas com as mesmas perguntas."""
    norm = sorted({" ".join(x.lower().split()) for x in questions if x.strip()})
    return hashlib.sha1("\n".join(norm).encode()).hexdigest()[:12]


def _vmeta(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "result"}
    out["created_at"] = row["created_at"].isoformat()
    return out


def save_validation(ctx: Ctx, target: str, space_id: str, scope_schemas: list[str],
                    res: dict[str, Any]) -> dict[str, Any]:
    results = res.get("results") or []
    summary = {k: res.get(k) for k in ("assets_ok", "assets_total", "official_ok", "value_ok", "value_total")}
    summary["verdicts"] = [[r.get("question", ""), r.get("verdict", "")] for r in results]
    summary["question_set"] = question_set([r.get("question", "") for r in results])
    row = _run(
        f"INSERT INTO {V} (owner, target, space_id, scope_schemas, questions, accuracy, summary, result) "
        f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {V_SUMMARY}",
        (_owner(ctx), target, space_id or None, _jsonb(sorted(scope_schemas)), len(results), res.get("accuracy"),
         _jsonb(summary), _jsonb(res)))[0]
    return _vmeta(row)


def list_validations(ctx: Ctx, limit: int = 50) -> list[dict[str, Any]]:
    rows = _run(f"SELECT {V_SUMMARY} FROM {V} WHERE owner = %s ORDER BY created_at DESC LIMIT %s",
                (_owner(ctx), limit))
    return [_vmeta(r) for r in rows]


def get_validation(ctx: Ctx, vid: int) -> dict[str, Any]:
    rows = _run(f"SELECT {V_SUMMARY}, result FROM {V} WHERE id = %s AND owner = %s", (vid, _owner(ctx)))
    if not rows:
        raise HistoryError(404, "Validação não encontrada.")
    out = _vmeta(rows[0])
    out["result"] = rows[0]["result"]
    return out


def app_conversation_ids(days: int = 15) -> set[str]:
    """Conversas do Genie One abertas pela aba Validar (de qualquer pessoa), para tirar do uso real no L5.5."""
    rows = _run(f"SELECT DISTINCT r->>'conversation_id' c FROM {V}, jsonb_array_elements(result->'results') r "
                f"WHERE created_at > now() - make_interval(days => %s) AND r ? 'conversation_id'", (days,))
    return {r["c"] for r in rows if r.get("c")}
