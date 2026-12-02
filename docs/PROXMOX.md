# Instalação no Proxmox (sem Docker)

O PABX Cloud roda nativamente em **Ubuntu 22.04 ou 24.04**, numa VM ou em um container LXC do Proxmox.
O script `install/install.sh` instala e configura tudo: Asterisk 20, PostgreSQL, a API/painel
(serviço systemd `pabx-api`) e o discador.

> Use Ubuntu 22.04 ou 24.04 (recomendado). O Debian 12 não traz o pacote do Asterisk.

## 1. Criar o servidor no Proxmox

### Opção A — Container LXC (mais leve, recomendado)

1. No nó: **local → CT Templates → Templates** → baixe `ubuntu-24.04-standard`.
2. **Create CT**:
   - Unprivileged container: **sim** · Nesting: não é necessário
   - Disco: 20 GB ou mais (as gravações ocupam cerca de 1 MB por minuto)
   - CPU: 2 cores · Memória: 2048 MB · Swap: 512 MB
   - Rede: `vmbr0` com IP fixo (ex.: `192.168.10.50/24`, gateway da sua rede)
3. Inicie o container e entre pelo console (`pct enter <ID>` no nó).

### Opção B — Máquina virtual

Crie uma VM com a ISO do Ubuntu Server 24.04 (2 vCPU, 2 GB RAM, 20 GB de disco, VirtIO), com IP fixo.

## 2. Instalar

Dentro do container/VM, como root:

```bash
apt update && apt install -y git
```

```bash
git clone -b claude/epic-ptolemy-l7scpu https://github.com/FelpLuis/PABXPROV.git /root/PABXPROV
```

```bash
cd /root/PABXPROV && EXTERNAL_IP=SEU_IP_PUBLICO PANEL_ALLOWED_IPS=SEU_IP_DE_ACESSO ADMIN_EMAIL=seu@email.com bash install/install.sh
```

No final o script mostra o endereço do painel, o login e a **senha gerada** do administrador.
Toda a configuração fica em `/etc/pabx/pabx.env`.

- `EXTERNAL_IP`: IP público pelo qual ramais e operadoras chegam ao servidor. Se ficar vazio, o script detecta.
- `PANEL_ALLOWED_IPS`: IPs ou redes que podem abrir o painel, separados por vírgula. Qualquer outro IP recebe
  "acesso não autorizado". Use `all` para liberar todos.
- `PANEL_PORT`: porta do painel. O padrão é **48443**, com **HTTPS** e certificado autoassinado.
  Na primeira vez o navegador pede para confirmar o certificado. `PANEL_TLS=0` desliga o HTTPS (não recomendado).
- `LOCAL_NET`: rede interna (detectada automaticamente). Informe mais de uma separando por vírgula, se precisar
  (ex.: `LOCAL_NET=192.168.10.0/24,10.8.0.0/16`).

## 3. Rede e NAT (o mais importante para o áudio funcionar)

Se o servidor tem IP privado atrás de um roteador ou firewall (o mais comum no Proxmox), encaminhe para o IP do container:

| Porta | Protocolo | Uso |
|---|---|---|
| 5060 | UDP e TCP | SIP (ramais e operadoras) |
| 10000–20000 | UDP | Áudio (RTP) |
| 48443 | TCP | Painel HTTPS (somente dos IPs autorizados) |

O `EXTERNAL_IP` precisa ser o IP público desse encaminhamento. Se ele estiver errado, a ligação completa mas fica
**sem áudio** ou com áudio de um lado só.

Se a operadora (tronco SIP) entrega por uma rede privada ou VPN, inclua essa rede em `LOCAL_NET`.

### Firewall do Proxmox

O arquivo [`install/proxmox-firewall.fw`](../install/proxmox-firewall.fw) traz as regras prontas:
- painel (48443) e SSH (22) liberados **somente** para o IP autorizado;
- SIP (5060) e áudio (10000–20000) abertos;
- todo o resto bloqueado.

No **host Proxmox**, troque `<ID>` pelo número do container (ex.: 105):

```bash
cp install/proxmox-firewall.fw /etc/pve/firewall/<ID>.fw
```

Ou cadastre as mesmas regras em **<container> → Firewall → Add**. As regras só valem com o firewall ligado em três
níveis: **Datacenter → Firewall → Options → Firewall: Yes**, **<container> → Firewall → Options → Firewall: Yes** e
`Firewall: Yes` na placa de rede (net0).

> Antes de ligar o firewall no **Datacenter**, confirme que o acesso à interface do Proxmox (porta 8006) e ao SSH
> do host continua liberado para a sua rede. Caso contrário, você pode perder o acesso ao próprio Proxmox.

Mesmo sem o firewall do Proxmox, o painel já recusa IPs fora de `PANEL_ALLOWED_IPS`.

Para trocar depois os IPs autorizados ou a porta, rode o instalador de novo:

```bash
cd /root/PABXPROV && PANEL_ALLOWED_IPS=190.111.108.146,OUTRO_IP bash install/install.sh
```

O instalador também ativa o **fail2ban**, que bloqueia por 1 hora quem errar a senha SIP 5 vezes.

## 4. Operação do dia a dia

```bash
systemctl status asterisk pabx-api postgresql
```

```bash
journalctl -u pabx-api -f
```

```bash
asterisk -rvvv
```

Para **atualizar** o sistema, baixe a versão nova e rode o instalador de novo. Senhas, banco, gravações e áudios são mantidos:

```bash
cd /root/PABXPROV && git pull && bash install/install.sh
```

Para alterar o IP externo ou outras opções, edite `/etc/pabx/pabx.env` e rode o instalador de novo.

## 5. Backup e alta disponibilidade no cluster

- **Backup**: use o backup do Proxmox (vzdump) do container/VM inteiro, agendado em **Datacenter → Backup**.
  Ele cobre o banco, as gravações, os áudios e a configuração.
  Para um backup só do banco:

```bash
runuser -u postgres -- pg_dump pabx | gzip > /root/pabx-$(date +%F).sql.gz
```

- **HA**: com storage compartilhado (Ceph/NFS) ou replicação ZFS, adicione o CT/VM em **Datacenter → HA**.
  Se um nó cair, o PABX sobe em outro nó com o mesmo IP, e os telefones e troncos se registram de novo sozinhos.

## 6. Dicas para LXC

- Funciona em container **não privilegiado**. O aviso do Asterisk sobre prioridade de tempo real
  (`Unable to set high priority`) é normal no LXC e não afeta as ligações.
- Recomenda-se o **fail2ban** contra ataques SIP. Ele lê o `/var/log/asterisk/messages.log`, onde o log de segurança já está habilitado:

```bash
apt install -y fail2ban
```
