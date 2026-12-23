# PABX Cloud — PABX IP em nuvem multiempresa com discador de cobrança (IXC Provedor)

PABX em nuvem para **revenda**: você hospeda um único servidor e vende o serviço para várias empresas.
Cada empresa tem seus próprios ramais, troncos SIP, filas, URAs, gravações e relatórios, isolados das demais.
Inclui um **discador automático com call flow** para o setor de cobrança, que busca os clientes inadimplentes
direto do **IXC Provedor**.

| Componente | Tecnologia |
|---|---|
| Central telefônica | Asterisk 20 (PJSIP) |
| API + painel | Python (FastAPI) + SPA em JavaScript puro |
| Banco de dados | PostgreSQL 16 |
| Implantação | Nativa em Ubuntu 22.04/24.04 (VM/LXC Proxmox) |

## Funcionalidades

**Revenda (superadmin)**
- Cadastro de empresas com plano: máx. de ramais, troncos, canais simultâneos e canais do discador, mensalidade.
- Visão da revenda: empresas ativas, ramais, chamadas, receita mensal. Suspender uma empresa bloqueia o login dela.
- Diagnóstico do Asterisk (registros, contatos, canais) e reaplicação da configuração.

**Painel e identidade visual**
- Painel moderno e responsivo (computador, tablet e celular), com modo claro/escuro.
- Identidade visual configurável em *Revenda › Identidade visual*: nome, logotipo (versões para fundo claro e escuro),
  cores principal/destaque/menu, frase da tela de login e contatos de suporte — aplicados em todo o painel e no login.
  Vem com a identidade **UPDOWN** (logos, favicon e paleta oficiais em `frontend/brand/`).

**PABX (por empresa)**
- Ramais SIP (criação em lote, senha gerada, dados para configurar o aparelho/softphone, WebRTC opcional).
- Um ou **vários troncos SIP** por empresa (com registro ou por IP), limite de canais, prefixo de discagem e bina.
- Rotas de entrada por DID com **horário de atendimento**; destino padrão por tronco.
- Rotas de saída por padrão de discagem com **failover** entre troncos.
- **Interfones / portarias (Intelbras e outros porteiros IP SIP):** cada porteiro vira um tronco SIP virtual
  (registro com usuário/senha ou por IP fixo), chama **qualquer número interno** da empresa (ramal, fila, URA), aceita
  vídeo H.264 e repassa o DTMF de abertura da porta. Nunca disca para fora pelas operadoras. Os ramais também podem
  ligar para o porteiro. Porteiros que abrem só por requisição HTTP (ex.: Hikvision ISAPI) usam
  Interfones › **Abertura HTTP** (URL, usuário e senha digest): o botão "Abrir porta" faz o **servidor** enviar o
  comando, então a URL precisa ser alcançável pelo servidor (redirecionamento de porta liberado só para o IP do PABX, ou VPN).
  Sem isso, o **app do Windows** num PC da mesma rede do porteiro abre direto pelo IP privado (ex.: `192.168.0.140`):
  o app faz a requisição e o servidor só calcula a resposta digest, então a senha nunca vai para o PC.
- **Webphone no navegador** (botão flutuante em todas as telas): liga para ramais, números externos pelos troncos e
  interfones; recebe chamadas junto com o telefone de mesa (inclusive das filas); teclado DTMF, mudo, espera, vídeo do
  porteiro e botão **Abrir porta**. Usa o ramal vinculado ao usuário (Usuários › Editar › Ramal) e conecta pela mesma
  porta HTTPS do painel; nada novo para liberar no firewall. Números do registro de chamadas viram clique-para-ligar.
  - Também abre em janela própria em `https://SEU_IP:48443/webphone` (botão ↗ no webphone) e pode ser **instalado como
    app** (menu do navegador › Instalar / "Adicionar à tela inicial"); com o app aberto, o botão do painel fica em espera
    para não tocar duas vezes no mesmo computador.
  - **Histórico** de chamadas do ramal (recebidas, feitas e perdidas) com clique para retornar.
  - **Vídeo** do interfone/ramal com câmera e **teclas digitadas pelo cliente desde a URA**, mostradas já enquanto
    toca e ao vivo durante a ligação.
