# Roteiro da demo (15 a 20 minutos)

Antes: zere a Bela Raiz, porque as correções da apresentação anterior ficam aplicadas no catálogo.
Sem mexer no app, basta recriar a demo:

```bash
python3 setup/setup.py --profile <perfil> --warehouse <id> --demo --catalog <catalogo>
```

A Bela Raiz Cosméticos é uma empresa fictícia de venda direta, com consultoras, ciclos de revista e
pedidos. Ligue o warehouse antes de entrar na reunião: o primeiro scan com o warehouse parado leva
mais tempo.

Os atos 1 a 6 também estão dentro do app: o botão **Roteiro**, no topo, abre a demo guiada, com 18
passos, a fala de cada um e o que clicar, e destaca na tela o que está sendo mostrado. O link
`<url do app>/?roteiro=1&passo=N` abre direto num passo; sem scan na tela, o app abre o scan salvo
mais recente dos mesmos schemas.

## 1. O problema (2 min)

"A Unity Ontology funciona no primeiro dia. Mas, se o Genie One está lendo a bronze, se ninguém sabe
o que é `vl_aux_25` e se 'receita' tem três definições, a resposta sai errada e o usuário perde a
confiança." Mostre as 6 camadas do guia na escada do topo da tela.

## 2. Scan (3 min)

Os três schemas da Bela Raiz já vêm preenchidos. Clique em **Rodar scan** (cerca de 1 minuto).

- Nota geral perto de 30, sem camada nenhuma com 60+.
- Os chips mostram bronze e prata classificados como brutos e ouro como curado. Clique num chip para
  inverter a classificação.
- Clique na camada 4 da escada e abra o **L4.2**: o schema bronze está liberado para `account users`.
  "Por isso o Genie One responde com a bronze: ele usa tudo o que quem pergunta pode ver."

## 3. Os achados que mais pesam (4 min)

- **L0.3** `id_consultora` é STRING na fato e BIGINT na dimensão. O join funciona por conversão
  implícita, mas uma FK não pode ser declarada.
- **L1.4 e L4.3** CPF, e-mail e telefone sem tag e sem máscara.
- **L2.2** sete relacionamentos prováveis e nenhuma FK.
- **L2.3 e L2.4** `fato_pedidos` sem Metric View; `mv_metas` sem comentários, sinônimos nem format.
- **L2.5 e L2.6** o schema ouro não está em nenhum Domain do Discover, então também não há Pages com os
  termos do negócio.
- **L5.4** o Genie Agent de demo usa `raw_pedidos_erp`, da bronze.
- **L3.7** passa na demo recém-criada. Se alguém der ao Genie Agent a `mv_metas` e, junto, a tabela de
  origem `fato_metas_ciclo` (o jeito rápido de fazer a pergunta da meta funcionar), ele reprova: o mesmo
  KPI com duas fontes. O certo é dar só a Metric View.

Cada check reprovado diz o **impacto no Genie** em uma frase, que é a que vale ler em voz alta.

## 4. Validar perguntas (3 min)

Aba **Validar no Genie** → **Carregar perguntas da demo** → **Genie One** → **Validar no Genie One**
(cerca de 1 minuto e meio para as quatro).

- Cada resposta mostra de onde veio: Genie Agent, tabelas e Pages, marcadas como do domínio, fora dele
  ou da camada bruta. Num workspace com outros domínios parecidos (vendas de outras áreas, outras
  demos), o Genie One costuma responder com eles: é a Unity Ontology escolhendo a fonte, e é isso que
  as camadas 1 a 4 ajudam a direcionar.
- Troque para **Genie Agent** para comparar: ali as tabelas já vêm escolhidas, então o teste mede só a
  configuração do agente. **Importar benchmarks** traz as três perguntas que o agente de demo tem como
  gabarito. Na demo recém-criada, "Receita líquida do ciclo C10" costuma vir com os pedidos cancelados
  somados (a regra "receita é só FATURADO" precisa morar numa Metric View) e "Meta total do ciclo C05"
  erra porque o Genie Agent não tem a tabela de metas. Depois que o agente é curado, as três batem, e
  "Validações anteriores" mostra a variação de acerto entre as rodadas.

"É aqui que o guia diz para corrigir na camada certa: definição vai para Page, medida vai para Metric
View, fonte vai para metadados e certificação."

## 5. Corrigir (5 min)

Aba **Corrigir**:

1. **L2.1 Chaves primárias**: o app testa unicidade e nulos antes de propor; `tb_vendas_consolidado_v2`
   é recusada porque o id se repete. Aplique as de `dim_consultora` e `dim_regiao`.
2. **L2.2 Chaves estrangeiras**: com teste de órfãos. A de `fato_pedidos.id_consultora` é recusada por
   tipo diferente, o que leva de volta ao L0.3.
3. **L2.3 Metric View**: a IA escreve o YAML de `mv_pedidos` com joins, sinônimos e formato em BRL.
   Antes de aplicar, edite a medida para filtrar `status = 'FATURADO'`.
4. **L1.4 Tags de dado pessoal**: usa as tags do Data Classification (`class.br_cpf`,
   `class.email_address`), que uma política ABAC pode usar depois.

Correções que mudam quem acessa o dado (REVOKE, máscara, OWNER) vêm desmarcadas e com o selo "muda acesso".

Rode o scan de novo: a nota sobe e o card **O que mudou desde o scan anterior**, na Visão geral,
lista check a check os objetos resolvidos e os novos. Com o app lendo o Discover, a camada 2 sobe mas
não passa de 60 enquanto o schema ouro não estiver num Domain com Pages publicadas (L2.5 e L2.6): isso
se faz no Discover, não no app.

## 6. Plano (2 min)

Aba **Plano com IA** → **Gerar plano**. A IA propõe o domínio piloto (Vendas) e um KPI, e põe as
ações em ordem, citando os objetos reais e dizendo quais o app já corrige.

## Perguntas que costumam aparecer

- **Precisa de admin?** Não. O scan mostra o que a pessoa logada vê. Para ver o domínio inteiro, rode
  com alguém que tenha acesso ao domínio inteiro.
- **Mexe em produção?** Só quando a pessoa clica em Aplicar, com a própria identidade, e só com os
  comandos da lista permitida.
- **Testa o Genie One ou o Genie Agent?** Os dois. O padrão é o Genie One, pelo MCP gerenciado
  `system.ai.genie_one_mcp`, com a identidade de quem está logado; o Genie Agent fica como comparação.
- **Qual a diferença para o Genie Workbench?** O Genie Workbench otimiza um Genie Agent (configuração e
  benchmarks); o Ontology Workbench corrige o ambiente de onde o Genie One escolhe as fontes.
