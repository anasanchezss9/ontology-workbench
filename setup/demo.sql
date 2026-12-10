-- Demo do Ontology Workbench: "Bela Raiz Cosméticos" (empresa fictícia de venda direta).
-- O setup.py troca {cat} e {p} e executa um comando por vez (separador: linha com ';;').
-- Recria os três schemas do zero: desfaz qualquer correção aplicada pelo app numa demo anterior.
-- Falhas plantadas, uma por check, para o scan ter o que mostrar:
--   L0.3  id_consultora é STRING na fato e BIGINT na dimensão
--   L0.4  tb_vendas_consolidado_v2 com 64 colunas e sem descrição
--   L1.x  quase nenhuma descrição, coluna ou tag; CPF, e-mail e telefone sem tag
--   L2.x  só dim_produto tem PK; nenhuma FK; fato_pedidos sem Metric View; mv_metas sem sinônimos
--   L3.3  só dim_produto certificada
--   L4.2  schema bronze liberado para `account users`
--   L4.3  CPF, e-mail e telefone sem máscara
--   L5.x  Genie Agent de demo lendo uma tabela bronze e sem benchmarks (criado pelo setup.py)

DROP SCHEMA IF EXISTS {cat}.{p}_ouro CASCADE
;;
DROP SCHEMA IF EXISTS {cat}.{p}_prata CASCADE
;;
DROP SCHEMA IF EXISTS {cat}.{p}_bronze CASCADE
;;
CREATE SCHEMA IF NOT EXISTS {cat}.{p}_bronze COMMENT 'Bela Raiz (fictícia): dados brutos do ERP e do CRM'
;;
CREATE SCHEMA IF NOT EXISTS {cat}.{p}_prata COMMENT 'Bela Raiz (fictícia): dados limpos'
;;
CREATE SCHEMA IF NOT EXISTS {cat}.{p}_ouro COMMENT 'Bela Raiz (fictícia): camada de consumo'
;;
CREATE OR REPLACE TABLE {cat}.{p}_bronze.raw_consultoras_crm AS
SELECT
  CAST(id AS STRING) AS id_consultora,
  concat(element_at(array('Ana','Bia','Carla','Dani','Eva','Fabi','Gabi','Helo','Iara','Julia'), CAST(id % 10 AS INT) + 1), ' ',
         element_at(array('Silva','Souza','Lima','Costa','Rocha','Alves','Melo','Dias'), CAST(id % 8 AS INT) + 1)) AS nome,
  lpad(CAST(abs(hash(id, 'cpf')) % 99999999999 AS STRING), 11, '0') AS cpf,
  concat('consultora', id, '@exemplo.com.br') AS email,
  concat('11 9', lpad(CAST(abs(hash(id, 'tel')) % 99999999 AS STRING), 8, '0')) AS telefone,
  element_at(array('SP','RJ','MG','BA','PR','RS','PE','CE','GO','PA'), CAST(id % 10 AS INT) + 1) AS uf,
  date_add('2019-01-01', CAST(id % 2000 AS INT)) AS dt_cadastro
FROM range(1, 2001) AS t(id)
;;
CREATE OR REPLACE TABLE {cat}.{p}_bronze.raw_pedidos_erp AS
SELECT
  id AS nr_pedido,
  CAST(1 + abs(hash(id, 'c')) % 2000 AS STRING) AS cod_consultora,
  concat('SKU', lpad(CAST(1 + abs(hash(id, 'p')) % 40 AS STRING), 3, '0')) AS sku,
  1 + abs(hash(id, 'q')) % 6 AS qtd,
  round(20 + abs(hash(id, 'v')) % 30000 / 100.0, 2) AS vlr_bruto,
  date_add('2026-01-05', CAST(abs(hash(id, 'd')) % 300 AS INT)) AS dt_pedido,
  CASE WHEN id % 50 = 0 THEN 'CANCELADO' ELSE 'FATURADO' END AS sts
FROM range(1, 60001) AS t(id)
;;
CREATE OR REPLACE TABLE {cat}.{p}_prata.pedidos AS
SELECT nr_pedido AS id_pedido, cod_consultora AS id_consultora, sku AS id_produto, qtd, vlr_bruto AS valor_bruto,
       dt_pedido, sts AS status
FROM {cat}.{p}_bronze.raw_pedidos_erp
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.dim_regiao AS
SELECT CAST(id AS INT) AS id_regiao,
       element_at(array('Sudeste','Sudeste','Sudeste','Nordeste','Sul','Sul','Nordeste','Nordeste','Centro-Oeste','Norte'), CAST(id AS INT)) AS regiao,
       concat('Gerência ', id) AS gerencia,
       element_at(array('SP','RJ','MG','BA','PR','RS','PE','CE','GO','PA'), CAST(id AS INT)) AS uf
