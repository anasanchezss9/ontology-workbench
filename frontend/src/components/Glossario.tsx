import { BookOpen, X } from 'lucide-react'
import { useState } from 'react'

// Termos técnicos que aparecem no app, em linguagem de negócio.
const TERMOS: [string, string][] = [
  ['Unity Ontology', 'O entendimento comum e governado do negócio na Databricks: termos, regras e onde estão os dados certos. O Genie One consulta isso antes de responder.'],
  ['Genie One', 'O assistente de perguntas sobre dados do workspace. Escolhe sozinho onde buscar a resposta, guiado pela Unity Ontology.'],
  ['Genie Agent (sala)', 'Um assistente de um assunto (vendas, metas), com as tabelas, as regras e exemplos daquele assunto. O Genie One pode chamar um Genie Agent.'],
  ['MCP', 'O jeito de outras ferramentas, como o Claude, perguntarem ao Genie One. A resposta é a mesma que no Genie One, com o acesso de quem pergunta.'],
  ['Unity Catalog', 'Onde ficam as tabelas, as descrições, as tags e as permissões. O app lê tudo daqui.'],
  ['Schema', 'Uma pasta de tabelas, no formato catalogo.schema. O domínio piloto costuma ter um schema curado e um bruto.'],
  ['Curado / bruto', 'Curado (gold, ouro) é o dado tratado e oficial. Bruto (bronze, silver, raw) é o dado como chegou. O Genie deve responder pelo curado.'],
  ['Metric View', 'A definição oficial de uma medida (receita líquida, ticket médio), com a regra de cálculo. Evita que cada pergunta calcule de um jeito.'],
  ['Domain', 'Uma área do negócio no Discover (Comercial, Finanças), com dono, ativos e Pages. Ajuda o Genie One a ligar a pergunta ao assunto certo.'],
  ['Page', 'Um texto oficial que define um termo do negócio (o que é consultora ativa, ciclo). Fica num Domain e vale para a conta inteira.'],
  ['Certificada / depreciada', 'Certificada é a fonte oficial; depreciada é a que não deve mais ser usada. O Genie One prefere a certificada.'],
  ['Benchmark / gabarito', 'Pergunta com a resposta certa (o SQL oficial). Serve para medir se o Genie acerta e para perceber quando uma mudança quebra algo.'],
  ['Lineage', 'De onde cada tabela vem e quem a usa. O app usa para saber o que é usado de verdade.'],
  ['Tag / governed tag', 'Etiqueta numa tabela ou coluna (ex.: dado pessoal). Governed tag tem valores controlados e pode ligar uma política de acesso.'],
  ['ABAC / máscara', 'Regras de acesso que escondem ou mascaram dado sensível (CPF, e-mail) para quem não pode ver.'],
  ['Esteira', 'O processo de levar mudanças de desenvolvimento para produção com revisão (CitizenOps). Em produção, mudanças vão por ela, não pelo botão Aplicar.'],
]

export default function Glossario() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="btn btn-glass sm" id="glossario-btn" onClick={() => setOpen(true)} title="O que significa cada termo">
        <BookOpen size={14} /> Glossário
      </button>
      {open && (
        <div className="gloss-overlay" onClick={() => setOpen(false)}>
          <div className="gloss" id="glossario" onClick={(e) => e.stopPropagation()}>
            <div className="gloss-head"><b>Glossário</b><button className="icon-btn" onClick={() => setOpen(false)}><X size={16} /></button></div>
            <dl>{TERMOS.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>
          </div>
        </div>
      )}
    </>
  )
}
