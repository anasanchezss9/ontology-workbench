"""
Correcoes propostas a partir do scan. Nada e aplicado sem revisao: cada proposta vira
um SQL que a pessoa le, edita se quiser, e aplica com a propria identidade (OBO).

Mesma ideia do dbxmetagen citado no guia: a IA faz o primeiro rascunho, a pessoa aprova.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import re
from typing import Any

import yaml

from checks import SENSITIVE_RE, KEY_RE, CERT_TAG, _stem, _type_family, metric_view_yaml
from core import Ctx, DatabricksError, ident, q

MAX_TABLES_LLM = 8

ALLOWED = [
    re.compile(r"^COMMENT\s+ON\s+(TABLE|VIEW|COLUMN)\s", re.I),
    re.compile(r"^ALTER\s+(TABLE|VIEW)\s+\S+\s+(SET\s+TAGS|UNSET\s+TAGS|OWNER\s+TO|ADD\s+CONSTRAINT)\s", re.I),
    re.compile(r"^ALTER\s+TABLE\s+\S+\s+ALTER\s+COLUMN\s+\S+\s+(SET\s+TAGS|SET\s+NOT\s+NULL|SET\s+MASK|COMMENT)\b", re.I),
    re.compile(r"^CREATE\s+OR\s+REPLACE\s+VIEW\s+\S+\s+WITH\s+METRICS\s+LANGUAGE\s+YAML\s", re.I),
    re.compile(r"^REVOKE\s+[A-Z ]+\s+ON\s+(CATALOG|SCHEMA|TABLE)\s+\S+\s+FROM\s", re.I),
    re.compile(r"^CREATE\s+FUNCTION\s+IF\s+NOT\s+EXISTS\s+\S+\s*\(v\s+STRING\)\s+RETURNS\s+STRING\s+RETURN\s+CASE\s+WHEN\s+is_account_group_member\(", re.I),
]


def _split(fqname: str) -> tuple[str, str, str]:
    p = fqname.replace("`", "").split(".")
    if len(p) < 3:
        raise ValueError(f"Nome inválido: {fqname}")
    return p[0], p[1], p[2]


def _tname(fqname: str) -> str:
    return ident(*_split(fqname))


def _kind(meta: dict, fqname: str) -> str:
    t = (meta.get("table_types") or {}).get(fqname.lower(), "MANAGED")
    return "VIEW" if t in ("VIEW", "METRIC_VIEW", "MATERIALIZED_VIEW") else "TABLE"


def _json_block(text: str) -> Any:
    m = re.search(r"```(?:json|yaml)?\s*(.*?)```", text, re.S)
    body = m.group(1) if m else text
    start = min([i for i in (body.find("{"), body.find("[")) if i >= 0], default=0)
    return json.loads(body[start:])


def _yaml_block(text: str) -> str:
    m = re.search(r"```(?:yaml|yml)?\s*(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def _columns(ctx: Ctx, fqname: str) -> list[dict]:
    info = ctx.api("GET", f"/api/2.1/unity-catalog/tables/{fqname}")
    return [{"name": c["name"], "type": c.get("type_text") or c.get("type_name"), "comment": c.get("comment") or ""}
            for c in info.get("columns") or []] + [{"_table_comment": info.get("comment") or ""}]


def _sample(ctx: Ctx, fqname: str, n: int = 5) -> list[dict]:
    try:
        return ctx.sql(f"SELECT * FROM {_tname(fqname)} LIMIT {n}")
    except DatabricksError:
        return []


# ------------------------------------------------------------------ geradores

def gen_comments(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    targets = [t for t in dict.fromkeys(targets)][:MAX_TABLES_LLM]

    def one(t: str) -> list[dict]:
        try:
            cols = _columns(ctx, t)
        except DatabricksError as e:
            return [{"object": t, "sql": "", "note": f"Não consegui ler a tabela: {e.message[:200]}"}]
        tcomment = cols.pop()["_table_comment"]
        sample = _sample(ctx, t)
        prompt = (
            "Você documenta tabelas no Unity Catalog para que agentes de IA (Genie) entendam o negócio.\n"
            f"Tabela: {t}\nComentário atual da tabela: {tcomment or '(vazio)'}\n"
            f"Colunas (nome, tipo, comentário atual): {json.dumps(cols, ensure_ascii=False)}\n"
            f"Amostra de linhas: {json.dumps(sample[:5], ensure_ascii=False, default=str)[:3500]}\n\n"
            "Escreva em português do Brasil, para um analista novo:\n"
            "- table_comment: o que a tabela representa, o grão (uma linha = ?), o uso de negócio e ressalvas. 1 a 3 frases.\n"
            "- columns: para CADA coluna sem comentário, uma frase curta com significado, unidade/moeda e valores possíveis.\n"
            "Não invente regra de negócio que os dados não sustentem; se for incerto, diga 'provável'.\n"
            'Responda só JSON: {"table_comment": "...", "columns": {"coluna": "comentário"}}'
        )
        try:
            out = _json_block(ctx.llm([{"role": "user", "content": prompt}], max_tokens=3000))
        except (DatabricksError, ValueError, KeyError) as e:
            return [{"object": t, "sql": "", "note": f"IA não respondeu um JSON válido: {str(e)[:150]}"}]
        props = []
        tc = (out.get("table_comment") or "").strip()
        if tc and len(tcomment or "") < 15:
            props.append({"object": t, "sql": f"COMMENT ON {_kind(meta, t)} {_tname(t)} IS '{q(tc)}'",
                          "note": "Descrição da tabela (rascunho da IA)"})
        existing = {c["name"]: c["comment"] for c in cols}
        for cname, ctext in (out.get("columns") or {}).items():
            if cname in existing and not existing[cname].strip() and str(ctext).strip():
                props.append({"object": f"{t}.{cname}",
                              "sql": f"COMMENT ON COLUMN {_tname(t)}.{ident(cname)} IS '{q(str(ctext).strip())}'",
                              "note": "Comentário de coluna (rascunho da IA)"})
        return props

    out: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        for props in pool.map(one, targets):
            out.extend(props)
    return out


# Tags de sistema do Data Classification. Politicas ABAC podem casar com elas.
CLASS_TAGS = {
    "cpf": "class.br_cpf", "cnpj": "class.br_cnpj", "rg": "class.br_rg",
    "email": "class.email_address", "e_mail": "class.email_address",
    "telefone": "class.phone_number", "celular": "class.phone_number", "phone": "class.phone_number",
    "fone": "class.phone_number", "whatsapp": "class.phone_number",
    "endereco": "class.street_address", "address": "class.street_address", "logradouro": "class.street_address",
    "nascimento": "class.date_of_birth", "birth": "class.date_of_birth", "birthdate": "class.date_of_birth",
    "dt_nasc": "class.date_of_birth", "cartao": "class.credit_card", "card_number": "class.credit_card",
    "pan": "class.credit_card", "ip_address": "class.ip_address", "passaporte": "class.passport",
    "passport": "class.passport",
}


def gen_tags_pii(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    governed = meta.get("governed") or {}
    props = []
    for col_fq in dict.fromkeys(targets):
        parts = col_fq.split(".")
        if len(parts) < 4:
            continue
        t, c = ".".join(parts[:3]), parts[3]
        m = SENSITIVE_RE.search(c)
        token = (m.group(2) if m else "").lower()
        if _kind(meta, t) == "VIEW":
            props.append({"object": col_fq, "sql": "", "note": "É view: aplique a tag na tabela de origem."})
            continue
        key = CLASS_TAGS.get(token)
        if key and (not governed or key in governed):
            tag_sql, note = f"'{key}'", "Tag do Data Classification; políticas ABAC podem casar com ela."
        else:
            vals = governed.get("pii") or []
            val = token if (not vals or token in vals) else vals[0]
            tag_sql = f"'pii' = '{q(val or 'pessoal')}'"
            note = f"Valores aprovados para pii: {', '.join(vals)}." if vals else "Tag livre: peça uma governed tag de PII."
        props.append({"object": col_fq,
                      "sql": f"ALTER TABLE {_tname(t)} ALTER COLUMN {ident(c)} SET TAGS ({tag_sql})", "note": note})
    return props


def gen_tags_domain(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    governed = meta.get("governed") or {}
    allowed = governed.get("dominio") or []
    props = []
    for t in dict.fromkeys(targets):
        c, s, n = _split(t)
        dom = re.sub(r"(^|_)(gold|ouro|curated|curado|mart|silver|prata|bronze|raw)($|_)", "", s) or s
        if allowed and dom not in allowed:
            note = f"`dominio` é governed tag; valores aprovados: {', '.join(allowed)}. Troque antes de aplicar."
        else:
            note = "Ajuste o domínio e acrescente o dono antes de aplicar."
        props.append({"object": t,
                      "sql": f"ALTER {_kind(meta, t)} {_tname(t)} SET TAGS ('dominio' = '{q(dom)}')", "note": note})
    return props


def gen_pk(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    guessed = meta.get("guessed_pk") or {}

    def one(t: str) -> dict:
        col = guessed.get(t.lower())
        if not col:
            try:
                cols = _columns(ctx, t)[:-1]
            except DatabricksError as e:
                return {"object": t, "sql": "", "note": e.message[:200]}
            keys = [c["name"] for c in cols if KEY_RE.match(c["name"])]
            stem = _stem(_split(t)[2])
            keys.sort(key=lambda n: (stem not in n.lower(), n))
            if not keys:
                return {"object": t, "sql": "", "note": "Nenhuma coluna com cara de chave. Defina a PK manualmente."}
            col = keys[0]
        try:
            r = ctx.sql(f"SELECT count(*) n, count(DISTINCT {ident(col)}) d, count_if({ident(col)} IS NULL) nulos "
                        f"FROM {_tname(t)}")[0]
        except DatabricksError as e:
            return {"object": t, "sql": "", "note": f"Não consegui validar {col}: {e.message[:200]}"}
        n, dist, nul = int(r["n"]), int(r["d"]), int(r["nulos"])
        if n != dist or nul:
            return {"object": t, "sql": "",
                    "note": f"{col} não serve como PK: {n} linhas, {dist} distintos, {nul} nulos. "
                            f"Concilie a entidade (camada 0) antes."}
        name = f"pk_{_split(t)[2]}"[:120]
        return {"object": t,
                "sql": [f"ALTER TABLE {_tname(t)} ALTER COLUMN {ident(col)} SET NOT NULL",
                        f"ALTER TABLE {_tname(t)} ADD CONSTRAINT {ident(name)} PRIMARY KEY ({ident(col)})"],
                "note": f"{col}: {n} linhas, todas distintas e sem nulos."}

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, list(dict.fromkeys(targets))[:40]))


def gen_fk(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    wanted = {t.lower() for t in targets}
    rels = [r for r in meta.get("fk_missing") or [] if f"{r[0]}.{r[1]}".lower() in wanted] or (meta.get("fk_missing") or [])

    def one(rel: list[str]) -> dict:
        a, c, b = rel[:3]
        obj = f"{a}.{c} → {b}"
        ta, tb = (rel[3:5] + ["", ""])[:2]
        if ta and tb and _type_family(ta) != _type_family(tb):
            return {"object": obj, "sql": "",
                    "note": f"Tipos diferentes ({ta} na fato, {tb} na dimensão): a FK falharia. "
                            f"Padronize a chave antes (check L0.3)."}
        try:
            r = ctx.sql(f"SELECT count(*) orfas FROM {_tname(a)} x LEFT ANTI JOIN {_tname(b)} y "
                        f"ON x.{ident(c)} = y.{ident(c)} WHERE x.{ident(c)} IS NOT NULL")[0]
            orf = int(r["orfas"])
        except DatabricksError as e:
            return {"object": obj, "sql": "", "note": f"Não consegui validar: {e.message[:200]}"}
        name = f"fk_{_split(a)[2]}_{c}"[:120]
        note = "Sem órfãos: todo valor existe na dimensão." if orf == 0 else \
            f"Atenção: {orf} linha(s) sem correspondência na dimensão. A FK é informativa, mas corrija a carga."
        return {"object": obj, "sql": f"ALTER TABLE {_tname(a)} ADD CONSTRAINT {ident(name)} FOREIGN KEY ({ident(c)}) "
                                      f"REFERENCES {_tname(b)} ({ident(c)})",
                "note": note + " Requer PK declarada em " + b + "."}

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, rels[:40]))


MV_RULES = """Formato (Metric View YAML version 1.1):
version: 1.1
comment: "<o que a Metric View mede>"
source: <catalogo.schema.fato>
joins:
  - name: <alias>
    source: <catalogo.schema.dimensao>
    on: source.<chave> = <alias>.<chave>