- Filas de atendimento (rodízio, tocar todos, menos recente...), URAs com menu de teclas, upload de áudios
  (convertidos automaticamente para o formato do Asterisk).
- **Todas as ligações registradas** (CDR): entrada, saída, interna e discador, com filtros, exportação CSV e
  **gravação** ouvida direto no painel.
- Dashboard em tempo real: chamadas do dia, por hora, TMA, status dos ramais/troncos, chamadas em curso.
- Ao vivo: desligar chamada, **monitoria** (escutar, sussurrar, entrar) e **click-to-call**.
- Perfis: administrador, supervisor e agente (agente vê só as próprias ligações).

**Discador de cobrança**
- Importa do IXC os títulos em aberto (`fn_areceber`, status `A`) vencidos dentro de uma faixa de dias e valor mínimo,
  agrupa por cliente e busca os telefones (celular, WhatsApp, fixo, comercial).
- Reimportar atualiza valores e marca como **pago** quem saiu da lista de inadimplentes no IXC.
- Também aceita contatos manuais ou importação por CSV.
- Janela de horário e dias da semana, ligações simultâneas, número de tentativas, intervalo entre tentativas,
  alternância entre os telefones do cliente, detecção de caixa postal (AMD).
- **Call flow** configurável no painel:
  - *URA de cobrança*: mensagem → (opcional) fala o valor em aberto → menu de teclas. Cada tecla pode **transferir**
    para fila/ramal de cobradores, **encerrar** com áudio ou **repetir**, e registra um resultado
    (transferido, promessa de pagamento, já pagou, retornar, não ligar mais).
  - *Transferência direta*: quando o cliente atende, vai direto para a fila de cobradores.
- Acompanhamento por contato: status, tentativas, tecla digitada, última ligação; as ligações aparecem no CDR com a campanha.

## Arquitetura

```
             Telefones / softphones (SIP)        Operadoras (troncos SIP)
                           │                               │
                    ┌──────▼───────────────────────────────▼──────┐
                    │                 Asterisk 20                  │
                    │  pjsip/extensions/queues_pabx.conf gerados   │
                    └──────▲───────────────────────────┬──────────┘
          reload + Originate│ AMI (127.0.0.1:5038)      │ eventos: Cdr, UserEvent, OriginateResponse
                    ┌──────┴───────────────────────────▼──────────┐       ┌─────────────┐
   Navegador ─────► │   API FastAPI + painel  ·  motor do discador │ ────► │ IXC Provedor│
   (painel)  :8000  └──────────────────────┬───────────────────────┘ HTTPS └─────────────┘
                                           │
                                     PostgreSQL
```

- Cada alteração no painel regenera os arquivos em `/etc/asterisk/pabx/` e recarrega o Asterisk via AMI.
- Isolamento: cada empresa tem contextos próprios (`from-ext-<empresa>`, `t-<empresa>`, `in-<empresa>-<tronco>`),
  endpoints prefixados (`<empresa>_<ramal>`) e `accountcode` próprio — uma empresa nunca alcança ramais de outra.
- O Asterisk envia cada CDR como evento AMI; a API grava no PostgreSQL. Gravações ficam em
  `/var/spool/asterisk/monitor/<empresa>/AAAA/MM/DD/`.

## Instalação (Proxmox: VM ou LXC)

Em uma VM ou container LXC **Ubuntu 22.04 ou 24.04**:

```bash
git clone -b claude/epic-ptolemy-l7scpu https://github.com/FelpLuis/PABXPROV.git /root/PABXPROV
```

```bash
cd /root/PABXPROV && EXTERNAL_IP=SEU_IP_PUBLICO PANEL_ALLOWED_IPS=SEU_IP_DE_ACESSO bash install/install.sh
```

