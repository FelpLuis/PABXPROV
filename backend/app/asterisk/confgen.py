"""Gera os arquivos de configuração do Asterisk a partir do banco de dados.

Arquivos gerados (incluídos pelos .conf base em asterisk/conf):
  - pjsip_pabx.conf      ramais e troncos de todas as empresas
  - extensions_pabx.conf plano de discagem (contextos isolados por empresa)
  - queues_pabx.conf     filas de atendimento

Convenções de nomes:
  endpoint de ramal ........ {slug}_{ramal}         ex.: acme_1001
  endpoint de tronco ....... trunk_{slug}_{id}      ex.: trunk_acme_3
  contexto de origem ramal . from-ext-{slug}
  contexto interno ......... t-{slug}               (ramais, filas, URAs, rotas de saída)
  contexto de tronco ....... from-trunk-{slug}-{id} -> in-{slug}-{id} (DIDs)
  URA ...................... ivr-{slug}-{numero}
  campanha do discador ..... dialer-c{id}
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AudioFile, Campaign, Extension, InboundRoute, Intercom, Ivr, OutboundRoute, Queue, SipGateway, Tenant, Trunk, User

DEST_TYPES = ("extension", "queue", "ivr", "external", "hangup")
DAY_NAMES = {1: "mon", 2: "tue", 3: "wed", 4: "thu", 5: "fri", 6: "sat", 7: "sun"}
_SAFE = re.compile(r"[^0-9A-Za-z_+*#.\-]")
_SAFE_TEXT = re.compile(r"[^0-9A-Za-zÀ-ÿ _.\-]")


def safe(value: str | None) -> str:
    """Remove caracteres que poderiam injetar comandos no dialplan / conf."""
    return _SAFE.sub("", value or "")


def conf_value(value: str) -> str:
    """Valor livre (ex.: senha) num .conf: ';' abre comentário, então vai escapado. Quebras de linha são barradas na API."""
    return (value or "").replace("\r", "").replace("\n", "").replace(";", "\\;")


def _hhmm(value: str) -> str:
    return value if re.fullmatch(r"\d{2}:\d{2}", value or "") else "00:00"


def safe_text(value: str | None) -> str:
    return _SAFE_TEXT.sub("", value or "").strip()


def dest_app(slug: str, dest_type: str | None, dest_value: str | None) -> str:
    """Converte um destino do painel em uma aplicação de dialplan."""
    value = safe(dest_value)
    if dest_type in ("extension", "queue", "ivr", "external") and value:
        return f"Goto(t-{slug},{value},1)"
    return "Hangup()"


def audio_path(audio: AudioFile | None) -> str | None:
    if audio is None:
        return None
    return "pabx/" + audio.filename


@dataclass
class GeneratedConfig:
    pjsip: str
    extensions: str
    queues: str

    def as_files(self) -> dict[str, str]:
        return {
            "pjsip_pabx.conf": self.pjsip,
            "extensions_pabx.conf": self.extensions,
            "queues_pabx.conf": self.queues,
        }


# ---------------------------------------------------------------------------
# PJSIP
# ---------------------------------------------------------------------------
def _pjsip_extension(ext: Extension, tenant: Tenant) -> str:
    """Cada ramal tem dois endpoints com a mesma senha: aparelho/softphone ({ep}) e webphone WebRTC ({ep}w)."""
    base = f"{tenant.slug}_{safe(ext.number)}"
    name = safe_text(ext.name) or ext.number
    record = "1" if (tenant.record_calls and ext.record_calls) else "0"
    out = []
    for ep, web in ((base, False), (base + "w", True)):
        lines = [
            f"; Ramal {ext.number} - {name} ({tenant.name}){' - webphone' if web else ''}",
            f"[{ep}]",
            "type=endpoint",
            f"context=from-ext-{tenant.slug}",
            "disallow=all",
            # sem opus: o Asterisk do Ubuntu não traz codec_opus; via fila (canal Local) o navegador escolhia opus e a chamada caía
            "allow=ulaw,alaw,vp8,h264" if web else "allow=alaw,ulaw,g722,h264",
            f"auth={ep}",
            f"aors={ep}",
            f'callerid="{name}" <{safe(ext.number)}>',
            f"accountcode={tenant.slug}",
            "direct_media=no",
            "rtp_symmetric=yes",
            "force_rport=yes",
            "rewrite_contact=yes",
            "device_state_busy_at=1",
            f"set_var=PABX_TENANT={tenant.slug}",
            f"set_var=PABX_EXT={safe(ext.number)}",
            f"set_var=PABX_RECORD={record}",
            f"set_var=PABX_ALLOW_EXTERNAL={'1' if ext.allow_external else '0'}",
        ]
        if ext.callerid_external:
            lines.append(f"set_var=PABX_EXT_CID={safe(ext.callerid_external)}")
        if web:
            # aba fechada no meio da ligação não manda BYE: encerra após 30 s sem áudio (10 min em espera)
            lines += ["webrtc=yes", "dtls_auto_generate_cert=yes", "max_video_streams=1", "rtp_timeout=30", "rtp_timeout_hold=600"]
        lines += [
            "",
            f"[{ep}]",
            "type=auth",
            "auth_type=userpass",
            f"username={ep}",
            f"password={safe(ext.secret)}",
            "",
            f"[{ep}]",
            "type=aor",
            f"max_contacts={3 if web else max(1, ext.max_contacts)}",
            "remove_existing=yes",
            "qualify_frequency=60",
            "",
        ]
        out.append("\n".join(lines))
    return "\n".join(out)


def _pjsip_intercom(ic: Intercom, tenant: Tenant) -> str:
    """Porteiro IP como tronco SIP virtual: registra com usuário/senha ou é reconhecido pelo IP."""
    ep = safe(ic.endpoint(tenant.slug))  # registro: "80001" (usuário numérico); por IP: {empresa}_{número}
    by_ip = ic.auth_mode == "ip" and ic.ip_address
    aor = ep
    lines = [
        f"; Interfone {ic.number} - {safe_text(ic.name)} ({tenant.name})",
        f"[{ep}]",
        "type=endpoint",
        f"context=from-intercom-{tenant.slug}",
        "disallow=all",
        "allow=alaw,ulaw" + (",h264" if ic.video else ""),
        f"dtmf_mode={ic.dtmf_mode if ic.dtmf_mode in ('rfc4733', 'info', 'inband', 'auto') else 'rfc4733'}",
        f"aors={aor}",
        f'callerid="{safe_text(ic.name) or ic.number}" <{safe(ic.number)}>',
        f"accountcode={tenant.slug}",
        "direct_media=no",
        "rtp_symmetric=yes",
        "force_rport=yes",
        "rewrite_contact=yes",
        f"set_var=PABX_TENANT={tenant.slug}",
        "set_var=PABX_ALLOW_EXTERNAL=0",  # porteiro nunca liga para fora pelas operadoras
        "set_var=PABX_RECORD=0",
        f"set_var=PABX_IC={safe(ic.number)}",
    ]
    if not by_ip:
        lines.append(f"auth={ep}")
    lines += ["", f"[{aor}]", "type=aor", "qualify_frequency=60"]
    if by_ip:
        lines += [f"contact=sip:{safe(ic.ip_address)}:5060", "", f"[{ep}]", "type=identify", f"endpoint={ep}", f"match={safe(ic.ip_address)}"]
    else:
        lines += ["max_contacts=1", "remove_existing=yes", "", f"[{ep}]", "type=auth", "auth_type=userpass",
                  f"username={ic.sip_user}", f"password={safe(ic.secret)}"]
    return "\n".join(lines) + "\n"


def _pjsip_gateway(gw: SipGateway, tenant: Tenant) -> str:
    """Conta de outro PABX sem WebSocket: o Asterisk registra nela (gw_{id}) e o webphone fala com gw_{id}w."""
    ep, web = gw.endpoint, gw.endpoint + "w"
    host, user = safe(gw.host), safe(gw.username)
    port = gw.port or 5060
    transport = gw.transport if gw.transport in ("udp", "tcp") else "udp"
    common = [f"accountcode={tenant.slug}", "direct_media=no", "rtp_symmetric=yes", "force_rport=yes", "rewrite_contact=yes"]
    return "\n".join([
        f"; Webphone de {user}@{host} via servidor ({tenant.name})",
        f"[{ep}]", "type=endpoint", f"transport=transport-{transport}", f"context=gw-in-{gw.id}", "disallow=all", "allow=alaw,ulaw",
        "dtmf_mode=rfc4733", f"outbound_auth={ep}", f"aors={ep}", f"from_user={user}", f"from_domain={host}", *common, "",
        f"[{ep}]", "type=aor", f"contact=sip:{host}:{port}", "",
        f"[{ep}]", "type=auth", "auth_type=userpass", f"username={safe(gw.auth_username or gw.username)}", f"password={conf_value(gw.password)}", "",
        f"[{ep}]", "type=registration", f"transport=transport-{transport}", f"outbound_auth={ep}", f"server_uri=sip:{host}:{port}",
        f"client_uri=sip:{user}@{host}:{port}", f"contact_user={user}", "retry_interval=30", "forbidden_retry_interval=300",
        # nunca desiste: o padrão para após 10 falhas / 1ª recusa e o PABX externo ficaria offline até reiniciar
        "fatal_retry_interval=300", "max_retries=1000000", "auth_rejection_permanent=no", "expiration=300", "line=yes", f"endpoint={ep}", "",
        f"[{web}]", "type=endpoint", f"context=gw-out-{gw.id}", "disallow=all", "allow=ulaw,alaw,vp8,h264", "max_video_streams=1", f"auth={web}", f"aors={web}",
        "dtmf_mode=rfc4733", f"callerid={user}", *common,  # relatório mostra a conta (ex.: 206), não "gw_1w"
        "webrtc=yes", "dtls_auto_generate_cert=yes", "rtp_timeout=30", "rtp_timeout_hold=600", "",
        f"[{web}]", "type=auth", "auth_type=userpass", f"username={web}", f"password={safe(gw.secret)}", "",
        f"[{web}]", "type=aor", "max_contacts=3", "remove_existing=yes", "qualify_frequency=60", "",
    ])


def _gateway_dialplan(gw: SipGateway, slug: str, intercoms: list[Intercom], record: bool = False) -> str:
    """Tudo que o webphone disca vai para o PABX externo (menos os porteiros UPDOWN); o que chega da conta toca no webphone."""
    any_num = "_[*#+0-9a-zA-Z]!"
    rec = 1 if record else 0
    return "\n".join([
        f"[gw-out-{gw.id}]",
        *[f"exten => {safe(ic.number)},1,Goto(t-{slug},{safe(ic.number)},1)" for ic in intercoms],
        # códigos de monitoria do UPDOWN (*5/*6/*7 + ramal); o resto segue para o PABX externo
        "exten => _*[567]X.,1,GotoIf(${DIALPLAN_EXISTS(t-%s,${EXTEN},1)}?t-%s,${EXTEN},1)" % (slug, slug),
        f" same => n,Dial(PJSIP/${{EXTEN}}@{gw.endpoint},120)",
        " same => n,Hangup()",
        # transferência (REFER do webphone) de ligação que está no PABX externo: pede a ele que transfira, como o MicroSIP faz
        f'exten => {any_num},1,GotoIf($["${{CUT(CHANNEL(name),-,1)}}" = "PJSIP/{gw.endpoint}"]?xfer)',
        f" same => n,Gosub(sub-record-if,s,1({slug},{rec}))",  # ligações pelo PABX externo também gravam
        f" same => n,Dial(PJSIP/${{EXTEN}}@{gw.endpoint},120)",
        " same => n,Hangup()",
        f" same => n(xfer),Transfer(PJSIP/sip:${{EXTEN}}@{safe(gw.host)}:{gw.port or 5060})",
        ' same => n,GotoIf($["${TRANSFERSTATUS}" = "SUCCESS"]?done)',
        f" same => n,Dial(PJSIP/${{EXTEN}}@{gw.endpoint},120)",  # o PABX externo recusou: liga pelo servidor
        " same => n(done),Hangup()",
        "exten => h,1,NoOp()",  # o padrão acima pega letras: sem isto, desligar discava "h" no PABX externo
        "",
        f"[gw-in-{gw.id}]",
        f"exten => {any_num},1,Set(__PABX_EXT=1)",  # vem de fora: o "não perturbe" do webphone vale
        " same => n,Set(__PABX_GW=1)",  # webphone transfere pelos códigos do PABX externo
        f" same => n,Gosub(sub-record-if,s,1({slug},{rec}))",
        f" same => n,Gosub(sub-ext,s,1({gw.endpoint}w,60))",
        " same => n,Hangup()",
        "exten => h,1,NoOp()",
        "",
    ])


def _pjsip_trunk(trunk: Trunk, tenant: Tenant) -> str:
    ep = f"trunk_{tenant.slug}_{trunk.id}"
    host = safe(trunk.host)
    port = trunk.port or 5060
    transport = trunk.transport if trunk.transport in ("udp", "tcp", "tls") else "udp"
    has_auth = bool(trunk.secret)
    codecs = ",".join(safe(c) for c in (trunk.codecs or "alaw,ulaw").split(",") if c.strip())
    lines = [
        f"; Tronco {safe_text(trunk.name)} ({tenant.name})",
        f"[{ep}]",
        "type=endpoint",
        f"transport=transport-{transport}",
        f"context=from-trunk-{tenant.slug}-{trunk.id}",
        "disallow=all",
        f"allow={codecs}",
        f"aors={ep}",
        f"accountcode={tenant.slug}",
        "direct_media=no",
        "rtp_symmetric=yes",
        "force_rport=yes",
        "rewrite_contact=yes",
        "send_rpid=yes",
        "trust_id_inbound=yes",
        f"set_var=PABX_TENANT={tenant.slug}",
    ]
    if has_auth:
        lines.append(f"outbound_auth={ep}")
    if trunk.from_user:
        lines.append(f"from_user={safe(trunk.from_user)}")
    if trunk.from_domain:
        lines.append(f"from_domain={safe(trunk.from_domain)}")
    lines += [
        "",
        f"[{ep}]",
        "type=aor",
        f"contact=sip:{host}:{port}",
        "qualify_frequency=60",
        "",
    ]
    if has_auth:
        lines += [
            f"[{ep}]",
            "type=auth",
            "auth_type=userpass",
            f"username={safe(trunk.auth_username or trunk.username)}",
            f"password={safe(trunk.secret)}",
            "",
        ]
    if trunk.registration and trunk.username:
        lines += [
            f"[{ep}]",
            "type=registration",
            f"transport=transport-{transport}",
            f"outbound_auth={ep}",
            f"server_uri=sip:{host}:{port}",
            f"client_uri=sip:{safe(trunk.username)}@{host}:{port}",
            "retry_interval=60",
            "forbidden_retry_interval=600",
            "fatal_retry_interval=600",
            "max_retries=1000000",
            "auth_rejection_permanent=no",
            "expiration=3600",
            "line=yes",
            f"endpoint={ep}",
            "",
        ]
    matches = [host] + [safe(ip) for ip in (trunk.match_ips or "").split(",") if ip.strip()]
    lines += [
        f"[{ep}]",
        "type=identify",
        f"endpoint={ep}",
        f"match={','.join(dict.fromkeys(matches))}",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Dialplan
# ---------------------------------------------------------------------------
def _tenant_dialplan(
    tenant: Tenant,
    extensions: list[Extension],
    trunks: list[Trunk],
    inbound: list[InboundRoute],
    outbound: list[OutboundRoute],
    queues: list[Queue],
    ivrs: list[Ivr],
    audios: dict[int, AudioFile],
    intercoms: list[Intercom] = (),
    gw_by_ext: dict[int, SipGateway] | None = None,
    spy_eps: list[str] = (),
    gw_all: list[SipGateway] = (),
) -> str:
    slug = tenant.slug
    gw_by_ext = gw_by_ext or {}
    out: list[str] = [f";;; ===== Empresa: {safe_text(tenant.name)} ({slug}) ====="]

    # Entrada de chamadas originadas pelos ramais
    out += [
        f"[from-ext-{slug}]",
        f"exten => _[*0-9+].,1,Set(__PABX_TENANT={slug})",
        f" same => n,Gosub(sub-tenant-limit,s,1({slug},{tenant.max_channels}))",
        f' same => n,GosubIf($["${{PABX_RECORD}}"="1"]?sub-record,s,1({slug}))',
        f" same => n,Goto(t-{slug},${{EXTEN}},1)",
        "",
        f"[t-{slug}]",
        "exten => *43,1,Answer()",
        " same => n,Playback(demo-echotest)",
        " same => n,Echo()",
        " same => n,Hangup()",
    ]
    # monitoria por código (aparelho/webphone do supervisor): *5 escuta, *6 sussurra, *7 entra + ramal
    if spy_eps:
        allowed = ":" + ":".join(spy_eps) + ":"
        for ext in extensions:
            num = safe(ext.number)
            gw = gw_by_ext.get(ext.id)
            # lista exata de canais do ramal: "1001" não pega "10010"
            targets = f"PJSIP/{slug}_{num}:PJSIP/{slug}_{num}w" + (f":PJSIP/{gw.endpoint}w" if gw else "")
            for code, opts in (("*5", "qES"), ("*6", "qESw"), ("*7", "qESB")):
                out.append(f"exten => {code}{num},1,Gosub(sub-spy,s,1({allowed},{targets},{opts}))")
        # quem usa o webphone no modo outro PABX também responde pelo número de lá (ex.: *5201)
        ext_nums = {e.number for e in extensions}
        for gw in gw_all:
            num = safe(gw.username)
            if num.isdigit() and num not in ext_nums:
                for code, opts in (("*5", "qES"), ("*6", "qESw"), ("*7", "qESB")):
                    out.append(f"exten => {code}{num},1,Gosub(sub-spy,s,1({allowed},PJSIP/{gw.endpoint}w,{opts}))")

    trunk_by_id = {t.id: t for t in trunks}
    ring = [f"[ring-{slug}]"]  # usado pelas filas: aparelho e webphone do ramal ao mesmo tempo

    # ramais podem chamar o porteiro (atender / ver a câmera)
    for ic in intercoms:
        num = safe(ic.number)
        out += [f"exten => {num},1,NoOp(Interfone {num})", f" same => n,Gosub(sub-ext,s,1({safe(ic.endpoint(slug))},30))", " same => n,Hangup()"]

    for ext in extensions:
        num = safe(ext.number)
        ep = f"{slug}_{num}"
        gw = gw_by_ext.get(ext.id)
        web = f"{ep}w,{gw.endpoint}w" if gw else f"{ep}w"  # usuário no modo "outro PABX" continua recebendo o ramal
        out += [
            f"exten => {num},1,NoOp(Ramal {num})",
            f" same => n,Gosub(sub-record-if,s,1({slug},{1 if (tenant.record_calls and ext.record_calls) else 0}))",
            f" same => n,Gosub(sub-ext,s,1({ep},{ext.ring_timeout},{web}))",
            ' same => n,GotoIf($["${GOSUB_RETVAL}"="ANSWER"]?end)',
            f" same => n,{dest_app(slug, ext.noanswer_dest_type, ext.noanswer_dest_value) if ext.noanswer_dest_type else 'Hangup()'}",
            " same => n(end),Hangup()",
        ]
        hint = f"PJSIP/{ep}&PJSIP/{ep}w" + (f"&PJSIP/{gw.endpoint}w" if gw else "")
        ring += [f"exten => {num},hint,{hint}", f"exten => {num},1,Gosub(sub-ext,s,1({ep},600,{web}))", " same => n,Hangup()"]

    for q in queues:
        num = safe(q.number)
        out += [f"exten => {num},1,NoOp(Fila {safe_text(q.name)})", " same => n,Answer()"]
        announce = audio_path(audios.get(q.announce_audio_id)) if q.announce_audio_id else None
        if announce:
            out.append(f" same => n,Playback({announce})")
        out += [
            f" same => n,Queue({slug}-{num},tT,,,{q.max_wait})",
            f" same => n,{dest_app(slug, q.failover_dest_type, q.failover_dest_value) if q.failover_dest_type else 'Hangup()'}",
        ]

    for ivr in ivrs:
        out.append(f"exten => {safe(ivr.number)},1,Goto(ivr-{slug}-{safe(ivr.number)},s,1)")

    # Rotas de saída (padrões). Ramais/filas/URAs exatos têm prioridade sobre padrões.
    for route in sorted(outbound, key=lambda r: r.priority):
        route_trunks = [trunk_by_id[i] for i in route.trunk_ids if i in trunk_by_id and trunk_by_id[i].active]
        if not route_trunks:
            continue
        for pattern in route.patterns:
            pat = safe(pattern)
            if not pat:
                continue
            if not pat.startswith("_"):
                pat = "_" + pat
            out += [
                f"exten => {pat},1,NoOp(Rota de saída {safe_text(route.name)})",
                f" same => n,Set(OUTNUM={safe(route.prepend)}${{EXTEN:{max(0, route.strip_digits)}}})",
            ]
            for t in route_trunks:
                cid = safe(t.callerid)
                prefix = safe(t.dial_prefix)
                out += [
                    f" same => n,Gosub(sub-outbound,s,1(trunk_{slug}_{t.id},{prefix}${{OUTNUM}},{cid},{t.max_channels}))",
                    ' same => n,GotoIf($["${GOSUB_RETVAL}"="ANSWER" | "${GOSUB_RETVAL}"="BUSY"]?done)',
                ]
            out += [" same => n,Playback(all-circuits-busy-now)", " same => n(done),Hangup()"]

    out += ["exten => i,1,Playback(pbx-invalid)", " same => n,Hangup()", ""]
    out += ring + [""]

    # URAs
    for ivr in ivrs:
        num = safe(ivr.number)
        audio = audio_path(audios.get(ivr.audio_id)) if ivr.audio_id else None
        tries = max(1, ivr.max_retries + 1)
        timeout_dest = dest_app(slug, ivr.timeout_dest_type, ivr.timeout_dest_value)
        out += [
            f"[ivr-{slug}-{num}]",
            "exten => s,1,Answer()",
            " same => n,Set(TRIES=0)",
            " same => n(menu),Set(TRIES=$[${TRIES}+1])",
            f" same => n,Background({audio or 'silence/1'})",
            f" same => n,WaitExten({max(1, ivr.timeout)})",
        ]
        for opt in ivr.options or []:
            digit = safe(str(opt.get("digit", "")))[:2]
            if digit:
                out.append(f"exten => {digit},1,{dest_app(slug, opt.get('dest_type'), opt.get('dest_value'))}")
        out += [
            f"exten => t,1,GotoIf($[${{TRIES}} < {tries}]?s,menu)",
            f" same => n,{timeout_dest}",
            "exten => i,1,Playback(option-is-invalid)",
            f" same => n,GotoIf($[${{TRIES}} < {tries}]?s,menu)",
            f" same => n,{timeout_dest}",
            "",
        ]

    # Entrada pelos troncos
    for t in trunks:
        rec = 1 if tenant.record_calls else 0
        prologue = f"Gosub(sub-trunk-in,s,1({slug},{tenant.max_channels},{rec}))"
        out += [
            f"[from-trunk-{slug}-{t.id}]",
            f"exten => _[+0-9a-zA-Z].,1,{prologue}",
            f" same => n,Goto(in-{slug}-{t.id},${{EXTEN}},1)",
            f"exten => s,1,{prologue}",
            f" same => n,Goto(in-{slug}-{t.id},s,1)",
            "",
            f"[in-{slug}-{t.id}]",
        ]
        seen: set[str] = set()
        for r in inbound:
            if r.trunk_id not in (None, t.id) or not r.active:
                continue
            did = safe(r.did)
            if not did:
                continue
            variants = [did]
            if did.startswith("+"):
                variants.append(did[1:])
            else:
                variants.append("+" + did)
            for v in variants:
                if v in seen:
                    continue
                seen.add(v)
                out.append(f"exten => {v},1,NoOp(DID {did} - {safe_text(r.name)})")
                bh = r.business_hours or {}
                if bh.get("start") and bh.get("end") and bh.get("days"):
                    days = "&".join(DAY_NAMES[d] for d in bh["days"] if d in DAY_NAMES) or "*"
                    span = f"{_hhmm(bh['start'])}-{_hhmm(bh['end'])}"
                    out += [
                        f" same => n,GotoIfTime({span},{days},*,*?open)",
                        f" same => n,{dest_app(slug, r.closed_dest_type, r.closed_dest_value)}",
                        f" same => n(open),{dest_app(slug, r.dest_type, r.dest_value)}",
                    ]
                else:
                    out.append(f" same => n,{dest_app(slug, r.dest_type, r.dest_value)}")
        default = dest_app(slug, t.default_dest_type, t.default_dest_value) if t.default_dest_type else "Hangup()"
        out += [f"exten => _[+0-9a-zA-Z].,1,{default}", f"exten => s,1,{default}", ""]

    return "\n".join(out)


def _intercom_dialplan(tenant: Tenant, intercoms: list[Intercom]) -> str:
    """Chamadas vindas dos porteiros: número interno da empresa que existe vai direto; qualquer outro
    (ex.: Hikvision disca "1", "0", o nº do apartamento ou o próprio número ao apertar o botão) cai no destino padrão."""
    slug = tenant.slug
    out = [
        f"[from-intercom-{slug}]",
        f"exten => _[*#+0-9a-zA-Z]!,1,Set(__PABX_TENANT={slug})",
        f" same => n,Gosub(sub-tenant-limit,s,1({slug},{tenant.max_channels}))",
        # o próprio número do porteiro (ex.: Hikvision com o botão chamando 9004) também vai para o destino padrão
        f' same => n,GotoIf($[${{DIALPLAN_EXISTS(t-{slug},${{EXTEN}},1)}} & "${{EXTEN}}" != "${{PABX_IC}}"]?t-{slug},${{EXTEN}},1)',
        f" same => n,Goto(ic-default-{slug}-${{PABX_IC}},s,1)",
        f"exten => s,1,Set(__PABX_TENANT={slug})",
        f" same => n,Goto(ic-default-{slug}-${{PABX_IC}},s,1)",
        "exten => h,1,NoOp()",  # o padrão acima também casaria com "h"
        "",
    ]
    for ic in intercoms:
        out += [f"[ic-default-{slug}-{safe(ic.number)}]", f"exten => s,1,{dest_app(slug, ic.dest_type, ic.dest_value)}", ""]
    return "\n".join(out)


def _queues_conf(tenant: Tenant, queues: list[Queue], ext_by_id: dict[int, Extension]) -> str:
    out: list[str] = []
    for q in queues:
        out += [
            f"[{tenant.slug}-{safe(q.number)}]",
            f"; {safe_text(q.name)}",
            f"strategy={q.strategy if q.strategy in ('ringall','leastrecent','fewestcalls','random','rrmemory','linear','wrandom') else 'rrmemory'}",
            f"timeout={q.timeout}",
            "retry=2",
            f"wrapuptime={q.wrapup_time}",
            "joinempty=yes",
            "leavewhenempty=no",
            "ringinuse=no",
            "announce-holdtime=no",
            "musicclass=default",
        ]
        for ext_id in q.member_extension_ids or []:
            ext = ext_by_id.get(ext_id)
            if ext and ext.active:
                num = safe(ext.number)
                # canal local toca aparelho + webphone; o estado (livre/ocupado) vem do hint que soma os dois
                out.append(f"member => Local/{num}@ring-{tenant.slug}/n,0,{num} {safe_text(ext.name)},hint:{num}@ring-{tenant.slug}")
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Discador: um contexto por campanha (call flow)
# ---------------------------------------------------------------------------
RESULT_CODES = ("transferred", "promise", "optout", "callback", "completed", "paid_claimed")


def campaign_dialplan(campaign: Campaign, tenant: Tenant, audios: dict[int, AudioFile]) -> str:
    """Gera o call flow da campanha. Variáveis vindas do Originate: CONTACT_ID, AMOUNT."""
    slug = tenant.slug
    cid = campaign.id
    flow = campaign.flow or {}
    ev = f"CampaignId: {cid},ContactId: ${{CONTACT_ID}}"

    def result_event(result: str, digit: str = "") -> str:
        extra = f",Digit: {digit}" if digit else ""
        return f"UserEvent(DialerResult,{ev},Result: {result}{extra})"

    def audio(aid) -> str | None:
        return audio_path(audios.get(aid)) if aid else None

    out = [
        f";;; Campanha {cid} - {safe_text(campaign.name)} ({slug})",
        f"[dialer-c{cid}]",
        f"exten => s,1,NoOp(Discador campanha {cid} contato ${{CONTACT_ID}})",
        f" same => n,Set(CHANNEL(hangup_handler_push)=dialer-hangup,s,1({cid},${{CONTACT_ID}}))",
        f" same => n,Set(__PABX_TENANT={slug})",
        f" same => n,Set(CDR(campaign_id)={cid})",
        " same => n,Set(CDR(contact_id)=${CONTACT_ID})",
        " same => n,Set(__PABX_CONTACT=${CONTACT_ID})",  # o webphone de quem atender mostra o cliente
        " same => n,Set(CHANNEL(language)=pt_BR)",
        f" same => n,UserEvent(DialerAnswered,{ev})",
    ]
    if campaign.amd_enabled:
        out += [" same => n,AMD()", ' same => n,GotoIf($["${AMDSTATUS}"="MACHINE"]?machine)']
    if tenant.record_calls:
        out.append(f" same => n,Gosub(sub-record,s,1({slug}))")

    mode = flow.get("mode", "ivr")
    if mode == "trunk_queue":
        # fila do PABX externo (ex.: Erasoft): disca a fila pelo mesmo tronco, com o número e o nome do cliente na bina
        queue = safe(str(flow.get("queue", "")))
        intro = audio(flow.get("intro_audio_id"))
        if intro:
            out.append(f" same => n,Playback({intro})")
        out += [
            f" same => n,{result_event('transferred')}",
            " same => n,Set(CALLERID(num)=${CONTACT_PHONE})",
            " same => n,Set(CALLERID(name)=${CONTACT_NAME})",
            f" same => n,Dial(PJSIP/{queue}@trunk_{slug}_{campaign.trunk_id},300)",
            " same => n,Hangup()",
        ]
    elif mode == "queue":
        queue = safe(str(flow.get("queue", "")))
        intro = audio(flow.get("intro_audio_id"))
        if intro:
            out.append(f" same => n,Playback({intro})")
        out += [f" same => n,{result_event('transferred')}", f" same => n,Goto(t-{slug},{queue},1)"]
    else:
        tries = max(1, int(flow.get("max_retries", 2)) + 1)
        out += [" same => n,Set(TRIES=0)", " same => n(menu),Set(TRIES=$[${TRIES}+1])"]
        audio_ids = flow.get("audio_ids") or []
        paths = [p for p in (audio(a) for a in audio_ids) if p]
        if flow.get("say_amount"):
            # áudio(s) de introdução, depois o valor em reais, depois o menu
            intro_paths = paths[:1]
            rest = paths[1:]
            for p in intro_paths:
                out.append(f" same => n,Playback({p})")
            out += [
                " same => n,Set(REAIS=${CUT(AMOUNT,.,1)})",
                " same => n,Set(CENTS=${CUT(AMOUNT,.,2)})",
                " same => n,SayNumber(${REAIS},f)",
                " same => n,Playback(pabx/sys/reais)",
                ' same => n,ExecIf($["${CENTS}" != "" & "${CENTS}" != "00"]?Playback(pabx/sys/e))',
                ' same => n,ExecIf($["${CENTS}" != "" & "${CENTS}" != "00"]?SayNumber(${CENTS},m))',
                ' same => n,ExecIf($["${CENTS}" != "" & "${CENTS}" != "00"]?Playback(pabx/sys/centavos))',
            ]
            paths = rest
        if paths:
            out.append(f" same => n,Background({'&'.join(paths)})")
        out.append(f" same => n,WaitExten({max(1, int(flow.get('timeout', 6)))})")
        if campaign.amd_enabled:
            machine = audio(flow.get("machine_audio_id"))
            out += [f" same => n(machine),{result_event('machine')}"]
            if machine:
                out.append(f" same => n,Playback({machine})")
            out.append(" same => n,Hangup()")

        for opt in flow.get("options") or []:
            digit = safe(str(opt.get("digit", "")))[:1]
            if not digit:
                continue
            result = opt.get("result") if opt.get("result") in RESULT_CODES else "completed"
            out.append(f"exten => {digit},1,{result_event(result, digit)}")
            if opt.get("audio_id") and audio(opt.get("audio_id")):
                out.append(f" same => n,Playback({audio(opt.get('audio_id'))})")
            action = opt.get("action", "hangup")
            if action == "transfer":
                out.append(f" same => n,{dest_app(slug, opt.get('dest_type'), opt.get('dest_value'))}")
            elif action == "repeat":
                out.append(" same => n,Goto(s,menu)")
            else:
                out.append(" same => n,Hangup()")
        out += [
            f"exten => t,1,GotoIf($[${{TRIES}} < {tries}]?s,menu)",
            f" same => n,{result_event('no_input')}",
            " same => n,Hangup()",
            "exten => i,1,Playback(option-is-invalid)",
            f" same => n,GotoIf($[${{TRIES}} < {tries}]?s,menu)",
            f" same => n,{result_event('no_input')}",
            " same => n,Hangup()",
        ]
    if mode in ("queue", "trunk_queue") and campaign.amd_enabled:
        out += [f" same => n(machine),{result_event('machine')}", " same => n,Hangup()"]
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
def generate(db: Session) -> GeneratedConfig:
    tenants = db.scalars(select(Tenant).where(Tenant.active.is_(True)).order_by(Tenant.id)).all()
    pjsip_parts = ["; ARQUIVO GERADO AUTOMATICAMENTE PELO PAINEL - NÃO EDITE", ""]
    ext_parts = ["; ARQUIVO GERADO AUTOMATICAMENTE PELO PAINEL - NÃO EDITE", ""]
    queue_parts = ["; ARQUIVO GERADO AUTOMATICAMENTE PELO PAINEL - NÃO EDITE", ""]

    for tenant in tenants:
        tid = tenant.id
        extensions = db.scalars(
            select(Extension).where(Extension.tenant_id == tid, Extension.active.is_(True)).order_by(Extension.number)
        ).all()
        trunks = db.scalars(select(Trunk).where(Trunk.tenant_id == tid, Trunk.active.is_(True)).order_by(Trunk.id)).all()
        inbound = db.scalars(select(InboundRoute).where(InboundRoute.tenant_id == tid).order_by(InboundRoute.id)).all()
        outbound = db.scalars(
            select(OutboundRoute).where(OutboundRoute.tenant_id == tid, OutboundRoute.active.is_(True))
        ).all()
        queues = db.scalars(select(Queue).where(Queue.tenant_id == tid, Queue.active.is_(True))).all()
        ivrs = db.scalars(select(Ivr).where(Ivr.tenant_id == tid, Ivr.active.is_(True))).all()
        audios = {a.id: a for a in db.scalars(select(AudioFile).where(AudioFile.tenant_id == tid)).all()}
        intercoms = db.scalars(select(Intercom).where(Intercom.tenant_id == tid, Intercom.active.is_(True))).all()
        campaigns = db.scalars(select(Campaign).where(Campaign.tenant_id == tid)).all()
        gateways = db.scalars(select(SipGateway).where(SipGateway.tenant_id == tid).order_by(SipGateway.id)).all()
        gw_by_ext = {u.extension_id: gw for gw in gateways if (u := db.get(User, gw.user_id)) and u.extension_id}
        # quem pode escutar por código: aparelho/webphone de admin e supervisor (e o webphone deles no outro PABX)
        sups = db.scalars(select(User).where(User.tenant_id == tid, User.active.is_(True), User.role.in_(("admin", "supervisor")))).all()
        ext_num = {e.id: e.number for e in extensions}
        spy_eps = [f"{tenant.slug}_{safe(ext_num[u.extension_id])}{w}" for u in sups if u.extension_id in ext_num for w in ("", "w")]
        spy_eps += [f"{gw.endpoint}w" for gw in gateways if gw.user_id in {u.id for u in sups}]

        for ext in extensions:
            pjsip_parts.append(_pjsip_extension(ext, tenant))
        for trunk in trunks:
            pjsip_parts.append(_pjsip_trunk(trunk, tenant))
        for ic in intercoms:
            pjsip_parts.append(_pjsip_intercom(ic, tenant))
        ext_parts.append(_tenant_dialplan(tenant, extensions, trunks, inbound, outbound, queues, ivrs, audios, intercoms, gw_by_ext, spy_eps, gateways))
        if intercoms:
            ext_parts.append(_intercom_dialplan(tenant, intercoms))
        for c in campaigns:
            ext_parts.append(campaign_dialplan(c, tenant, audios))
        for gw in gateways:
            pjsip_parts.append(_pjsip_gateway(gw, tenant))
            ext = next((e for e in extensions if gw_by_ext.get(e.id) is gw), None)  # grava conforme o ramal do usuário
            ext_parts.append(_gateway_dialplan(gw, tenant.slug, intercoms, tenant.record_calls and (ext.record_calls if ext else True)))
        queue_parts.append(_queues_conf(tenant, queues, {e.id: e for e in extensions}))

    return GeneratedConfig(
        pjsip="\n".join(pjsip_parts) + "\n",
        extensions="\n".join(ext_parts) + "\n",
        queues="\n".join(queue_parts) + "\n",
    )


def write_config(db: Session, conf_dir: str) -> dict[str, str]:
    """Gera e grava os arquivos de forma atômica. Retorna {arquivo: conteúdo}."""
    cfg = generate(db)
    path = Path(conf_dir)
    path.mkdir(parents=True, exist_ok=True)
    files = cfg.as_files()
    for name, content in files.items():
        tmp = path / f".{name}.tmp"
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path / name)
    return files
