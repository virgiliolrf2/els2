# Script da Reunião — Elysium x NeuralMind

**Duração: 30 minutos**
- 14 min apresentação
- 6 min demo ao vivo (se possível)
- 10 min perguntas e conversa aberta

**Contato: Kleber (NeuralMind)**

---

## ANTES DE COMEÇAR

- Ter o master + 1 node rodando localmente (demo ao vivo)
- Dashboard aberto no navegador (localhost:5000)
- Terminal com SDK pronto para submeter job
- Papers prontos para enviar: DiLoCo (DeepMind), Zero-Bubble Pipeline
- Saber que a NeuralMind foi fundada por Roberto Lotufo (CTO) e Patrícia Tavares
- BERTimbau foi treinado com TPU v3-8 do Google (grant de cloud credits)

---

## ABERTURA (2 min) — Slide 1

*Deixar a capa aparecer 5 segundos. Respirar.*

> "Kleber, obrigado por separar esse tempo. Vou ser direto com você: eu pesquisei bastante o trabalho da NeuralMind antes de entrar em contato. Conheço o BERTimbau, acompanhei o lançamento do Jurema com o Escavador, e entendo que vocês trabalham com dados jurídicos sensíveis todo dia.
>
> A Elysium foi construída pensando exatamente nesse tipo de cenário: treinar modelos grandes gastando menos, sem abrir mão de segurança. Em 15 minutos eu mostro como, e aí a gente conversa."

---

## SLIDE 2 — POR QUE VOCÊS (2 min)

> "Antes de falar da Elysium, quero mostrar que eu fiz o dever de casa."

- "Vocês criaram o BERTimbau em 2020. Foi o primeiro BERT treinado de verdade para português brasileiro. Virou referência em NER, STS e classificação de textos."

- "Ano passado lançaram o Jurema 7B, modelo jurídico open-source com R$10 milhões da FINEP. Passou na OAB com 67%, acima da nota de corte."

- "Além disso tem o NeuralSearchX para busca semântica, o Tagger para compliance, e parceria com o TCU no projeto INACIA."

*Pausa. Olhar para o Kleber.*

> "A pergunta natural é: para onde vocês vão agora? Jurema 13B? 70B? Continued pre-training de LLaMA para regulatório? Tudo isso exige GPU. Muita GPU."

**Se o Kleber comentar algo aqui** (tipo "é, compute é nosso gargalo"):
> "É exatamente isso que a gente resolve. Deixa eu mostrar."

**Se ele corrigir algo** (tipo "na verdade estamos pensando em X"):
> "Interessante, isso se encaixa ainda melhor. Guarda esse ponto que eu retomo no final."

---

## SLIDE 3 — QUEM SOMOS (1 min)

> "A Elysium resolve esse problema de três formas."

1. **50 a 70% mais barato** — "Usamos GPUs consumer que hoje ficam paradas. RTX 4090 ociosa é dinheiro queimando."

2. **Rede de GPUs** — "Existem milhões de 4090 no mundo. A gente conecta e orquestra."

3. **Segurança de ponta** — "Tudo criptografado. Tolerância a falhas bizantinas. Nenhuma GPU vê o dataset completo."

> "E a plataforma já funciona: 172 testes automatizados passando, arquitetura de produção."

---

## SLIDE 4 — O DESAFIO (1.5 min)

> "Mas vocês já sabem disso na pele..."

- "Uma H100 na AWS custa $3.93 por hora. Para treinar um LLM de 7B do zero, são necessárias 30 a 80 mil GPU-horas. Isso dá de US$120K a 350K só em compute."

- "Mesmo com os cortes de preço de 2025, conseguir um cluster grande para treinos longos ainda exige semanas de planejamento e compromisso de meses."

- "Só para adaptar um modelo ao português, um CPT de 7B a 13B custa entre US$11K e 44K nos provedores tradicionais."

- "E tem o lock-in: taxas de transferência, armazenamento, rede. Somam 20 a 40% a mais escondido na conta."

*Se o Kleber acenar com a cabeça ou demonstrar reconhecimento:*
> "Pois é. A gente sente isso todo dia. Agora vou mostrar como resolvemos."

