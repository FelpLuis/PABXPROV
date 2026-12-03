from app.asterisk.service import store_cdr

from .conftest import TMP, login


def test_login_and_me(client, root):
    r = client.get("/api/auth/me", headers=root)
    assert r.json()["role"] == "superadmin"
    assert client.post("/api/auth/login", data={"username": "root@test.local", "password": "x"}).status_code == 401


def test_tenant_isolation_and_limits(client, root, admin, tenant):
    # admin da empresa não precisa informar tenant_id
    r = client.post("/api/extensions", json={"number": "1001", "name": "Recepção"}, headers=admin)
    assert r.status_code == 201, r.text
    ext = r.json()
    assert ext["sip_username"] == "acme_1001" and len(ext["secret"]) == 16

    # número duplicado
    assert client.post("/api/extensions", json={"number": "1001", "name": "X"}, headers=admin).status_code == 409

    # lote respeita limite do plano (5)
    assert client.post("/api/extensions/bulk?start=2000&count=10", headers=admin).status_code == 403
    assert client.post("/api/extensions/bulk?start=2000&count=4", headers=admin).status_code == 201
    assert client.post("/api/extensions", json={"number": "3000", "name": "X"}, headers=admin).status_code == 403

    # outra empresa não enxerga os ramais da Acme
    r = client.post(
        "/api/tenants",
        json={"name": "Beta", "slug": "beta", "admin_email": "a@beta.com", "admin_password": "beta1234"},
        headers=root,
    )
    beta = login(client, "a@beta.com", "beta1234")
    assert client.get("/api/extensions", headers=beta).json() == []
    assert client.delete(f"/api/extensions/{ext['id']}", headers=beta).status_code == 404

    # admin não pode criar empresas
    assert client.post("/api/tenants", json={"name": "X", "slug": "xx"}, headers=admin).status_code == 403
    # superadmin precisa de tenant_id
    assert client.get("/api/extensions", headers=root).status_code == 400
    assert len(client.get(f"/api/extensions?tenant_id={tenant['id']}", headers=root).json()) == 5


def test_full_pbx_config_generation(client, admin):
    e1 = client.post("/api/extensions", json={"number": "1001", "name": "Ana"}, headers=admin).json()
    e2 = client.post("/api/extensions", json={"number": "1002", "name": "Bruno"}, headers=admin).json()
    trunk = client.post(
        "/api/trunks",
        json={"name": "Operadora", "host": "sip.operadora.com.br", "username": "1133334444", "secret": "s3nha",
              "dial_prefix": "0", "callerid": "1133334444", "default_dest_type": "queue", "default_dest_value": "600"},
        headers=admin,
    )
    assert trunk.status_code == 201, trunk.text
    trunk = trunk.json()
    q = client.post(
        "/api/queues",
        json={"number": "600", "name": "Atendimento", "member_extension_ids": [e1["id"], e2["id"]]},
        headers=admin,
    )
    assert q.status_code == 201, q.text
    # número de fila já usado
    assert client.post("/api/ivrs", json={"number": "600", "name": "x"}, headers=admin).status_code == 409
    ivr = client.post(
        "/api/ivrs",
        json={"number": "700", "name": "Principal", "options": [
            {"digit": "1", "dest_type": "queue", "dest_value": "600"},
            {"digit": "2", "dest_type": "extension", "dest_value": "1002"}],
            "timeout_dest_type": "extension", "timeout_dest_value": "1001"},
        headers=admin,
    )
    assert ivr.status_code == 201, ivr.text
    r = client.post(
        "/api/inbound-routes",
        json={"name": "Principal", "did": "1133334444", "dest_type": "ivr", "dest_value": "700",
              "business_hours": {"days": [1, 2, 3, 4, 5], "start": "08:00", "end": "18:00"},
              "closed_dest_type": "hangup"},
        headers=admin,
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/outbound-routes",
        json={"name": "Brasil", "patterns": ["_0XXXXXXXXX.", "_XXXXXXXXXX."], "strip_digits": 0, "trunk_ids": [trunk["id"]]},
        headers=admin,
    )
    assert r.status_code == 201, r.text
    # tronco de outra empresa é rejeitado
    assert client.post("/api/outbound-routes", json={"name": "x", "patterns": ["_X."], "trunk_ids": [999]},
                       headers=admin).status_code == 422

    conf = TMP / "conf"
    pjsip = (conf / "pjsip_pabx.conf").read_text()
    dialplan = (conf / "extensions_pabx.conf").read_text()
    queues = (conf / "queues_pabx.conf").read_text()

    assert "[acme_1001]" in pjsip and "context=from-ext-acme" in pjsip
    assert f"[trunk_acme_{trunk['id']}]" in pjsip and "type=registration" in pjsip
    assert "client_uri=sip:1133334444@sip.operadora.com.br:5060" in pjsip
    assert "[t-acme]" in dialplan and "exten => 1001,1" in dialplan
    assert "Queue(acme-600,tT,,,300)" in dialplan
    assert "[ivr-acme-700]" in dialplan and "exten => 1,1,Goto(t-acme,600,1)" in dialplan
    assert "GotoIfTime(08:00-18:00,mon&tue&wed&thu&fri,*,*?open)" in dialplan
    assert f"Gosub(sub-outbound,s,1(trunk_acme_{trunk['id']},0${{OUTNUM}},1133334444,30))" in dialplan
    assert f"[in-acme-{trunk['id']}]" in dialplan and "exten => +1133334444,1" in dialplan
    assert "[acme-600]" in queues and "member => Local/1001@ring-acme/n,0,1001 Ana,hint:1001@ring-acme" in queues