O script instala Asterisk, PostgreSQL e o painel como serviços systemd e mostra o login gerado.
O painel abre em `https://SEU_IP:48443`, com HTTPS e certificado autoassinado, e só aceita os IPs de `PANEL_ALLOWED_IPS`.
Guia completo (criação do LXC, NAT/portas, backup, HA no cluster): **[docs/PROXMOX.md](docs/PROXMOX.md)**.

### Portas / firewall

| Porta | Uso | Liberar para |
|---|---|---|
| 5060 UDP/TCP | SIP | ramais, porteiros e operadoras |
| 10000–20000 UDP | áudio (RTP) | todos |
| 48443 TCP | painel, API e webphone (HTTPS) | só os IPs autorizados (`PANEL_ALLOWED_IPS`) |
| 5038 / 5432 / 8088 | AMI / PostgreSQL / WebSocket do Asterisk | **não expor** (só em 127.0.0.1) |

O instalador ativa o **fail2ban** para o SIP, e o painel bloqueia por 15 minutos o IP que errar a senha 10 vezes.

## Primeiros passos

1. **Empresas** → *Nova empresa*: defina o plano e o administrador da empresa.
2. Selecione a empresa no topo (ou entre com o administrador dela).
3. **Troncos SIP**: cadastre a(s) operadora(s). Use *Prefixo de discagem* conforme a operadora
   (ex.: `0`, `0XX15`, `55`) e informe o destino padrão das chamadas recebidas.
4. **Ramais**: crie os ramais (ou em lote). Em *Configurar aparelho* estão servidor, usuário (`empresa_ramal`) e senha.
5. **Filas**, **Áudios** e **URAs**: monte o atendimento. Ramais, filas e URAs compartilham a numeração da empresa.
6. **Rotas de entrada**: associe cada DID a um destino, com horário de atendimento se quiser.
7. **Rotas de saída**: ex.: padrões `_0XXXXXXXXX.` e `_XXXXXXXXXX.` → tronco principal → tronco reserva.

### Discador de cobrança com IXC

1. No IXC, crie um usuário de API (token) com permissão de leitura em **Clientes** e **Contas a receber**.
2. **Integração IXC**: informe a URL do IXC, o ID do usuário e o token → *Testar conexão* → *Ver inadimplentes*.
3. **Áudios**: envie as mensagens (ex.: “Olá, aqui é do Provedor X, identificamos uma pendência...” e
   “Tecle 1 para falar com um atendente, 2 se já pagou, 3 para receber o boleto...”).
4. **Filas**: crie a fila dos cobradores (ex.: `600`) com os ramais da equipe.
5. **Discador** → *Nova campanha*: tronco, horário, tentativas, filtros do IXC (dias de atraso, valor mínimo, filial)
   e o call flow (teclas → ação → resultado).
6. *Importar do IXC* → *Iniciar*. Acompanhe em *Contatos* e no Dashboard. Reimporte periodicamente para dar baixa
   em quem pagou.

CSV para campanhas manuais (separador `;` ou `,`):

```
nome;telefone;telefone2;documento;valor
João da Silva;(11) 98888-7777;1133334444;123.456.789-00;149,90
```

Também aceita direto o relatório **Boletos em aberto** do IXC (colunas *Razão social/nome*, *Telefone celular*,
*Telefone comercial* e o *ID* do cliente). Pelo Erasoft: cadastre-o como **tronco** (host do Erasoft + um ramal dele
só para o discador) e escolha esse tronco na campanha; no modo *fila*, quem atende vê no webphone **nome, telefone e
CPF** do cliente (CPF buscado no IXC pelo ID quando a planilha não traz). *Contatos → Exportar mailing (Erasoft)* gera
o arquivo para o discador do Erasoft: sem acentos, pontos ou traços, telefones e CPF só com números.
Clicar no card do cliente no softphone abre o IXC no navegador do PC e copia o ID do cliente para colar na busca de
Clientes (o IXC abre o cadastro numa janela interna, sem link direto; app Windows 1.6.5+). Se o seu IXC abrir um
cliente pelo endereço, informe o modelo em *Integração IXC › Link do cadastro do cliente* com `{id}`.

