# Ontology Workbench

**Nota de 0 a 100, diagnóstico e correção do ambiente de dados para a Unity Ontology e o Genie One,
nas 6 camadas do guia da Databricks.** O app lê o Unity Catalog, as system tables e as APIs do Genie
com a identidade de quem está logado, mostra quais tabelas, colunas e grants puxam a nota para baixo,
gera o SQL da correção para a pessoa revisar e aplicar, e valida perguntas de negócio com gabarito
contra o Genie One.

A Unity Ontology (antes chamada Genie Ontology) funciona no primeiro dia, mas a qualidade da resposta
depende do que está por baixo: descrições, tags, chaves, Metric Views, certificação e quem consegue ler
a camada bruta. O guia
[Operationalizing Genie Ontology in Your Data Stack](https://www.databricks.com/blog/operationalizing-genie-ontology-your-data-stack)
organiza esse trabalho em 6 camadas progressivas. O Ontology Workbench mede cada uma num domínio de
dados real e diz o que fazer primeiro.

O repositório vem com um instalador de um comando e uma demo opcional: a **Bela Raiz Cosméticos**,
uma empresa fictícia de venda direta com consultoras, ciclos de revista e pedidos, em três schemas
(bronze, prata e ouro) com falhas plantadas. Tudo na demo é sintético.

[![Demo do Ontology Workbench: scan, nota por camada, mapa do domínio e correção](docs/media/demo.gif)](docs/media/demo-ontology-workbench.mp4)

Pouco mais de 3 minutos de demo: o scan, a nota por camada, o mapa do domínio, a correção de PK, o
reteste com o que mudou, a validação no Genie e a demo guiada. O vídeo está em
[`docs/media/demo-ontology-workbench.mp4`](docs/media/demo-ontology-workbench.mp4).

> **Versão beta (v0.1.0-beta).** Funciona de ponta a ponta na demo e já foi testado num catálogo de 148
> schemas, mas ainda não foi validado por um cliente em produção. Sugestões, issues e pull requests são
> bem-vindos. Veja [Ressalvas](#ressalvas).

## O que o app faz

| Aba | O que entrega |
|---|---|
| Visão geral | Nota de 0 a 100, escada das 6 camadas, radar comparando com o scan anterior, o que mudou desde o scan anterior (check a check, com os objetos resolvidos e os novos) e o **mapa do domínio**: tabelas por camada, FKs declaradas e faltantes, Metric Views e o que cada Genie Agent lê |
| Diagnóstico | 32 checks por camada, com filtro por status, busca, os objetos que puxam a nota para baixo e o impacto no Genie de cada falha. A barra das camadas avisa quando algum check ficou fora da nota por falta de acesso. O check L5.5 (uso real) separa as perguntas por canal (interface do Genie One, MCP/Claude) e tira da conta as perguntas que o próprio app fez |
| Workspace de consumo | 8 checks no workspace de onde as pessoas perguntam, que pode ser outro: Genie One habilitado, arquivo de instruções do workspace, Genie Agents certificados, bindings de catálogo, acesso à camada bruta, endpoint do MCP, região e tempo de resposta (C8) |
| Termos na Ontology | Para cada termo do negócio, o que a busca da Unity Ontology devolve: Page oficial num Domain, Page sem Domain, Page num Domain de outro assunto (diferente do Domain dos ativos do scan), outra Page no lugar da esperada, duas Pages com definições diferentes (o mesmo termo em áreas diferentes) ou nenhuma Page |
| Caminhos | A mesma pergunta em três caminhos: só a pergunta, a pergunta com as regras no texto e a pergunta com uma Skill. Mostra o passo a passo (que Genie Agent foi chamado, se o Genie One escreveu SQL próprio) e gera o rascunho do arquivo de instruções do workspace e da Skill |
| Plano com IA | Mostra a evolução e a matriz de esforço e resultado e escreve, a partir delas e do que Termos e Validação acharam: o que já foi feito, os ganhos rápidos, o diagnóstico, o domínio e KPI piloto e um plano em ordem, citando os objetos reais, a fase da metodologia (preparar, construir, organizar, testar, validar) e o efeito esperado no Genie |
| Corrigir | SQL proposto por regra ou por IA (descrições, tags, PK/FK, Metric Views, sinônimos, certificação, REVOKE), editável e aplicado com a identidade de quem está logado |
| Relatório de ações | Junta o que o scan, o workspace de consumo, os termos e a validação encontraram numa lista só: o que fazer, por quê, onde e quem cuida, numa **matriz de esforço e resultado** (comece por aqui, planeje, ajustes rápidos, depois). Mostra a **evolução** desde o scan anterior com os mesmos schemas: o que foi feito, o que melhorou, o que piorou e o que falta. Baixa em Markdown, para levar ao plano ou para a IA de vocês |
| Validar no Genie | Perguntas com gabarito no **Genie One** (pelo MCP gerenciado `system.ai.genie_one_mcp`) ou num Genie Agent, ou nos dois lado a lado. Importa os benchmarks dos Genie Agents do escopo como gabarito. Os ativos esperados podem ser tabelas, Genie Agents ou **Pages** (busca na Unity Ontology). Mostra de onde veio a resposta e se ficou no domínio avaliado, fora dele ou na camada bruta |
| Projetos | Projetos de avaliação que se rodam de novo a cada mudança, em três modos: **Domínio** (um conjunto de schemas), **Lançamento** (Genie Agents novos: se estão prontos e se o Genie One os escolhe) e **Ambiente inteiro** (todas as salas que a pessoa enxerga: sem descrição, assuntos com mais de uma sala, a mesma sala repetida em dev, homologação e produção). Cada rodada fica salva e o projeto mostra a evolução |
| Checklist manual | O que o guia pede e não tem API: golden records, perguntas com gabarito, cadência de revisão |
| Scans anteriores | Os scans salvos no Lakebase (opcional), para abrir sem rodar de novo e comparar |

As abas ficam em três grupos (Entender, Testar, Agir), cada uma explica para que serve ao passar o mouse, e o
botão **Glossário** explica os termos técnicos em linguagem de negócio. As abas guardam o que já rodou enquanto você navega: o Plano com IA continua gerando se você trocar de
aba, e o Relatório de ações usa os resultados das outras abas da mesma sessão.

## Como instalar

Precisa de:

- Um workspace com Unity Catalog, Databricks Apps, um SQL warehouse (serverless de preferência) e um
  endpoint de Foundation Model (o padrão é `databricks-claude-sonnet-4-5`).
- O [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install.html) 1.29 ou mais novo,
  autenticado no workspace: `databricks auth login -p <perfil> --host https://<workspace>`.
- Python 3.10 ou mais novo, com `python3 -m pip install databricks-sdk` (use `python3 -m pip` para o SDK cair
  no mesmo Python que roda o instalador; confira com `python3 --version`).
- Permissão para criar Databricks Apps no workspace e para compartilhar o warehouse (`CAN_MANAGE`) e o
  endpoint de LLM com o service principal do app, porque o bundle liga os dois ao app.
- Para a demo: um catálogo onde você tenha `CREATE SCHEMA`.

```bash
git clone https://github.com/anasanchezss9/ontology-workbench.git
cd ontology-workbench
python3 -m pip install databricks-sdk

# Só o app, para rodar no seu domínio (o instalador lista os warehouses e pergunta se houver mais de um)
python3 instalar.py --profile <perfil>

# Com histórico de scans no Lakebase, a demo e acesso para um grupo
python3 instalar.py --profile <perfil> --lakebase --demo --catalog <catalogo> --grupo <grupo>
```

O instalador faz, na ordem:

1. Confere o CLI, o login e escolhe o warehouse (serverless e ligado primeiro) e o endpoint de LLM.
2. Com `--demo`, cria os schemas `<catalogo>.ontology_wb_bronze`, `_prata` e `_ouro` e um Genie Agent
   de demo pobre em contexto. Pede confirmação antes, porque recria os três schemas do zero.
3. Grava o `app/app.yaml` com o warehouse, o LLM, os schemas sugeridos e o endpoint do Lakebase.
4. Faz o `databricks bundle deploy` e sobe o app (`databricks bundle run`). Com `--lakebase`, o bundle
   cria também um projeto Lakebase Autoscaling que escala a zero.
5. Dá `CAN_USE` no app aos grupos de `--grupo` e confere o acesso às system tables.
6. Mostra a URL do app e o que falta conceder, que o instalador não consegue fazer por você.

No workspace de teste, sem nada instalado antes, o deploy e a subida do app levaram cerca de 4
minutos, a demo cerca de 1 minuto, e o primeiro scan da demo, uns 40 segundos.

| Opção | Para quê |
|---|---|
| `--warehouse <id>` | Escolhe o warehouse sem perguntar |
| `--llm <endpoint>` | Outro endpoint de Foundation Model |
| `--app-name <nome>` | Outro nome para o app (padrão `ontology-workbench`; de 2 a 30 caracteres, minúsculas, números e hífen). Útil para uma instalação de teste ao lado da principal |
| `--schemas a.b,a.c` | Schemas sugeridos na tela; aceita `catalogo.*` |
| `--space <id>` | Genie Agent sugerido na aba Validar no Genie |
| `--lakebase` | Liga o histórico de scans e validações num projeto Lakebase |
| `--grupo <grupo>` | Grupo que recebe `CAN_USE` no app (pode repetir) |
| `--trace-table <tabela>` | Tabela de traces do Unity Gateway para o check L5.5 |
| `--demo --catalog <catalogo>` | Cria a Bela Raiz Cosméticos (fictícia) e o Genie Agent de demo |
| `--sim` | Não pergunta nada, usa os padrões e confirma sozinho. Sem terminal interativo (CI, script), `--demo` e `--remover` só rodam com `--sim` |

**Para atualizar**, traga a versão nova e rode o mesmo comando de novo. O instalador grava o
`app/app.yaml`, então desfaça essa mudança antes do pull:

```bash
git checkout app/app.yaml && git pull
python3 instalar.py --profile <perfil>      # com as mesmas opções da instalação
```

O instalador guarda as escolhas em `.instalacao-<perfil>-<app>.json` e atualiza o app que já existe.
**Para apagar**, use `python3 instalar.py --profile <perfil> --remover` (com `--app-name <nome>` se a
instalação usou outro nome), que destrói o app e o projeto Lakebase e mostra os `DROP SCHEMA` da demo
para você rodar. A subida do app leva alguns minutos e imprime "App is starting..."; o log detalhado
fica em Compute > Apps > nome do app > Logs.

**Depois de instalar, falta:**

- **Consentimento.** Na primeira vez, cada pessoa autoriza o app a agir em nome dela. É isso que faz o
  scan enxergar o que a pessoa enxerga.
- **Genie One.** Para a aba Validar no Genie, quem roda precisa de `EXECUTE` em
  `system.ai.genie_one_mcp` e do Genie One habilitado no workspace.
- **System tables.** Quem roda o scan precisa de `SELECT` em `system.access.table_lineage`,
  `system.query.history` e `system.access.audit`. Sem isso, os checks que dependem delas aparecem como
  "sem acesso" e ficam fora da nota.
- **Termos na Ontology.** Usa a busca da Unity Ontology pelo MCP do Genie One: precisa do mesmo
  `EXECUTE` em `system.ai.genie_one_mcp` e do Genie One habilitado.
- **Workspace de consumo.** Sem nada preenchido, avalia o próprio workspace do app com o login de quem
  abriu. Para outro workspace, ou para ver o que uma persona enxerga (um diretor, por exemplo), informe na
  tela o host e um token dessa pessoa; o token fica só na memória da aba do navegador e não é salvo. O
  check das instruções lê `/Workspace/.genie_workspace_instructions.md`, então essa identidade precisa
  poder ler o arquivo.
- **Relatório de ações.** Não precisa de permissão extra: junta os resultados das outras abas que rodaram
  na mesma sessão.
- **Aba Caminhos.** O canal "Passo a passo" usa a API de chat do Genie One (escopo `genie` do app),
  que não é documentada e pode mudar. Use para diagnóstico; a medida oficial é a do MCP.
- **Projetos.** Com `--lakebase`, ficam nas tabelas `ontology_workbench.projects` e `project_runs`. Sem
  Lakebase, ficam num arquivo dentro do app e se perdem quando o app reinicia.
- **Domains e Pages do Discover (opcional).** Os checks L2.5 e L2.6 precisam que um admin da conta dê
  `MANAGE DISCOVER` ao service principal do app. Veja [Armadilhas](#armadilhas).

Para zerar a demo antes de uma apresentação, sem mexer no app:
`python3 setup/setup.py --profile <perfil> --warehouse <id> --demo --catalog <catalogo>`.

## Arquitetura

![Arquitetura: o time de dados usa o app; o app chama o SQL Warehouse, o Foundation Model e o Genie com o token do usuário e lê o Unity Catalog e as system tables](docs/img/arquitetura.svg)

| Peça | Onde está | O que faz |
|---|---|---|
| Checks | `app/checks.py` | coleta no `information_schema`, nas system tables e nas APIs, e os 32 checks das 6 camadas |
| Correções | `app/fixes.py` | propostas por regra e por IA, e a lista de comandos que o app aceita aplicar |
| Genie One | `app/genie_one.py` | validação pelo MCP gerenciado, com as fontes de cada resposta |
| Histórico | `app/history.py` | scans e validações no Lakebase (opcional) |
| Autenticação e SQL | `app/core.py` | token do usuário, SQL no warehouse, REST e chamadas ao LLM |
| Interface | `frontend/` | React + Vite; o build pronto fica em `app/static`, então o deploy não precisa de Node |
| Demo | `setup/demo.sql`, `setup/setup.py` | a Bela Raiz Cosméticos e o Genie Agent de demo |
| Deploy | `databricks.yml`, `instalar.py` | bundle com o app, os escopos de usuário, os recursos e o Lakebase opcional |
| Testes | `tests/` | os checks com dados fixos, sem workspace |

**Quem é quem.** O scan e as correções rodam com o token de quem abre o app (escopos `sql`,
`dashboards.genie`, `catalog.tables:read`, `serving.serving-endpoints` e `ai-gateway`): a nota é o
que essa pessoa vê, que é o que o Genie vê quando ela pergunta. O service principal do app só chama o
LLM, grava o histórico no Lakebase e lê as APIs que não aceitam escopo de usuário (tag policies e o
Discover). A tela diz qual identidade foi usada em cada leitura.

**Aplicar correção** sempre usa o token do usuário, nunca o service principal, e só aceita `COMMENT`,
`SET TAGS`, PK/FK, `SET NOT NULL`, máscara, Metric View, `REVOKE` e `OWNER TO`, um comando por vez.

## O app

**Começo.** A pessoa informa os schemas do domínio (`catalogo.schema` ou `catalogo.*`, um por linha)
e, se quiser, os Genie Agents que usam esse domínio. Cada schema é classificado como curado ou bruto
pelo nome, e dá para inverter pelo chip.

![Tela inicial com o escopo do scan](docs/img/inicio.jpg)

**Visão geral.** A nota geral, a escada das 6 camadas e o radar. Na demo, a nota sai em 28/100: a
camada 1 (metadados) tem 7, porque quase nada tem descrição ou tag.

![Visão geral com a nota por camada](docs/img/visao-geral.jpg)

**Mapa do domínio.** Como a Unity Ontology enxerga o domínio: tabelas por camada, relacionamentos
declarados (linha cheia) e prováveis sem FK (tracejado), Metric Views e o que cada Genie Agent lê. Na
demo, o Genie Agent lê uma tabela da bronze, e o mapa mostra isso em vermelho.

![Mapa do domínio com as FKs faltantes e o Genie Agent lendo a bronze](docs/img/mapa-do-dominio.jpg)

**Diagnóstico.** Cada check diz quanto passou, os objetos que falham, o impacto no Genie e como
resolver, com o botão para gerar a correção.

![Diagnóstico do check de FKs, com os relacionamentos que faltam](docs/img/diagnostico.jpg)

**Corrigir.** O app testa unicidade e nulos antes de propor uma PK e explica quando não propõe. O SQL
é editável, e aplicar pede confirmação.

![Propostas de chave primária com o SQL para revisar](docs/img/corrigir.jpg)

**O que mudou.** No reteste, a Visão geral compara check a check com o scan anterior e lista os
objetos resolvidos.

![O que mudou desde o scan anterior: a PK de duas dimensões resolvida](docs/img/o-que-mudou.jpg)

**Validar no Genie.** Perguntas com gabarito, no Genie One ou num Genie Agent, com o SQL gerado, a
resposta e se bateu com o esperado.

![Validação com os benchmarks do Genie Agent](docs/img/validar-no-genie.jpg)

**Plano com IA.** O diagnóstico vira um plano em ordem, com os objetos reais e o efeito esperado no
Genie.

![Plano com IA](docs/img/plano-com-ia.jpg)

## Demo guiada

O app conduz a apresentação. O botão **Roteiro**, no topo, abre um painel com 18 passos na ordem do
[roteiro](docs/roteiro.md): o problema, o scan, a nota, os checks que contam a história (bronze
liberada para todos, tipos que não batem, dado pessoal sem tag, relacionamentos sem FK, Genie Agent
lendo a bronze), a validação no Genie One e no Genie Agent, as correções de PK e Metric View, o
reteste com o que mudou e o plano com IA. Cada passo troca para a aba certa, abre o check citado,
destaca com um contorno o que está sendo mostrado e traz a fala entre aspas. Nos passos de escrita, o
contorno pisca e o painel diz o que clicar.

Quando um passo precisa de scan e nenhum está aberto, o app abre sozinho o scan salvo mais recente dos
mesmos schemas (com o histórico ligado). As setas ← e → trocam de passo e Esc sai. O passo fica na
URL (`?roteiro=1&passo=8`), o que permite abrir direto num ponto da demo ou embutir o app num slide já
guiando. Os passos estão em `frontend/src/roteiro.ts` e o componente, que não depende desta demo, em
`frontend/src/components/Roteiro.tsx`.

![Demo guiada aberta num dos passos](docs/img/demo-guiada.jpg)

O [roteiro](docs/roteiro.md) tem a fala de cada momento, para 15 a 20 minutos.

## Checks por camada

| Camada | Checks |
|---|---|
| 0 · Fundação | Consumo na camada curada e não na bruta, fatos e dimensões, uma identidade por entidade, tabelas largas documentadas |
| 1 · Metadados | Descrição de tabela, comentário de coluna, tags de negócio, dado pessoal classificado, tags governadas |
| 2 · Semântica | PK em dimensões, FK declaradas, KPIs em Metric Views, cobertura de comentários, sinônimos, display name e format nas Metric Views, ativos curados num Domain do Discover, Pages publicadas em cada Domain do escopo |
| 3 · Ativos | Uso do gold, Genie Agents ricos em contexto, certificação, depreciação do que está parado, qualidade monitorada, Genie Agents com folga no limite de 30 fontes, Metric View sem a tabela de origem no mesmo agente |
| 4 · Governança | Grants a grupos, bronze e silver fora do alcance de `account users`, máscara em dado sensível, ABAC, AI Gateway |
| 5 · Avaliação | Benchmarks nos Genie Agents, feedback e avaliação em uso, donos por grupo, deriva entre ativos e fontes, Genie One respondendo com a camada curada no uso real |

Fontes: `system.information_schema` (tabelas, colunas, tags, constraints, privilégios, máscaras,
filtros, ABAC), `system.access.table_lineage`, `system.query.history`, `system.access.audit`,
`system.data_quality_monitoring`, a tabela de traces do Unity Gateway (Beta) e as APIs de Genie, tag
policies, serving endpoints, Domains (Public Preview) e Pages do Discover.

Regras que valem para vários checks:

- **Certificação herdada.** A tabela sem selo próprio herda o do schema e, sem ele, o do catálogo.
- **Genie Agent é o publicado.** O Genie embutido num dashboard e os spaces na lixeira ficam fora da
  conta (audit de 14 dias, no workspace do app). Os IDs informados na tela entram sempre.
- **Domain é uma governed tag.** O L2.5 procura a `tag_key` de cada Domain publicado nas tags da
  tabela, do schema ou do catálogo. Rascunho de Page não conta.

**L5.5, uso real do Genie One.** Lê da tabela de traces do Unity Gateway as respostas do Genie One dos
últimos 14 dias que citaram uma tabela do escopo, rodaram SQL nele ou passaram por um Genie Agent do
domínio. A nota é a parcela dessas respostas que não usou a camada bruta, e a evidência lista as
tabelas brutas mais usadas e os traces com polegar para baixo. O check lê só citações, SQL, status e
feedback, nunca o texto da pergunta ou da resposta. Precisa do Unity Gateway na conta, das previews
"Enhanced Unity Gateway" e "Genie One Tracing" e de `SELECT` na tabela de traces e na de anotações ao
lado. Não há backfill: o histórico começa quando a preview é ligada.

**C8, tempo de resposta do Genie One.** Lê a mesma tabela de traces dos últimos 14 dias e mostra a
mediana (p50) e o p95 do tempo de cada pergunta por canal (interface, MCP, CLI, alerta), por quantidade
de Genie Agents chamados e por passo (chamada a Genie Agent, SQL no warehouse, Skills), além das 8
perguntas mais lentas com a divisão do tempo entre Genie Agents, SQL e o resto (busca, planejamento e
escrita da resposta). A nota é 1 com p95 até 60 s e cai até 0 em 180 s. As conversas abertas pelo
próprio app ficam de fora. Os requisitos são os mesmos do L5.5. Diferente do L5.5, este painel mostra
o começo do texto das perguntas mais lentas: quem roda o check precisa poder ver essas perguntas, e a
tabela de traces deve ter filtro de linha por workspace e política de retenção. O trace não mede o
tempo do modelo nem o que acontece dentro do Genie Agent, só a chamada a ele.

## Escopo: schemas ou catálogo inteiro

O campo de escopo aceita `catalogo.schema` e `catalogo.*`, um por linha. `catalogo.*` vira todos os
schemas do catálogo que quem roda enxerga. Num catálogo de 148 schemas, 1.471 tabelas e 17 mil
colunas, o scan levou cerca de 1 minuto. Com escopo grande, o mapa mostra só as tabelas mais
relevantes de cada coluna; os checks e a nota consideram todas.

Limites num catálogo inteiro: o app lê o YAML de até 40 Metric Views e até 25 Genie Agents, cada
check guarda até 300 objetos de evidência e a aba Corrigir gera até 40 PK/FK por rodada. Para um
panorama da conta, `catalogo.*` funciona. Para endurecer o domínio piloto, como o guia recomenda,
rode só com os schemas dele.

## Relação com o Genie Workbench e o GOR

O [Genie Workbench](https://github.com/anasanchezss9/databricks-genie-workbench/tree/pt-br) olha
**um Genie Agent**: nota de 0 a 12 da configuração, benchmarks e otimização automática de descrições,
instruções, joins e SQL de exemplo. O Ontology Workbench olha **o ambiente** de onde o Genie One tira
contexto (Unity Catalog, lineage, grants, Metric Views, certificação) e corrige com SQL no catálogo. A
validação dele pergunta ao Genie One porque é lá que a Unity Ontology escolhe a fonte; no Genie
Agent, as tabelas já vêm escolhidas.

O [Genie Ontology Readiness](https://github.com/databricks-solutions/genie-ontology-readiness) (GOR)
avalia o metastore em 7 pilares, só leitura e em inglês. O Ontology Workbench segue as 6 camadas do
guia, trabalha por domínio, gera e aplica correções e testa perguntas contra o Genie. Os dois se
complementam: o GOR para a visão da conta inteira, o Workbench para endurecer o domínio piloto.

## Como adaptar

O app não tem nada de um cliente ou setor no código: ele lê o que a pessoa logada enxerga. O que muda
de um ambiente para outro é o escopo, o warehouse, o endpoint de LLM e, se quiser demo, o cenário.

- **Preserve:** a identidade de quem está logado em scan e correção (`app/core.py`), a lista de
  comandos permitidos em `app/fixes.py` e o contrato dos 32 checks em `app/checks.py` (os testes em
  `tests/` ajudam a conferir).
- **Troque:** o warehouse, o endpoint de LLM (`--llm`), os schemas do domínio piloto (`--schemas`),
  as perguntas com gabarito da aba Validar no Genie e, se for demonstrar, o cenário em `setup/demo.sql`.
- **Não faça:** não rode o aplicar com o service principal e não amplie a lista de comandos
  permitidos sem revisão.

Para mudar a interface, edite `frontend/` e gere o build de novo:

```bash
cd frontend && npm install && npm run build    # grava em app/static
cd .. && python3 -m pytest tests -q            # pip install -r app/requirements.txt pytest
```

Um pedido para um agente de código (Cursor, Claude Code, Genie Code) que costuma dar certo:

```text
Clone https://github.com/anasanchezss9/ontology-workbench e use o repositório como ponto de partida, sem reescrever do zero. Leia o README antes de mexer em qualquer arquivo. Preserve a autenticação on-behalf-of em app/core.py, a lista de comandos permitidos em app/fixes.py e os 32 checks de app/checks.py. Instale com python3 instalar.py --profile <PERFIL> --schemas <CATALOGO.SCHEMA_GOLD>,<CATALOGO.SCHEMA_SILVER>,<CATALOGO.SCHEMA_BRONZE> --lakebase. Quero <MUDANÇA: um check novo, outro cenário de demo, outro texto na tela>. Não troque o framework do frontend, não invente checks sem fonte em system tables ou nas APIs e não use dado real de cliente na demo. Para verificar, rode os testes em tests/, abra o app com um usuário que enxerga o domínio, rode o scan e confira se a nota por camada bate com o que você vê no information_schema.
```

## Como foi construído com IA

O ponto de partida foi o guia da Databricks e uma pergunta que aparece cedo em projetos com o Genie
One: por que ele responde com a tabela bronze se existe um gold curado? O Cursor com o Claude foi o
agente de código e operou o workspace pelo Databricks CLI. O ciclo foi sempre o mesmo: definir o
check a partir do guia, achar a fonte em system tables ou numa API, plantar a falha na demo, rodar o
scan e só manter o check se o número no workspace sustentar. Os testes em `tests/` fixam esse
contrato. A demo guiada segue a ideia e o componente da Claudia Charro na Torre de Controle de
Manufatura.

## Decisões e trade-offs

- **A identidade de quem pergunta.** O Genie só usa o que quem pergunta pode ver. Rodar o scan com o
  service principal daria uma nota que ninguém vê; por isso o app usa o token do usuário e diz quando
  algo ficou fora por falta de acesso, em vez de reprovar.
- **Corrigir é SQL revisado, não automação.** O app propõe e a pessoa aplica, um comando por vez, com
  a própria identidade e numa lista fechada de comandos. Nada é aplicado sozinho.
- **Validar no Genie One, não só no Genie Agent.** No Genie Agent as tabelas já vêm escolhidas; no
  Genie One, a Unity Ontology escolhe a fonte, e é aí que um domínio mal curado aparece.
- **Lakebase opcional.** Sem ele, o app funciona igual e só não guarda os scans. Com ele, o projeto
  escala a zero e só o service principal grava.
- **Build do frontend no repositório.** O `app/static` vai pronto para o deploy não depender de Node
  no workspace.

## Armadilhas

- **O Genie One responde com outro domínio.** Num workspace com vários domínios parecidos, as
  perguntas da demo costumam ser respondidas com Metric Views de vendas de outras áreas, e não com o
  schema ouro da demo. O teste no Genie Agent da demo não mostraria isso. É o comportamento que as
  camadas 1 a 4 ajudam a direcionar.
- **A validação no Genie One precisa do escopo `ai-gateway`.** Sem ele a chamada falha com "Invalid
  scope, required scopes: ai-gateway". O bundle já pede o escopo; se o app foi criado à mão, inclua.
  Cada pergunta leva cerca de 1 minuto, e o app faz 3 em paralelo.
- **Sem acesso às system tables, o check some da nota.** Ele aparece como "sem acesso" em vez de
  reprovar. Confira os `SELECT` antes de comparar notas de pessoas diferentes.
- **O nome do schema decide se ele é curado ou bruto.** Quem tem `bronze`, `silver`, `prata`, `raw`,
  `stg`, `landing`, `dev`, `teste`, `lab`, `sandbox` ou `tmp` no nome entra como bruto, mesmo que
  termine em `ouro` ou `gold` (`vendas_teste_ouro` é bruto). Quem não tem nenhum desses entra como
  curado. Confira na barra de escopo e inverta pelo chip.
- **O L5.5 só vê os workspaces com a preview Genie One Tracing ligada, e sem backfill.** A
  documentação filtra os traces por `service_name = 'Genie One'`, mas parte dos workspaces grava os
  mesmos turnos como `data-rooms`. O check aceita os dois e identifica o turno pelo span raiz
  `invoke_agent GenieOne`. Quem for consultar a tabela à mão precisa fazer o mesmo.
- **Domains e Pages só funcionam se o service principal tiver `MANAGE DISCOVER`.** O Databricks Apps
  não aceita os escopos `domains` e `knowledge` no token do usuário, então nem um admin lê o Discover
  pelo app com a própria identidade. `MANAGE DISCOVER` é permissão de curador (edita qualquer Domain da
  conta) e só um admin da conta concede, em Discover > Manage Domains > Permissions. Sem ela, L2.5 e
  L2.6 aparecem como "sem acesso" e os itens vão para o checklist manual. Numa conta com milhares de
  Pages, a leitura leva perto de 1 minuto, em paralelo com o resto do scan.
- **Rodar a demo de novo recria os três schemas do zero** e desfaz as correções aplicadas. É o que se
  quer antes de apresentar, e o que não se quer no meio da apresentação.

## Ressalvas

- É beta e não é produto: é um acelerador de Field Engineering, sem suporte oficial nem SLA. Teste
  fora de produção antes de aplicar correções num catálogo que outras pessoas usam.
- As APIs de Domains e Pages do Ontology Manager, o MCP gerenciado do Genie One e a tabela de traces do
  Unity Gateway (Beta) ainda podem mudar; quando uma API muda, o check correspondente aparece como
  "sem acesso" até o app ser atualizado.
- Os prints e o vídeo foram feitos em workspaces de demonstração da Databricks com a demo da Bela
  Raiz. Nos prints, o nome do catálogo aparece como `demo_catalog`.
- Em escopo grande (`catalogo.*`), o app lê o YAML de até 40 Metric Views e até 25 Genie Agents, e
  cada check guarda até 300 objetos de evidência.

**Quem fez:** Ana Caroline Sanchez, com a demo guiada da Claudia Charro.