---

## SLIDE 5 — COMO FUNCIONA (1.5 min)

> "Na prática, o fluxo é simples."

1. "Vocês enviam o job pelo SDK, Dashboard ou API."
2. "Nosso servidor central orquestra tudo: distribui tarefas, gerencia certificados, monitora em tempo real."
3. "As GPUs trabalham em paralelo e devolvem gradientes, não dados."

**Detalhar os diferenciais:**

> "A agregação usa mediana ponderada, não média simples. Isso filtra automaticamente qualquer contribuição maliciosa ou corrompida."

> "E os gradientes são comprimidos com Top-K antes de sair da GPU. Redução de até 100x no tráfego de rede. Na prática, uma conexão doméstica de 100 Mbps já funciona."

> "Sobre modelos: aceitamos qualquer modelo do HuggingFace. LLaMA, Mistral, Gemma, Qwen, BERT, o que vier. E para alinhamento temos DPO, PPO e ORPO integrados. Visão com LLaVA, áudio com Whisper."

---

## SLIDE 6 — ARQUITETURA (30 seg)

> "Visualmente, funciona assim..."

*Apontar para o diagrama.*

> "O dataset é fatiado e criptografado antes de sair do ambiente de vocês. Cada GPU recebe só um pedaço pequeno. Os gradientes voltam comprimidos e criptografados. O agregador combina tudo por mediana."

---

## SLIDE 7 — RESILIÊNCIA (1.5 min)

> "Uma pergunta que todo mundo faz: e se alguém desligar o PC no meio do treino?"

- "O sistema faz verificação automática a cada 30 segundos."
- "Se uma GPU não responde em 60 segundos, é marcada como inativa."
- "Em 120 segundos, o backup assume e a tarefa é redistribuída automaticamente."
- "Write-Ahead Log garante que nenhum gradiente se perde."

> "Na prática, vocês nem percebem que um nó caiu. O treinamento continua."

*Apontar para a comparação com AWS Spot:*

> "Comparando: na AWS Spot, você recebe um aviso de 2 minutos antes de perder a instância. Sem failover automático. Se não salvou checkpoint, perdeu o progresso. Aqui isso não acontece."

---

## SLIDE 8 — SEGURANÇA (1.5 min)

> "Para vocês, segurança não é feature, é requisito. Dados jurídicos, TCU, LGPD."

Passar rapidamente pelos 4 pilares:

1. **Transporte** — "mTLS. Cada máquina recebe certificado único de curta duração. Validação por fingerprint de hardware."

2. **Dados** — "ChaCha20, AES-256, troca de chaves X25519. As chaves mudam a cada etapa do treinamento. Forward secrecy real."

3. **Processo** — "Sandbox isolado. Memória travada, não vai para o disco. Dados zerados ao liberar memória."

4. **Integridade** — "Resultados combinados por mediana, não média. Detecção automática de outliers. Se uma GPU tentar sabotar, o sistema descarta."

> "Nem nós conseguimos ler os gradientes em trânsito."

**Se o Kleber perguntar sobre LGPD aqui:**
> "Boa pergunta. Guarda que eu tenho um slide só sobre isso. Mas resumindo: nenhuma GPU vê dados brutos, e contratualmente podemos assinar DPA nos termos do Art. 39 da LGPD."

---

## SLIDE 9 — ECONOMIA (1.5 min)

> "Agora, os números."

*Apontar para a tabela:*

- "AWS: $3.93 por hora. Azure: $6.98. GCP: $3.00."
- "Nós: $0.80 a $1.20. Porque a GPU consumer custa centavos para alugar no mercado."

*Destacar os cenários:*

- "BERT-Large que custa $754 na AWS? Com a gente, $150 a $230."
- "CPT de um 7B: $4.400 a $6.600 versus $21.600 na AWS."
- "13B: $8.800 a $13.200 versus $43.200."

> "Economia de 50 a 70% versus on-demand nos hyperscalers. Sem taxas escondidas."

---

## SLIDE 10 — 1x H100 vs 8x RTX 4090 (1 min)

> "Uma pergunta natural: mas uma RTX 4090 não é fraca perto de uma H100?"

