# Instalação no Proxmox (sem Docker)

O PABX Cloud roda nativamente em **Ubuntu 24.04**, numa VM ou em um container LXC do Proxmox.
O script `install/install.sh` instala e configura tudo: Asterisk 20, PostgreSQL, a API/painel
(serviço systemd `pabx-api`) e o discador.

> Use Ubuntu 24.04. O Debian 12 não traz o pacote do Asterisk.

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
cd /root/PABXPROV && EXTERNAL_IP=SEU_IP_PUBLICO SIP_PUBLIC_HOST=sip.seudominio.com.br ADMIN_EMAIL=seu@email.com bash install/install.sh
```

No final o script mostra o endereço do painel, o login e a **senha gerada** do administrador.
Toda a configuração fica em `/etc/pabx/pabx.env`.

- `EXTERNAL_IP`: IP público pelo qual ramais e operadoras chegam ao servidor. Se ficar vazio, o script detecta.
- `LOCAL_NET`: rede interna (detectada automaticamente). Informe mais de uma separando por vírgula, se precisar
  (ex.: `LOCAL_NET=192.168.10.0/24,10.8.0.0/16`).

## 3. Rede e NAT (o mais importante para o áudio funcionar)

Se o servidor tem IP privado atrás de um roteador ou firewall (o mais comum no Proxmox), encaminhe para o IP do container:

| Porta | Protocolo | Uso |
|---|---|---|
| 5060 | UDP e TCP | SIP (ramais e operadoras) |
| 10000–20000 | UDP | Áudio (RTP) |
| 8000 | TCP | Painel (de preferência só pela VPN, ou atrás de um proxy HTTPS) |

O `EXTERNAL_IP` precisa ser o IP público desse encaminhamento. Se ele estiver errado, a ligação completa mas fica
**sem áudio** ou com áudio de um lado só.

Se a operadora (tronco SIP) entrega por uma rede privada ou VPN, inclua essa rede em `LOCAL_NET`.

Firewall do Proxmox: se estiver ativo no container, libere as mesmas portas em **Firewall → Add**.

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