def test_injection_is_sanitized(client, admin):
    r = client.post("/api/extensions", json={"number": "1001", "name": "Ana\n[evil]\ntype=endpoint"}, headers=admin)
    assert r.status_code == 201
    pjsip = (TMP / "conf" / "pjsip_pabx.conf").read_text()
    assert "[evil]" not in pjsip
    assert client.post("/api/extensions", json={"number": "10;01", "name": "x"}, headers=admin).status_code == 422


def test_cdr_ingest_and_listing(client, admin, tenant):
    store_cdr({
        "AccountCode": "acme", "Source": "1001", "Destination": "11999998888", "Channel": "PJSIP/acme_1001-0000001",
        "DestinationChannel": "PJSIP/trunk_acme_1-0000002", "StartTime": "2026-12-01 10:00:00",
        "AnswerTime": "2026-12-01 10:00:05", "EndTime": "2026-12-01 10:01:05", "Duration": "65",
        "BillableSeconds": "60", "Disposition": "ANSWERED", "UniqueID": "1.1", "UserField": "acme/2026/12/01/1.1.wav",
    })
    store_cdr({
        "AccountCode": "acme", "Source": "11988887777", "Destination": "s", "Channel": "PJSIP/trunk_acme_1-0000003",
        "StartTime": "2026-12-01 11:00:00", "Duration": "10", "BillableSeconds": "0", "Disposition": "NO ANSWER",
        "UniqueID": "1.2", "CampaignId": "", "ContactId": "",
    })
    r = client.get("/api/calls", headers=admin).json()
    assert r["total"] == 2
    dirs = {c["uniqueid"]: c["direction"] for c in r["items"]}
    assert dirs == {"1.1": "outbound", "1.2": "inbound"}
    r = client.get("/api/calls?direction=outbound&start_date=2026-12-01&end_date=2026-12-01", headers=admin).json()
    assert r["total"] == 1
    csv = client.get("/api/calls/export.csv", headers=admin)
    assert csv.status_code == 200 and "11999998888" in csv.text

    # gravação
    rec_id = next(c["id"] for c in r["items"])
    path = TMP / "rec" / "acme/2026/12/01/1.1.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF....WAVE")
    token = admin["Authorization"].split()[1]
    assert client.get(f"/api/calls/{rec_id}/recording?token={token}").status_code == 200
    assert client.get(f"/api/calls/{rec_id}/recording?token=bad").status_code == 401