- "Pelo mesmo $3.93 por hora, você aluga 1 H100 ou 8 RTX 4090 a $0.49 cada."
- "Memória total: 192GB versus 80GB."
- "TFLOPS em FP16: 1.320 versus 989."

> "Claro que a H100 tem NVLink com 900 GB/s de banda. Mas com DiLoCo e compressão Top-K, o overhead de rede fica em 10 a 20%. Você paga metade do preço e demora um pouco mais. Para continued pre-training, que não é latency-critical, a conta fecha muito bem."

---

## SLIDE 11 — NA PRÁTICA (1.5 min)

> "Concretamente, o que vocês poderiam fazer com a Elysium?"

**Cenário 1: Escalar o Jurema**
> "O Jurema 7B já existe. O próximo passo natural é o 13B. CPT de 13B: cerca de $9K com a gente versus $38K na Azure. Para 70B: $50K versus $200K. Economia de 75%."

**Cenário 2: CPT regulatório**
> "Adaptar um LLaMA ou Mistral para regulatório, compliance, auditoria pública. 7B por $5K, 13B por $10K. Na AWS seria $22K e $44K."

**Cenário 3: Alinhamento**
> "Alinhar o Jurema com dados de feedback do NeuralSearchX e do Tagger. DPO de um 7B por $200 versus $800 na AWS. PPO com reward model por $500 versus $2K."

> "Kleber, qual desses cenários faz mais sentido para vocês hoje?"

*Esperar a resposta. Isso abre a conversa e mostra que você está ouvindo, não só vendendo.*

---

## SLIDE 12 — A GRANDE PERGUNTA (1 min)

> "Sei que essa é a pergunta que vocês vão fazer pro jurídico de vocês: se são GPUs de terceiros, como garantir que os dados não vazam?"

*Apontar para o resumo visual:*

- "A NeuralMind vê tudo: envia o job, acompanha métricas, recebe o modelo."
- "O servidor Elysium só vê metadados. Não acessa conteúdo."
- "Cada GPU vê só um fragmento criptografado. Nunca o dataset completo."
- "Um atacante externo vê tráfego ilegível. Forward secrecy em cada etapa."

> "É praticamente impossível reconstruir os dados a partir dos gradientes, especialmente com compressão Top-K e batches grandes."

---

## SLIDE 13 — INTEGRAÇÃO (1 min)

> "Integrar é simples."

*Mostrar o código:*

> "Poucas linhas de Python. Poderia ser `neuralmind/jurema-7b` ali no model_id. Funciona com qualquer modelo do HuggingFace. Dashboard mostra loss, throughput, custo acumulado em tempo real."

> "Se vocês já usam HuggingFace, que usam, em 30 minutos vocês estão rodando."

---

## SLIDE 14 — STATUS (30 seg)

> "E não é só promessa. A plataforma está funcionando."

> "Fine-tuning real do BERTimbau-large rodando com 4 GPUs. 172 testes automatizados passando. Dashboard React em produção."

---

## DEMO AO VIVO (6 min, se possível)

*Se tiver o sistema rodando:*

> "Kleber, quer ver funcionando? Posso submeter um job agora."

1. Abrir o Dashboard — mostrar a interface
2. No terminal, rodar: `els train llm --model neuralmind/bert-base-portuguese-cased --dataset test_dataset.jsonl --lora-rank 16`
3. Mostrar o job aparecendo no Dashboard
4. Mostrar loss descendo, GPUs ativas, throughput

> "Isso é ao vivo, rodando aqui. Imagina com 20, 50, 100 GPUs."

*Se não tiver demo:*

> "Na próxima conversa eu posso mostrar rodando ao vivo. Ou, melhor ainda, vocês mandam um dataset de teste e eu rodo para vocês."

---

## SLIDE 15 — VAMOS CONVERSAR (1.5 min)

> "Proposta: piloto gratuito, sem risco."

1. "Vocês escolhem um treinamento real. Jurema, CPT regulatório, o que fizer mais sentido."

2. "A gente roda lado a lado com a AWS. Entregamos um relatório comparando custo, tempo e qualidade do modelo."

