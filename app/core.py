"""
Acesso ao workspace: autenticacao (OBO com fallback pro SP do app), SQL e REST.

O scan roda com a identidade de quem abre o app (OBO), entao o resultado reflete o
que aquela pessoa enxerga no Unity Catalog, que e exatamente o que o Genie Ontology
enxerga quando ela pergunta. APIs sem scope OBO caem pro service principal do app e
a UI avisa qual identidade foi usada.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

import requests

WAREHOUSE_ID = os.getenv("DATABRICKS_WAREHOUSE_ID", "")
LLM_ENDPOINT = os.getenv("LLM_ENDPOINT", "databricks-claude-sonnet-4-5")

_sp_lock = threading.Lock()
_sp_cache: dict[str, Any] = {}


class DatabricksError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def host() -> str:
    h = os.getenv("DATABRICKS_HOST", "")
    if h and not h.startswith("http"):
        h = f"https://{h}"
    return h.rstrip("/")


def sp_token() -> str | None:
    cid = os.getenv("DATABRICKS_CLIENT_ID")
    secret = os.getenv("DATABRICKS_CLIENT_SECRET")
    if not (cid and secret):
        return None
    with _sp_lock:
        if _sp_cache.get("exp", 0) > time.time() + 60:
            return _sp_cache["token"]
        r = requests.post(
            f"{host()}/oidc/v1/token",
            auth=(cid, secret),
            data={"grant_type": "client_credentials", "scope": "all-apis"},
            timeout=30,
        )
        r.raise_for_status()
        payload = r.json()
        _sp_cache["token"] = payload["access_token"]
        _sp_cache["exp"] = time.time() + payload.get("expires_in", 3600)
        return _sp_cache["token"]


class Ctx:
    """Credenciais de uma requisicao. Seguro para uso em threads."""

    def __init__(self, user_token: str | None, user_email: str = ""):
        self.user_token = user_token
        self.user_email = user_email
        self._lock = threading.Lock()
        self.identities: set[str] = set()

    def _mark(self, ident: str) -> None:
        with self._lock:
            self.identities.add(ident)

    def identity_label(self) -> str:
        if self.identities == {"user"}:
            return "usuário logado"
        if self.identities == {"sp"}:
            return "service principal do app"
        if self.identities:
            return "usuário logado + service principal do app"
        return "desconhecida"

    def api(self, method: str, path: str, *, user_only: bool = False, sp_only: bool = False,
            timeout: int = 60, **kw) -> dict[str, Any]:
        def call(tok: str):
            return requests.request(
                method, f"{host()}{path}",
                headers={"Authorization": f"Bearer {tok}"}, timeout=timeout, **kw,
            )

        tok_user = None if sp_only else self.user_token
        if tok_user:
            r = call(tok_user)
            ident = "user"
            if r.status_code in (401, 403) and not user_only and sp_token():
                r = call(sp_token())
                ident = "sp"
        else:
            if user_only:
                raise DatabricksError(401, "Esta ação exige o login do usuário (OBO).")
            tok = sp_token()
            if not tok:
                raise DatabricksError(500, "Sem credencial: nem OBO nem service principal.")
            r = call(tok)
            ident = "sp"
        self._mark(ident)
        if r.status_code >= 400:
            raise DatabricksError(r.status_code, f"{path}: {r.text[:400]}")
        # Algumas APIs (tag-policies) devolvem caracteres de controle nas descricoes.
        return json.loads(r.text, strict=False) if r.text else {}

    def sql(self, statement: str, *, user_only: bool = False, timeout_s: int = 170) -> list[dict[str, Any]]:
        """Executa SQL no warehouse e devolve linhas como dicts."""
        if not WAREHOUSE_ID:
            raise DatabricksError(500, "DATABRICKS_WAREHOUSE_ID não configurado no app.yaml.")
        out = self.api(
            "POST", "/api/2.0/sql/statements", user_only=user_only,
            json={
                "warehouse_id": WAREHOUSE_ID,
                "statement": statement,
                "wait_timeout": "30s",
                "on_wait_timeout": "CONTINUE",
                "disposition": "INLINE",
                "format": "JSON_ARRAY",
            },
        )
        deadline = time.time() + timeout_s
        while out.get("status", {}).get("state") in ("PENDING", "RUNNING"):
            if time.time() > deadline:
                raise DatabricksError(504, "Consulta excedeu o tempo limite.")
            time.sleep(1.5)
            out = self.api("GET", f"/api/2.0/sql/statements/{out['statement_id']}", user_only=user_only)
        state = out.get("status", {}).get("state")
        if state != "SUCCEEDED":
            msg = out.get("status", {}).get("error", {}).get("message", state)
            raise DatabricksError(400, msg[:500])
        cols = [c["name"] for c in out.get("manifest", {}).get("schema", {}).get("columns", [])]
        rows = out.get("result", {}).get("data_array") or []
        # Resultados grandes vem em chunks.
        next_chunk = out.get("result", {}).get("next_chunk_internal_link")
        while next_chunk:
            part = self.api("GET", next_chunk, user_only=user_only)
            rows.extend(part.get("data_array") or [])
            next_chunk = part.get("next_chunk_internal_link")
        return [dict(zip(cols, r)) for r in rows]

    def llm(self, messages: list[dict[str, str]], max_tokens: int = 4000, temperature: float = 0.2) -> str:
        """Chama o endpoint de Foundation Model com o SP do app (recurso do app)."""
        out = self.api(
            "POST", f"/serving-endpoints/{LLM_ENDPOINT}/invocations", sp_only=bool(sp_token()),
            timeout=180,
            json={"messages": messages, "max_tokens": max_tokens, "temperature": temperature},
        )
        content = out["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content


def q(value: str) -> str:
    """Escapa literal de string SQL."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def ident(*parts: str) -> str:
    """Identificador com crases: `cat`.`sch`.`tab`."""
    return ".".join("`" + p.replace("`", "``") + "`" for p in parts)