def test_reseller_summary(client, root, tenant):
    r = client.get("/api/reseller/summary", headers=root)
    assert r.status_code == 200
    assert r.json()["total_tenants"] == 1


def test_branding(client, root, admin):
    b = client.get("/api/branding").json()  # público
    assert b["company_name"] == "UPDOWN Telecom" and b["primary_color"] == "#2100cf"
    assert b["logo"] == "/static/brand/logo.png" and b["favicon"] == "/static/brand/favicon.png"  # pacote oficial
    payload = {**{k: b[k] for k in ("company_name", "product_name", "tagline", "support_phone", "support_email", "website")},
               "primary_color": "#ff0000", "accent_color": "#00ff00", "sidebar_color": "#000000"}
    assert client.put("/api/branding", json=payload, headers=admin).status_code == 403
    assert client.put("/api/branding", json={**payload, "primary_color": "red"}, headers=root).status_code == 422
    assert client.put("/api/branding", json=payload, headers=root).json()["primary_color"] == "#ff0000"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
    r = client.post("/api/branding/logo", files={"file": ("logo.svg", svg, "image/svg+xml")}, headers=root)
    assert r.status_code == 200 and r.json()["logo"].startswith("data:image/svg+xml;base64,")
    r = client.post("/api/branding/logo", files={"file": ("x.txt", b"x", "text/plain")}, headers=root)
    assert r.status_code == 422
    assert client.get("/api/branding").json()["primary_color"] == "#ff0000"


def test_branding_favicon_and_bundled_assets(client, root, tmp_path, monkeypatch):
    from app.routers import branding

    ico = b"\x89PNG\r\n\x1a\nfake"
    r = client.post("/api/branding/logo?variant=icon", files={"file": ("f.png", ico, "image/png")}, headers=root)
    assert r.status_code == 200 and r.json()["favicon"].startswith("data:image/png;base64,")
    assert client.post("/api/branding/logo?variant=xx", files={"file": ("f.png", ico, "image/png")}, headers=root).status_code == 422
    # removido o envio, volta ao favicon oficial embutido
    assert client.delete("/api/branding/logo?variant=icon", headers=root).json()["favicon"] == "/static/brand/favicon.png"

    # arquivos oficiais embutidos em frontend/brand/
    monkeypatch.setattr(branding, "BRAND_DIR", tmp_path)
    (tmp_path / "logo-dark.svg").write_text("<svg/>")
    (tmp_path / "favicon.png").write_bytes(ico)
    b = client.get("/api/branding").json()
    assert b["logo_dark"] == "/static/brand/logo-dark.svg" and b["favicon"] == "/static/brand/favicon.png"
    assert b["logo"] is None
    # o que for enviado pelo painel tem prioridade
    client.post("/api/branding/logo?variant=dark", files={"file": ("l.svg", b"<svg/>", "image/svg+xml")}, headers=root)
    assert client.get("/api/branding").json()["logo_dark"].startswith("data:")


def test_panel_ip_allowlist(monkeypatch):
    import ipaddress

    from fastapi.testclient import TestClient

    from app import main, security

    monkeypatch.setattr(security, "ALLOWED_NETWORKS", [ipaddress.ip_network("190.111.108.146/32")])
    allowed = TestClient(main.app, client=("190.111.108.146", 50000))
    blocked = TestClient(main.app, client=("203.0.113.9", 50000))
    local = TestClient(main.app, client=("127.0.0.1", 50000))
    assert allowed.get("/api/health").status_code == 200
    assert blocked.get("/api/health").status_code == 403
    assert blocked.get("/").status_code == 403
    assert local.get("/api/health").status_code == 200