3. "Se funcionar, evoluímos juntos. SLA, GPUs dedicadas, integração direta no pipeline de vocês."

> "Vocês decidem com dados na mão, não com slide."

*Pausar. Deixar o Kleber reagir.*

---

## SLIDE 16 — OBRIGADO

> "Essas são minhas informações de contato. Fico à disposição para qualquer dúvida."

---

# PERGUNTAS E INTERAÇÕES COM O KLEBER

## Perguntas que ele provavelmente vai fazer

### "De onde vêm as GPUs? Como garante que vai ter GPU suficiente?"

> "Hoje temos GPUs de beta testers: gamers, pesquisadores, criadores de conteúdo que monetizam hardware ocioso. O modelo é escalável: para cada cliente, precisamos de 10 a 50 GPUs conectadas. Com pagamento por hora computada, a rede cresce naturalmente."
>
> "Para o piloto de vocês, eu garanto pessoalmente um cluster dedicado. Se precisar, aloco minhas próprias máquinas. O piloto é para provar que funciona, não para testar a rede em escala."
>
> "A longo prazo: parcerias com universidades, lan houses, datacenters regionais. Tem RTX 4090 parada em cada laboratório de computação do Brasil."

---

### "A latência de rede não mata o desempenho?"

> "Ótima pergunta. NVLink faz 900 GB/s, internet faz 1 a 10 Gbps. A diferença é enorme. Mas a gente não tenta competir com NVLink; a gente contorna."
>
> "Primeiro: DiLoCo, do DeepMind. Cada worker treina localmente por vários steps antes de sincronizar. Reduz sincronizações de milhares para dezenas."
>
> "Segundo: compressão Top-K de até 100x. Só os valores mais significativos trafegam na rede."
>
> "Terceiro: pipeline parallelism com SWARM routing. Comunicação só entre stages adjacentes, não all-to-all."
>
> "Resultado: para continued pre-training e fine-tuning, o overhead fica em 10 a 20%. Você paga 50 a 70% menos e demora um pouco mais. Para treinos que não são latency-critical, como CPT, o ROI é claro."

---

### "E a LGPD? Dados judiciais em computadores de terceiros?"

> "Três pontos."
>
> "Primeiro: nenhuma GPU vê dados brutos. O dataset é fragmentado e criptografado antes de sair do ambiente de vocês. O que trafega são gradientes, números matemáticos. Não dá para reconstruir o texto original."
>
> "Segundo: contratualmente, a Elysium atua como Operador nos termos da LGPD, Art. 39. Podemos assinar DPA especificando que dados nunca saem descriptografados, workers não armazenam nada após processamento, e logs de auditoria ficam disponíveis."
>
> "Terceiro: o sistema suporta privacidade diferencial como camada extra. Se o contrato com o TCU exigir, a gente liga. Impacto no treinamento: 2 a 5% a mais no loss, aceitável para compliance."
>
> "Na prática: é mais seguro que mandar o dataset inteiro para um servidor da Amazon na Virgínia."

---

### "Você tem equipe? Quem mais trabalha nisso?"

> "Construí a plataforma inteira: backend, frontend, criptografia, pipeline de ML. Mais de 100 mil linhas de código, 172 testes passando, arquitetura que implementa papers recentes como DiLoCo."
>
> "Não tenho equipe grande hoje. Tenho código funcionando. E para o piloto, o que importa é resultado: se o modelo treina, se o custo bate, se a segurança aguenta. Isso eu provo rodando."
>
> "Se fizer sentido crescer juntos, monto equipe. Mas primeiro: resultado."

---

### "Como se compara com Together.ai, Modal, SaladCloud?"

> "Together.ai e Modal são cloud GPU: você aluga H100 deles. São intermediários. Preço melhor que AWS, mas centralizado."
>
> "SaladCloud é o mais parecido: rede de GPUs consumer. Mas o foco deles é inferência, não treinamento. Não tem pipeline parallelism, DiLoCo, nem tolerância a falhas bizantinas."
>
> "A Elysium é a única que combina rede distribuída, treinamento distribuído, segurança end-to-end e tolerância a falhas. Para NLP em português, não existe alternativa equivalente."