dimensions:
  - name: <nome_snake_case>
    expr: <coluna ou expressão, use alias.coluna para dimensões>
    display_name: <Nome amigável>
    comment: <descrição>
    synonyms: [<2 a 4 sinônimos em pt-BR>]
measures:
  - name: <nome_snake_case>
    expr: <agregação, ex.: SUM(valor_liquido)>
    display_name: <Nome amigável>
    comment: <definição de negócio>
    synonyms: [<2 a 4 sinônimos>]
    format:
      type: currency
      currency_code: BRL
Regras: use só colunas que existem; para contagens use format type number; para percentuais type percentage.
Se houver coluna DATE ou TIMESTAMP, inclua uma dimensão de mês com DATE_TRUNC('MONTH', <coluna>); nunca aplique DATE_TRUNC em texto.
Responda só o YAML."""


def _dry_run_mv(ctx: Ctx, body: str) -> str | None:
    """Testa o YAML sem criar nada: EXPLAIN não valida Metric View, então roda as expressões num SELECT."""
    try:
        spec = yaml.safe_load(body) or {}
    except yaml.YAMLError as e:
        return f"YAML inválido: {e}"
    if not isinstance(spec, dict) or not spec.get("source") or not spec.get("measures"):
        return "YAML sem source ou sem measures."
    try:
        # PyYAML (YAML 1.1) lê a chave `on` como o booleano True.
        joins = "".join(f" LEFT JOIN {j['source']} AS {j['name']} ON {j.get('on', j.get(True))}"
                        for j in spec.get("joins") or [] if isinstance(j, dict))
        frm = f"{spec['source']} AS source{joins}"
        for key in ("measures", "dimensions"):
            exprs = [str(it["expr"]) for it in spec.get(key) or [] if isinstance(it, dict) and it.get("expr")]
            if exprs:
                ctx.sql(f"SELECT {', '.join(exprs)} FROM {frm} LIMIT 1")
    except (DatabricksError, KeyError) as e:
        return getattr(e, "message", str(e))[:400]
    return None


def gen_metric_view(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    types = meta.get("table_types") or {}
    guessed = meta.get("guessed_pk") or {}

    def one(t: str) -> dict:
        c, s, n = _split(t)
        try:
            cols = _columns(ctx, t)[:-1]
        except DatabricksError as e:
            return {"object": t, "sql": "", "note": e.message[:200]}
        names = {x["name"].lower() for x in cols}
        dims = []
        for other, pkc in guessed.items():
            if other != t.lower() and pkc in names and other.startswith(f"{c}.{s}.".lower()):
                try:
                    dims.append({"tabela": other, "chave": pkc, "colunas": _columns(ctx, other)[:-1]})
                except DatabricksError:
                    pass
        prompt = (
            "Crie uma Metric View do Unity Catalog para os KPIs desta tabela fato, para o Genie responder "
            "perguntas de negócio com uma definição única.\n"
            f"Fato: {t}\nColunas: {json.dumps(cols, ensure_ascii=False)}\n"
            f"Dimensões ligáveis: {json.dumps(dims, ensure_ascii=False)[:6000]}\n\n{MV_RULES}"
        )
        messages = [{"role": "user", "content": prompt}]
        body, err = "", None
        for _ in range(3):
            try:
                body = _yaml_block(ctx.llm(messages, max_tokens=3500))
            except DatabricksError as e:
                return {"object": t, "sql": "", "note": f"IA indisponível: {e.message[:200]}"}
            err = _dry_run_mv(ctx, body)
            if not err:
                break
            messages += [{"role": "assistant", "content": body},
                         {"role": "user", "content": f"Esse YAML falhou no teste contra os dados: {err}\nCorrija e responda só o YAML."}]
        mv = f"mv_{_stem(n)}"
        note = (f"Rascunho sobre {t} com {len(dims)} dimensão(ões), expressões testadas nos dados. "
                f"Revise medidas e filtros antes de aplicar.") if not err else \
            f"Atenção: o rascunho ainda falha no teste ({err[:160]}). Corrija o YAML antes de aplicar."
        return {"object": f"{c}.{s}.{mv}",
                "sql": f"CREATE OR REPLACE VIEW {ident(c, s, mv)} WITH METRICS LANGUAGE YAML AS $$\n{body}\n$$",
                "note": note}

    targets = [t for t in dict.fromkeys(targets) if types.get(t.lower(), "MANAGED") != "METRIC_VIEW"][:4]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(one, targets))


def gen_mv_synonyms(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    def one(t: str) -> dict:
        try:
            current = metric_view_yaml(ctx, t)
        except DatabricksError as e:
            return {"object": t, "sql": "", "note": e.message[:200]}
        prompt = (
            "Melhore esta Metric View para agentes de IA. NÃO acrescente nem remova dimensões ou medidas e NÃO mude "
            "nenhum name, expr, source, joins ou filter: só acrescente metadados.\n"
            "Em cada dimensão e medida: display_name, comment e synonyms (2 a 4, pt-BR). Nas medidas, format "
            "(currency com currency_code BRL para valores em reais, number para contagens, percentage para taxas). "
            "No topo, comment se faltar.\n"
            f"YAML atual:\n{current}\n\nResponda só o YAML completo."
        )
        try:
            body = _yaml_block(ctx.llm([{"role": "user", "content": prompt}], max_tokens=4000))
        except DatabricksError as e:
            return {"object": t, "sql": "", "note": f"IA indisponível: {e.message[:200]}"}
        return {"object": t,
                "sql": f"CREATE OR REPLACE VIEW {_tname(t)} WITH METRICS LANGUAGE YAML AS $$\n{body}\n$$",
                "note": "Só metadados para agentes. Confira se nenhum expr mudou."}

    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(one, list(dict.fromkeys(targets))[:6]))


def _cert(value: str, note: str):
    def gen(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
        return [{"object": t, "sql": f"ALTER {_kind(meta, t)} {_tname(t)} SET TAGS ('{CERT_TAG}' = '{value}')",
                 "note": note} for t in dict.fromkeys(targets) if t.count(".") == 2]
    return gen


def gen_revoke(ctx: Ctx, targets: list[dict], meta: dict) -> list[dict]:
    props = []
    for ev in targets:
        obj = ev.get("objeto", "")
        m = re.match(r"^(.+?) para `(.+)`$", ev.get("detalhe", ""))
        if not m:
            continue
        priv, who = m.group(1), m.group(2)
        kind = {1: "CATALOG", 2: "SCHEMA", 3: "TABLE"}[min(3, obj.count(".") + 1)]
        note = "Antes de aplicar, conceda o acesso ao grupo de engenharia que precisa da camada."
        if kind == "CATALOG":
            note = ("Grant no CATÁLOGO inteiro: revogar tira o acesso de todos a todos os schemas, inclusive o gold. "
                    "Prefira conceder SELECT por schema curado antes. ") + note
        props.append({"object": obj, "risky": True,
                      "sql": f"REVOKE {priv} ON {kind} {ident(*obj.split('.'))} FROM `{who}`", "note": note})
    return props


def gen_mask(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    props, funcs = [], set()
    for col_fq in dict.fromkeys(targets):
        parts = col_fq.split(".")
        if len(parts) < 4:
            continue
        c, s, t, col = parts[0], parts[1], parts[2], parts[3]
        fn = ident(c, s, "mascara_pii")
        if (c, s) not in funcs:
            funcs.add((c, s))
            props.append({"object": f"{c}.{s}.mascara_pii",
                          "sql": f"CREATE FUNCTION IF NOT EXISTS {fn}(v STRING) RETURNS STRING RETURN "
                                 f"CASE WHEN is_account_group_member('acesso-pii') THEN v ELSE '***' END",
                          "note": "Troque 'acesso-pii' pelo grupo autorizado. Aplique antes das máscaras."})
        props.append({"object": col_fq,
                      "sql": f"ALTER TABLE {ident(c, s, t)} ALTER COLUMN {ident(col)} SET MASK {fn}",
                      "note": "Só para colunas STRING. Em escala, prefira uma política ABAC pela tag pii."})
    return props


def gen_owner(ctx: Ctx, targets: list[str], meta: dict) -> list[dict]:
    return [{"object": t, "sql": f"ALTER {_kind(meta, t)} {_tname(t)} OWNER TO `dono-do-dominio`",
             "note": "Troque `dono-do-dominio` pelo grupo responsável pelo domínio."}
            for t in dict.fromkeys(targets) if t.count(".") == 2]


GENERATORS = {
    "comments": gen_comments,
    "tags_pii": gen_tags_pii,
    "tags_domain": gen_tags_domain,
    "pk": gen_pk,
    "fk": gen_fk,
    "metric_view": gen_metric_view,
    "mv_synonyms": gen_mv_synonyms,
    "certify": _cert("certified", "Certifique só o que o dono do dado garante."),
    "deprecate": _cert("deprecated", "Sem leitura há 90+ dias. Confirme com o dono antes."),
    "deprecate_raw": _cert("deprecated", "Tabela bruta consumida por análise. Aponte os consumidores para o gold."),
    "revoke_broad": gen_revoke,
    "mask": gen_mask,
    "owner_group": gen_owner,
}


# Mudam quem acessa o dado: a UI nao pre-seleciona.
RISKY_KINDS = {"revoke_broad", "mask", "owner_group"}


def propose(ctx: Ctx, kind: str, evidence: list[dict], meta: dict) -> list[dict]:
    gen = GENERATORS.get(kind)
    if not gen:
        raise ValueError(f"Correção desconhecida: {kind}")
    if kind == "revoke_broad":
        props = gen(ctx, evidence, meta)
    else:
        targets = [e["objeto"].split(" → ")[0] for e in evidence if e.get("objeto")]
        props = gen(ctx, targets, meta)
    out = []
    for p in props:
        sqls = p["sql"] if isinstance(p["sql"], list) else ([p["sql"]] if p["sql"] else [])
        out.append({"object": p["object"], "statements": sqls, "note": p.get("note", ""),
                    "risky": bool(p.get("risky")) or kind in RISKY_KINDS})
    return out


def validate_statement(sql: str) -> str | None:
    s = sql.strip().rstrip(";").strip()
    if not s:
        return "SQL vazio."
    if not any(r.match(s) for r in ALLOWED):
        return "Comando fora da lista permitida (COMMENT, SET TAGS, constraints, máscara, Metric View, REVOKE, OWNER)."
    outside = re.sub(r"\$\$.*?\$\$", "", re.sub(r"'(?:\\.|[^'\\])*'", "''", s, flags=re.S), flags=re.S)
    if ";" in outside:
        return "Um comando por vez."
    return None


def apply(ctx: Ctx, statements: list[str]) -> list[dict]:
    results = []
    for sql in statements:
        err = validate_statement(sql)
        if err:
            results.append({"sql": sql, "ok": False, "message": err})
            continue
        try:
            ctx.sql(sql.strip().rstrip(";"), user_only=True)
            results.append({"sql": sql, "ok": True, "message": "Aplicado."})
        except DatabricksError as e:
            results.append({"sql": sql, "ok": False, "message": e.message[:400]})
    return results