FROM range(1, 11) AS t(id)
;;
COMMENT ON TABLE {cat}.{p}_ouro.dim_regiao IS 'regioes'
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.dim_consultora AS
SELECT CAST(id_consultora AS BIGINT) AS id_consultora, nome AS nome_consultora, cpf, email, telefone,
       element_at(array('Bronze','Prata','Ouro','Diamante'), CAST(CAST(id_consultora AS BIGINT) % 4 AS INT) + 1) AS nivel,
       CASE uf WHEN 'SP' THEN 1 WHEN 'RJ' THEN 2 WHEN 'MG' THEN 3 WHEN 'BA' THEN 4 WHEN 'PR' THEN 5
               WHEN 'RS' THEN 6 WHEN 'PE' THEN 7 WHEN 'CE' THEN 8 WHEN 'GO' THEN 9 ELSE 10 END AS id_regiao,
       dt_cadastro AS dt_inicio
FROM {cat}.{p}_bronze.raw_consultoras_crm
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.dim_produto (
  id_produto STRING NOT NULL COMMENT 'Código do produto (SKU), ex.: SKU001.',
  nome_produto STRING COMMENT 'Nome comercial do produto no catálogo da revista.',
  linha STRING COMMENT 'Linha de produto: Perfumaria, Corpo, Rosto, Cabelos ou Maquiagem.',
  categoria STRING COMMENT 'Categoria dentro da linha.',
  preco_tabela DECIMAL(10,2) COMMENT 'Preço de tabela ao consumidor final, em BRL, no ciclo vigente.',
  CONSTRAINT pk_dim_produto PRIMARY KEY (id_produto)
) COMMENT 'Catálogo de produtos da Bela Raiz. Uma linha por SKU ativo. Fonte autoritativa para linha e categoria.'
;;
INSERT OVERWRITE {cat}.{p}_ouro.dim_produto
SELECT concat('SKU', lpad(CAST(id AS STRING), 3, '0')),
       concat(element_at(array('Essência','Hidratante','Sérum','Shampoo','Batom'), CAST(id % 5 AS INT) + 1), ' ', id),
       element_at(array('Perfumaria','Corpo','Rosto','Cabelos','Maquiagem'), CAST(id % 5 AS INT) + 1),
       element_at(array('Premium','Essencial','Refil'), CAST(id % 3 AS INT) + 1),
       CAST(30 + id * 4.5 AS DECIMAL(10,2))
FROM range(1, 41) AS t(id)
;;
ALTER TABLE {cat}.{p}_ouro.dim_produto SET TAGS ('system.certification_status' = 'certified', 'area_negocio' = 'vendas')
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.fato_pedidos AS
SELECT p.id_pedido, p.id_consultora, p.id_produto, c.id_regiao,
       concat('C', lpad(CAST(CAST(dayofyear(p.dt_pedido) / 21 AS INT) + 1 AS STRING), 2, '0'), '/2026') AS ciclo,
       p.dt_pedido, p.qtd, p.valor_bruto,
       round(p.valor_bruto * (CASE c.nivel WHEN 'Diamante' THEN 0.35 WHEN 'Ouro' THEN 0.30 WHEN 'Prata' THEN 0.25 ELSE 0.20 END), 2) AS valor_desconto,
       round(p.valor_bruto * (CASE c.nivel WHEN 'Diamante' THEN 0.65 WHEN 'Ouro' THEN 0.70 WHEN 'Prata' THEN 0.75 ELSE 0.80 END), 2) AS valor_liquido,
       p.status
FROM {cat}.{p}_prata.pedidos p
JOIN {cat}.{p}_ouro.dim_consultora c ON CAST(p.id_consultora AS BIGINT) = c.id_consultora
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.fato_metas_ciclo AS
SELECT CAST(c.id AS BIGINT) AS id_consultora, concat('C', lpad(CAST(k.ciclo AS STRING), 2, '0'), '/2026') AS ciclo,
       CAST(500 + abs(hash(c.id, k.ciclo)) % 2500 AS DECIMAL(12,2)) AS meta_valor
FROM range(1, 2001) AS c(id) CROSS JOIN (SELECT explode(sequence(1, 15)) AS ciclo) k
;;
CREATE OR REPLACE VIEW {cat}.{p}_ouro.mv_metas WITH METRICS LANGUAGE YAML AS $$
version: 1.1
source: {cat}.{p}_ouro.fato_metas_ciclo
dimensions:
  - name: ciclo
    expr: ciclo
measures:
  - name: meta_total
    expr: SUM(meta_valor)
$$
;;
CREATE OR REPLACE TABLE {cat}.{p}_ouro.tb_vendas_consolidado_v2 AS
SELECT id_pedido, id_consultora, id_produto, ciclo, valor_liquido,
  {wide_cols}
FROM {cat}.{p}_ouro.fato_pedidos
LIMIT 5000
;;
GRANT USE SCHEMA, SELECT ON SCHEMA {cat}.{p}_bronze TO `account users`