---

### "Qual o SLA? E se der problema no meio de um treino de 3 dias?"

> "Para o piloto: sem SLA formal, é gratuito. Mas eu acompanho pessoalmente cada step."
>
> "Para um contrato: podemos definir SLA com uptime mínimo de 95%, checkpoint automático a cada N steps, e re-run gratuito se o job falhar por causa da plataforma."
>
> "O sistema já faz checkpoint incremental. Se cair tudo, vocês retomam do último checkpoint, não do zero."

---

### "Quanto tempo leva para integrar?"

> "Se vocês já usam HuggingFace, que usam: 30 minutos. Instala o SDK, configura a API key, submete o job."
>
> "Se quiserem integrar no pipeline de CI/CD: temos CLI e API REST completa. Webhook de callback quando o job termina."

---

### "Podemos rodar um teste com dados reais?"

> "Com certeza. É para isso que o piloto serve. Vocês escolhem o modelo, o dataset e o objetivo. Eu configuro tudo e entrego o resultado com relatório comparativo."
>
> "Só preciso saber: qual cenário faz mais sentido para testar primeiro? Fine-tuning do Jurema, CPT regulatório, ou alinhamento com DPO?"

---

## POSSÍVEIS REAÇÕES DO KLEBER E COMO RESPONDER

### Se ele parecer cético sobre a viabilidade técnica:
> "Entendo o ceticismo. É por isso que proponho o piloto gratuito. Vocês veem rodando com os dados de vocês, sem risco. Se não funcionar, gastaram 30 minutos do tempo de vocês e zero reais."

### Se ele pedir para conversar com alguém técnico da equipe:
> "A equipe técnica sou eu. Posso entrar em qualquer nível de detalhe que vocês precisarem. Se quiserem, posso fazer uma sessão técnica com o time de ML de vocês onde a gente mergulha no código e na arquitetura."

### Se ele disser que precisa consultar internamente:
> "Claro, faz total sentido. Posso mandar um resumo por e-mail com os pontos principais e a proposta do piloto, para facilitar a conversa interna de vocês."

### Se ele perguntar sobre pricing mais detalhado:
> "Para o piloto é gratuito. Para produção, o modelo é simples: vocês pagam por GPU-hora consumida, entre $0.80 e $1.20. Sem taxa de setup, sem mínimo mensal, sem lock-in. Se em algum mês vocês não treinarem nada, não pagam nada."

### Se ele demonstrar interesse real:
> "Ótimo. Então o próximo passo seria definir o cenário do piloto. Vocês me mandam um dataset de teste e o modelo base, eu configuro e rodo. Podemos ter o primeiro resultado em uma semana."

### Se ele perguntar sobre roadmap / futuro:
> "No curto prazo: robustecer a rede, onboarding de primeiros clientes com piloto. Médio prazo: parcerias com universidades e datacenters para escalar a rede de GPUs. Longo prazo: suporte a modelos maiores (100B+) com tensor parallelism avançado e expansão para LATAM."

---

## ENCERRAMENTO (1 min)

> "Kleber, obrigado pelo tempo. Resumindo em uma frase: a Elysium permite que vocês treinem o próximo Jurema gastando uma fração do que gastariam na AWS, com segurança de ponta."
>
> "Próximo passo: me diz qual cenário faz sentido para vocês, e a gente monta o piloto."
>
> "Fico à disposição por e-mail ou WhatsApp. Qualquer dúvida, pode mandar."

---

## CHECKLIST PRÉ-REUNIÃO

- [ ] Master + 1 node rodando para demo ao vivo
- [ ] Dashboard aberto no navegador
- [ ] SDK pronto para submeter job no terminal
- [ ] Dataset de teste preparado (test_dataset.jsonl)
- [ ] Papers prontos para enviar (DiLoCo, Zero-Bubble)
- [ ] Relatório de testes (172 passed) pronto para compartilhar
- [ ] Conexão de internet estável
- [ ] Backup: screenshots do dashboard caso a demo falhe
- [ ] Apresentação v14 aberta e testada (todos os slides carregam)
- [ ] Água na mesa, câmera ligada, microfone testado