def test_intercom_virtual_trunk(client, admin):
    from .conftest import TMP

    client.post("/api/extensions", json={"number": "1001", "name": "Portaria"}, headers=admin)
    # número já usado por ramal
    assert client.post("/api/intercoms", json={"number": "1001", "name": "x"}, headers=admin).status_code == 409
    # modo IP exige IP
    assert client.post("/api/intercoms", json={"number": "9001", "name": "x", "auth_mode": "ip"}, headers=admin).status_code == 422
    r = client.post("/api/intercoms", json={"number": "9000", "name": "Portão Social", "door_code": "*1",
                                            "dest_type": "extension", "dest_value": "1001"}, headers=admin)
    assert r.status_code == 201, r.text
    assert len(r.json()["secret"]) == 16
    sip_user = r.json()["sip_user"]
    assert sip_user.isdigit() and sip_user == str(80000 + r.json()["id"])  # porteiro Intelbras só aceita números
    r = client.post("/api/intercoms", json={"number": "9001", "name": "Garagem", "auth_mode": "ip",
                                            "ip_address": "192.168.0.50", "video": False, "dtmf_mode": "info"}, headers=admin)
    assert r.status_code == 201, r.text

    pjsip = (TMP / "conf" / "pjsip_pabx.conf").read_text()
    dp = (TMP / "conf" / "extensions_pabx.conf").read_text()
    assert "context=from-intercom-acme" in pjsip and "allow=alaw,ulaw,h264" in pjsip
    assert "set_var=PABX_ALLOW_EXTERNAL=0" in pjsip  # não usa as operadoras
    assert "match=192.168.0.50" in pjsip and "dtmf_mode=info" in pjsip
    reg = pjsip.split(f"[{sip_user}]")  # porteiro com registro: endpoint/aor/auth com o nome do usuário numérico
    assert "context=from-intercom-acme" in reg[1] and f"aors={sip_user}" in reg[1] and f"username={sip_user}" in "".join(reg[1:4])
    assert "[from-intercom-acme]" in dp and "exten => _[*0-9].,1,Set(__PABX_TENANT=acme)" in dp
    assert "Goto(ic-default-acme-${PABX_IC},s,1)" in dp
    assert "[ic-default-acme-9000]\nexten => s,1,Goto(t-acme,1001,1)" in dp
    assert "exten => 9000,1,NoOp(Interfone 9000)" in dp and f"Gosub(sub-ext,s,1({sip_user},30))" in dp


def test_device_state_normalization():
    from app.routers.calls import device_state

    assert [device_state(x) for x in ("Not in use", "In use", "Unavailable", "Ring+Inuse", "Ringing", "On Hold", None)] == \
        ["NOT_INUSE", "INUSE", "UNAVAILABLE", "RINGINUSE", "RINGING", "ONHOLD", ""]


def test_webphone(client, admin, tenant):
    from .conftest import TMP

    ext = client.post("/api/extensions", json={"number": "1001", "name": "Ana"}, headers=admin).json()
    client.post("/api/intercoms", json={"number": "9000", "name": "Portão", "door_code": "*1"}, headers=admin)
    # sem ramal vinculado ao usuário
    assert client.get("/api/webphone/config", headers=admin).status_code == 404
    me = client.get("/api/auth/me", headers=admin).json()
    me.update(extension_id=ext["id"])
    assert client.put(f"/api/users/{me['id']}", json=me, headers=admin).status_code == 200
    cfg = client.get("/api/webphone/config", headers=admin).json()
    assert cfg["username"] == "acme_1001w" and cfg["password"] == ext["secret"]
    assert cfg["intercoms"] == [{"number": "9000", "name": "Portão", "door_code": "*1"}]

    pjsip = (TMP / "conf" / "pjsip_pabx.conf").read_text()
    dp = (TMP / "conf" / "extensions_pabx.conf").read_text()
    web = pjsip.split("[acme_1001w]")[1]
    assert "webrtc=yes" in web and "allow=opus,ulaw,alaw,vp8,h264" in web and "rtp_timeout=30" in web
    assert "Gosub(sub-ext,s,1(acme_1001,30,acme_1001w))" in dp
    assert "exten => 1001,hint,PJSIP/acme_1001&PJSIP/acme_1001w" in dp

    # túnel WebSocket exige token válido
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/webphone/ws?token=invalido") as ws:
            ws.receive_text()


