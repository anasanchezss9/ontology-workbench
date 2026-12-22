import type { Passo } from './components/Roteiro'

// Os atos do docs/roteiro.md que acontecem no app, na ordem da apresentação. Os alvos são os `data-tour`
// das telas. `inicio` é a tela antes do scan. No Diagnóstico, `extra` é "camada:check" (o check abre sozinho);
// no Corrigir, é o check da correção.
export const PASSOS: Passo[] = [
  {
    aba: 'inicio', alvos: ['hero-camadas', 'camadas'], tipo: 'leitura', tempo: '2 min', titulo: 'O problema',
    fala: 'A Unity Ontology funciona no primeiro dia. Mas, se o Genie One está lendo a bronze, se ninguém sabe o que é vl_aux_25 e se “receita” tem três definições, a resposta sai errada e o usuário perde a confiança. O guia da Databricks organiza o que precisa estar certo em 6 camadas.',
  },
  {
    aba: 'inicio', alvos: ['setup', 'rodar-de-novo'], tipo: 'escrita', tempo: '1 min', titulo: 'Rodar o scan',
    fala: 'Os três schemas da Bela Raiz, uma empresa fictícia de venda direta, já vêm preenchidos: bronze, prata e ouro. O scan lê o Unity Catalog, o lineage, o histórico de queries, o audit e o Genie com a identidade de quem está logado.',
    acao: 'Clique em “Rodar scan” (cerca de 1 minuto). Sem tempo, abra o scan mais recente em “Scans anteriores”.',
  },
  {
    aba: 'overview', alvos: ['nota'], tipo: 'leitura', tempo: '30 s', titulo: 'Nota geral',
    fala: 'Nota geral perto de 30, sem camada nenhuma com 60 ou mais. Cada camada tem a sua nota, e um clique na escada leva aos checks dela.',
  },
  {
    aba: 'overview', alvos: ['escopo'], tipo: 'leitura', tempo: '30 s', titulo: 'Bruto ou curado',
    fala: 'Os chips mostram bronze e prata classificados como brutos e ouro como curado. Se o cliente nomeia os schemas de outro jeito, um clique no chip inverte a classificação.',
  },
  {
    aba: 'diag', extra: '4:L4.2', alvos: ['check-L4.2'], tipo: 'leitura', tempo: '1 min', titulo: 'A bronze liberada para todos',
    fala: 'O schema bronze está liberado para account users. Por isso o Genie One responde com a bronze: ele usa tudo o que quem pergunta pode ver.',
  },
  {
    aba: 'diag', extra: '0:L0.3', alvos: ['check-L0.3'], tipo: 'leitura', tempo: '45 s', titulo: 'Tipos que não batem',
    fala: 'id_consultora é STRING na fato e BIGINT na dimensão. O join funciona por conversão implícita, mas uma FK não pode ser declarada.',
  },
  {
    aba: 'diag', extra: '1:L1.4', alvos: ['check-L1.4'], tipo: 'leitura', tempo: '45 s', titulo: 'Dado pessoal sem tag',
    fala: 'CPF, e-mail e telefone sem tag e sem máscara (L1.4 e L4.3).',
  },
  {
    aba: 'diag', extra: '2:L2.2', alvos: ['impacto-L2.2', 'check-L2.2'], tipo: 'leitura', tempo: '1 min', titulo: 'Relacionamentos sem chave',
    fala: 'Sete relacionamentos prováveis e nenhuma FK. Cada check reprovado diz o impacto no Genie em uma frase, que é a que vale ler em voz alta. E fato_pedidos não tem Metric View, então cada um calcula a receita do seu jeito (L2.3).',
  },
  {
    aba: 'diag', extra: '2:L2.5', alvos: ['check-L2.5'], tipo: 'leitura', tempo: '45 s', titulo: 'Domains e Pages do Discover',
    fala: 'O schema ouro precisa estar num Domain do Discover, com Pages que definem os termos do negócio (L2.5 e L2.6). Se o app não tem MANAGE DISCOVER, os dois aparecem como sem acesso e voltam para o checklist manual.',
  },
  {
    aba: 'diag', extra: '5:L5.4', alvos: ['check-L5.4'], tipo: 'leitura', tempo: '45 s', titulo: 'Genie Agent lendo a bronze',
    fala: 'O L5.4 confere se os Genie Agents e as Metric Views apontam para tabelas brutas, depreciadas ou que não existem. Na demo recém-criada, o Genie Agent usa raw_pedidos_erp, da bronze.',
  },
  {
    aba: 'val', alvos: ['val-perguntas'], tipo: 'escrita', tempo: '1 min 30 s', titulo: 'Validar no Genie One',
    fala: 'Cada pergunta diz onde a resposta deveria buscar: a tabela, a Metric View ou o Genie Agent. O app pergunta ao Genie One, com a identidade de quem está logado, e confere a fonte e o valor.',
    acao: 'Clique em “Carregar perguntas da demo”, deixe “Genie One” marcado e clique em “Validar no Genie One” (cerca de 1 minuto e meio).',
  },
  {
    aba: 'val', alvos: ['val-resultado', 'val-rodar'], tipo: 'leitura', tempo: '1 min', titulo: 'De onde veio cada resposta',
    fala: 'Cada resposta mostra de onde veio: Genie Agent, tabelas e Pages, marcadas como do domínio, fora dele ou da camada bruta. No workspace de demo, o Genie One responde com outros domínios parecidos: é a Unity Ontology escolhendo a fonte, e é isso que as camadas 1 a 4 ajudam a direcionar.',
  },
  {
    aba: 'val', alvos: ['val-alvo'], tipo: 'escrita', tempo: '1 min', titulo: 'Comparar com o Genie Agent',
    fala: 'No Genie Agent as tabelas já vêm escolhidas, então o teste mede só a configuração do agente. Os benchmarks do agente viram o gabarito, e cada rodada fica salva para comparar com a próxima. Na demo recém-criada, a “receita líquida do ciclo C10” costuma vir com os cancelados somados: a regra “receita é só FATURADO” precisa morar numa Metric View.',
    acao: 'Clique em “Genie Agent”, em “Importar benchmarks” e em “Validar no Genie Agent”.',
  },
  {
    aba: 'fix', extra: 'L2.1', alvos: ['fix-propostas', 'fix-topo'], tipo: 'escrita', tempo: '2 min', titulo: 'Chaves primárias',
    fala: 'O app testa unicidade e nulos antes de propor: tb_vendas_consolidado_v2 é recusada porque o id se repete. Aplique as de dim_consultora e dim_regiao.',
    acao: 'Clique em “Gerar propostas”, deixe marcadas dim_consultora e dim_regiao e clique em “Aplicar selecionadas”.',
  },
  {
    aba: 'fix', extra: 'L2.3', alvos: ['fix-propostas', 'fix-topo'], tipo: 'escrita', tempo: '2 min', titulo: 'Metric View com a regra',
    fala: 'A IA escreve o YAML de mv_pedidos com joins, sinônimos e formato em BRL. Antes de aplicar, edite a medida para filtrar status = \'FATURADO\'. Correções que mudam quem acessa o dado vêm desmarcadas e com o selo “muda acesso”.',
    acao: 'Clique em “Gerar propostas”, edite a medida e clique em “Aplicar selecionadas”.',
  },
  {
    aba: 'overview', alvos: ['rodar-de-novo'], tipo: 'escrita', tempo: '1 min', titulo: 'Rodar o scan de novo',
    fala: 'Mesmo domínio, depois das correções.',
    acao: 'Clique em “Rodar scan de novo”.',
  },
  {
    aba: 'overview', alvos: ['comparacao', 'nota'], tipo: 'leitura', tempo: '1 min', titulo: 'O que mudou',
    fala: 'A nota sobe, e o card “O que mudou desde o scan anterior” lista check a check os objetos resolvidos e os novos. Com o app lendo o Discover, a camada 2 só passa de 60 quando o schema ouro estiver num Domain com Pages publicadas.',
  },
  {
    aba: 'plan', alvos: ['plano', 'plano-gerar'], tipo: 'escrita', tempo: '2 min', titulo: 'Plano com IA',
    fala: 'A IA propõe o domínio piloto, Vendas, e um KPI, e põe as ações em ordem, com a fase da metodologia, o efeito esperado e quais o app já corrige, citando os objetos reais.',
    acao: 'Clique em “Gerar plano”.',
  },
]