### Falar o valor em aberto (opcional)

A opção “Falar o valor em aberto” usa `SayNumber` em português. Para isso instale no Asterisk um pacote de sons
**pt_BR** (diretório `/var/lib/asterisk/sounds/pt_BR`) e grave três áudios curtos no volume de sons:
`pabx/sys/reais.wav`, `pabx/sys/e.wav` e `pabx/sys/centavos.wav` (WAV 8 kHz mono).
Sem esses arquivos o restante do call flow funciona normalmente — apenas o valor não é falado.

## Webphone e outro PABX (ex.: Erasoft)

A conta do webphone vem do **cadastro do usuário no painel**: no app/EXE/navegador o usuário só faz login.
- **Ramal UPDOWN:** campo "Ramal do usuário" em Usuários.
- **Outro PABX sem WebSocket** (ex.: Erasoft): em Usuários, preencha "PABX externo" (domínio `servidor` ou
  `servidor:porta`, usuário/ramal, usuário de autenticação se diferente, senha), como no MicroSIP/3CX. O **servidor
  UPDOWN registra a conta** no outro PABX por SIP comum (UDP 5060) e faz a ponte com o webphone; a senha fica só no
  servidor. O outro PABX precisa alcançar este servidor (UDP 5060 e 10000-20000). Em ⚙ do webphone aparece o estado do
  registro. Mudou a conta no painel: o usuário toca "Salvar e reconectar" em ⚙ (ou entra de novo).
  - Os **porteiros continuam funcionando**: o ramal UPDOWN do usuário (porteiro, filas) toca no mesmo webphone, com
    vídeo e "Abrir porta"; discar o número de um porteiro vai para ele, o resto vai para o outro PABX.
  - Ligações pelo outro PABX são **gravadas** e entram no relatório como entrada/saída.
  - **Transferir** usa REFER (o outro PABX transfere a ligação). **Consultar antes** põe a ligação em espera, liga para o destino pelo webphone e "Completar transferência" une as duas no servidor UPDOWN (REFER com Replaces) — não depende dos códigos `*1`/`*4` do outro PABX; o botão vermelho durante a consulta desliga só o destino.
  - Telefones/softphones registrados direto no outro PABX (ex.: MicroSIP no Erasoft) não passam pelo UPDOWN: não dá
    para escutar nem gravar.
- No webphone, ⚙ tem só microfone/alto-falante, não perturbe (recusa só ligações externas), atendimento automático e,
  no Windows, iniciar com o sistema.
- **Escuta por código** (admin/supervisor com ramal ou PABX externo): `*5` + ramal escuta, `*6` sussurra, `*7` entra
  na conversa; vale o ramal UPDOWN ou o número da pessoa no outro PABX.

## Apps do webphone (Windows e Android)

Não dependem do Chrome: o app Windows traz o próprio motor de navegador (Electron) e o Android usa o WebView do sistema.
No primeiro uso pedem o endereço do servidor (ex.: `https://190.111.110.14:48443`) e mostram a impressão digital do
certificado para confirmar; depois disso só aceitam aquele certificado (se mudar, a conexão é bloqueada).

**Gerar e publicar no próprio servidor** (fica para download no painel, só para os IPs liberados; o webphone mostra
"Baixar app: Windows | Android" quando os arquivos existem):

```bash
cd /root/PABXPROV && bash install/build-apps.sh
```

Para atualizar os computadores dos operadores basta subir a versão em `apps/desktop/package.json`, rodar o
`build-apps.sh` e esperar: cada app Windows (1.6.1 ou mais novo) se atualiza sozinho em até 4 horas ou na próxima vez
que abrir. A tela do webphone (botões, layout) vem do servidor e já muda com `git pull` + `install.sh`, sem gerar app.