def test_webphone_digits_and_history(client, admin, root):
    from app.asterisk.service import CALL_DIGITS, record_dtmf, store_cdr

    ext = client.post("/api/extensions", json={"number": "1001", "name": "Ana"}, headers=admin).json()
    me = client.get("/api/auth/me", headers=admin).json()
    me.update(extension_id=ext["id"])
    client.put(f"/api/users/{me['id']}", json=me, headers=admin)

    CALL_DIGITS.clear()
    ev = lambda ch, d, direction="Received", acct="acme": {"Channel": ch, "Digit": d, "Direction": direction, "Linkedid": "L1", "AccountCode": acct}
    record_dtmf(ev("PJSIP/trunk_acme_1-0001", "1"))        # cliente na URA
    record_dtmf(ev("PJSIP/trunk_acme_1-0001", "3"))
    record_dtmf(ev("PJSIP/trunk_acme_1-0001", "9", "Sent"))  # eco do Asterisk: ignorado
    record_dtmf(ev("Local/1001@ring-acme-0001;1", "5"))     # canal local: ignorado
    record_dtmf(ev("PJSIP/acme_1001w-0002", "#"))           # o próprio atendente: não aparece para ele
    assert client.get("/api/webphone/digits/L1", headers=admin).json() == {"digits": ["1", "3"]}
    assert client.get("/api/webphone/digits/nao-existe", headers=admin).json() == {"digits": []}

    # outra empresa não lê os dígitos
    client.post("/api/tenants", json={"name": "Beta", "slug": "beta", "admin_email": "b@b.com", "admin_password": "beta1234"}, headers=root)
    record_dtmf({**ev("PJSIP/trunk_beta_9-1", "7"), "Linkedid": "L2", "AccountCode": "beta"})
    assert client.get("/api/webphone/digits/L2", headers=admin).json() == {"digits": []}

    store_cdr({"AccountCode": "acme", "Source": "11988887777", "Destination": "1001", "CallerID": '"Cliente" <11988887777>',
               "Channel": "PJSIP/trunk_acme_1-0001", "DestinationChannel": "PJSIP/acme_1001w-0002",
               "StartTime": "2026-12-03 10:00:00", "Duration": "30", "BillableSeconds": "25", "Disposition": "ANSWERED", "UniqueID": "h1"})
    store_cdr({"AccountCode": "acme", "Source": "1001", "Destination": "011999998888", "Channel": "PJSIP/acme_1001w-0003",
               "DestinationChannel": "PJSIP/trunk_acme_1-0004", "StartTime": "2026-12-03 11:00:00", "Duration": "5",
               "BillableSeconds": "0", "Disposition": "NO ANSWER", "UniqueID": "h2"})
    store_cdr({"AccountCode": "acme", "Source": "11977776666", "Destination": "1001", "Channel": "PJSIP/trunk_acme_1-0005",
               "DestinationChannel": "Local/1001@ring-acme-0001;1", "StartTime": "2026-12-03 12:00:00", "Duration": "20",
               "BillableSeconds": "0", "Disposition": "NO ANSWER", "UniqueID": "h3"})
    store_cdr({"AccountCode": "acme", "Source": "1002", "Destination": "1003", "Channel": "PJSIP/acme_1002-1",
               "StartTime": "2026-12-03 12:30:00", "Duration": "5", "BillableSeconds": "5", "Disposition": "ANSWERED", "UniqueID": "h4"})
    h = client.get("/api/webphone/history", headers=admin).json()
    assert [(x["direction"], x["number"], x["missed"]) for x in h] == [
        ("in", "11977776666", True), ("out", "011999998888", False), ("in", "11988887777", False)]


def test_webphone_app_routes(client):
    assert "wp-fab" in client.get("/webphone").text
    m = client.get("/manifest.webmanifest")
    assert m.headers["content-type"].startswith("application/manifest+json") and m.json()["start_url"] == "/webphone"
    assert client.get("/sw.js").headers["content-type"].startswith("text/javascript")