| | Windows | Android |
|---|---|---|
| Código | `apps/desktop` | `apps/android` |
| Gerar | `apps/desktop/build.sh` → `dist/UPDOWN-Webphone-Setup-*.exe` e versão portátil `.zip` | `apps/android/build.sh` → `dist/UPDOWN-Webphone-*.apk` |
| Requisitos de build (Linux) | Node 18+, `nsis`, `zip`, Python + Pillow | `openjdk-17-jdk-headless android-sdk-platform-23 aapt zipalign apksigner dalvik-exchange` |
| Em segundo plano | fecha para a bandeja; opção "Iniciar com o Windows" | serviço em primeiro plano + pedido para ignorar economia de bateria |
| Chamada recebida | notificação do Windows e janela em destaque | notificação em tela cheia |
| Instalação pronta | `/downloads/UPDOWN-Webphone-Instalar.bat` (gerado pelo `build-apps.sh`): baixa e instala o app já apontado para este servidor, com o certificado fixado; o usuário só faz o login | — |
| Transferir | ao clicar em Transferir aparece, ao lado (janela alarga; no celular, embaixo), a lista dos colegas com o **ramal no PABX externo**, agrupada pelas **filas** (ramal externo = mesmo número do ramal interno membro da fila; o setor do usuário primeiro, depois as outras filas e "Outros"), com busca; clicar preenche o destino | lista embaixo da tela |
| Atualização | **automática**: confere `/downloads/versions.json` ao abrir e a cada 4 h; baixa (com o certificado fixado) e instala em silêncio fora de ligação, reabrindo sozinho | manual: instalar o APK novo por cima |
| Login | **fica logado sem prazo**; só sai quando o administrador clica em **Revogar acesso** (Usuários) — o app volta à tela de login em até 1 min | como no navegador (expira em 12 h) |

- **Assinatura do Android:** `apps/android/release.keystore` + `keystore.properties` (fora do Git). Guarde-os:
  atualizações do APK precisam da mesma chave, senão o Android recusa instalar por cima.
- O `.exe` não é assinado digitalmente: o Windows SmartScreen mostra "Editor desconhecido" (Mais informações → Executar
  assim mesmo). Para remover o aviso é preciso um certificado de assinatura de código.

## Desenvolvimento e testes

```bash
cd backend && pip install -r requirements-dev.txt
```

```bash
cd backend && python -m pytest -q
```

Rodar a API localmente sem Asterisk (SQLite):

```bash
cd backend && PABX_DATABASE_URL=sqlite:///./dev.db PABX_AMI_ENABLED=false PABX_ASTERISK_CONF_DIR=./conf-dev uvicorn app.main:app --reload
```

Estrutura:

```
backend/app/
  asterisk/confgen.py   gera pjsip/extensions/queues por empresa e o call flow de cada campanha
  asterisk/ami.py       cliente AMI assíncrono (reconexão, ações, listas, eventos)
  asterisk/service.py   aplica configuração e grava CDR
  dialer/engine.py      motor do discador (janela, limites, tentativas, resultados)
  integrations/ixc.py   cliente da API do IXC Provedor
  routers/              rotas da API (empresas, telefonia, chamadas, discador, sistema)
asterisk/conf/          configuração base do Asterisk (subrotinas de gravação, limites, saída, discador)
frontend/               painel web
```

O projeto foi validado de ponta a ponta com Asterisk 20 real: geração/recarga da configuração, discador originando
pelo tronco, call flow com tecla (DTMF) transferindo para a fila, CDR com campanha e gravação no PostgreSQL.

## Próximos passos sugeridos

- Correio de voz e captura de chamadas por grupo.
- Registrar no IXC (atendimento/observação) o resultado de cada ligação da cobrança.
- Envio de boleto/PIX por SMS ou WhatsApp quando o cliente escolher a opção no call flow.
- Relatórios de faturamento por empresa (minutos por tronco) para a revenda.
