import json
from datetime import date, datetime, timezone

import httpx

from app.db import SessionLocal
from app.dialer import engine as dialer
from app.integrations import ixc
from app.models import Campaign, CampaignContact, IxcIntegration, Tenant


def test_normalize_phone():
    assert ixc.normalize_phone("(11) 99999-8888") == "11999998888"
    assert ixc.normalize_phone("+55 11 3333-4444") == "1133334444"
    assert ixc.normalize_phone("011 99999-8888") == "11999998888"
    assert ixc.normalize_phone("99999-8888") is None  # sem DDD
    assert ixc.normalize_phone("11 89999-8888") is None  # celular sem 9
    assert ixc.normalize_phone("") is None


def test_ixc_base_url_from_browser():
    for url in ("https://ixc.x.com.br", "https://ixc.x.com.br/", "https://ixc.x.com.br/adm.php", "https://ixc.x.com.br/webservice/v1/"):
        assert ixc.IxcClient(url, "1", "t").base == "https://ixc.x.com.br/webservice/v1"


def test_in_schedule():
    c = Campaign(schedule_days=[1, 2, 3, 4, 5], schedule_start="08:00", schedule_end="18:00")
    # 2026-12-02 é quarta; 13:00 UTC = 10:00 em São Paulo
    assert dialer.in_schedule(c, datetime(2026, 12, 2, 13, 0, tzinfo=timezone.utc))
    assert not dialer.in_schedule(c, datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc))  # 19h
    assert not dialer.in_schedule(c, datetime(2026, 12, 6, 13, 0, tzinfo=timezone.utc))  # domingo


def _fake_ixc(monkeypatch, invoices, clients):
    calls = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        calls.append((request.url.path, body, request.headers.get("ixcsoft")))
        if request.url.path.endswith("/fn_areceber"):
            return httpx.Response(200, json={"page": body["page"], "total": str(len(invoices)), "registros": invoices})
        cid = body["query"]
        rows = [clients[cid]] if cid in clients else []
        return httpx.Response(200, json={"page": "1", "total": str(len(rows)), "registros": rows})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(ixc.IxcClient, "_client", lambda self: httpx.Client(headers=self.headers, transport=transport))
    return calls


def test_ixc_debtors(monkeypatch):
    invoices = [
        {"id": "1", "id_cliente": "10", "data_vencimento": "2026-10-10", "valor": "99.90", "valor_aberto": "99.90"},
        {"id": "2", "id_cliente": "10", "data_vencimento": "2026-11-10", "valor": "99.90", "valor_aberto": "50.00"},
        {"id": "3", "id_cliente": "20", "data_vencimento": "2026-11-01", "valor": "10.00"},
        {"id": "4", "id_cliente": "30", "data_vencimento": "2026-11-01", "valor": "300.00"},
    ]
    clients = {
        "10": {"id": "10", "razao": "João da Silva", "cnpj_cpf": "123", "telefone_celular": "(11) 98888-7777", "fone": "1133334444"},
        "20": {"id": "20", "razao": "Maria", "telefone_celular": "11977776666"},
        "30": {"id": "30", "razao": "Sem telefone", "telefone_celular": ""},
    }
    calls = _fake_ixc(monkeypatch, invoices, clients)
    client = ixc.IxcClient("https://ixc.exemplo.com.br/", "7", "tok")
    debtors = client.fetch_debtors(ixc.IxcFilters(min_amount=20), today=date(2026, 12, 2))
    assert [d.client_id for d in debtors] == ["10"]  # 20 abaixo do mínimo, 30 sem telefone
    d = debtors[0]
    assert d.amount_due == 149.90 and d.oldest_due_date == "2026-10-10"
    assert d.phones == ["11988887777", "1133334444"]
    path, body, header = calls[0]
    assert path == "/webservice/v1/fn_areceber" and header == "listar"
    assert body["qtype"] == "fn_areceber.status" and body["query"] == "A"
    grid = json.loads(body["grid_param"])
    assert {"TB": "fn_areceber.data_vencimento", "OP": "<=", "P": "2026-11-27"} in grid


def test_sync_campaign_and_results(client, admin, tenant, monkeypatch):
    invoices = [{"id": "1", "id_cliente": "10", "data_vencimento": "2026-10-10", "valor": "80"}]
    clients = {"10": {"id": "10", "razao": "João", "telefone_celular": "11988887777", "whatsapp": "11977776666"}}
    _fake_ixc(monkeypatch, invoices, clients)
    with SessionLocal() as db:
        db.add(IxcIntegration(tenant_id=tenant["id"], base_url="https://ixc.x", user_id="1", token="t"))
        db.commit()
    trunk = client.post("/api/trunks", json={"name": "T", "host": "sip.x.com", "registration": False}, headers=admin).json()
    camp = client.post(
        "/api/campaigns",
        json={"name": "Cobrança", "trunk_id": trunk["id"], "max_channels": 2,
              "flow": {"mode": "ivr", "options": [{"digit": "1", "action": "transfer", "dest_type": "queue", "dest_value": "600", "result": "transferred"}]}},
        headers=admin,
    )
    assert camp.status_code == 201, camp.text
    cid = camp.json()["id"]
    r = client.post(f"/api/campaigns/{cid}/sync-ixc", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["importados"] == 1

    contacts = client.get(f"/api/campaigns/{cid}/contacts", headers=admin).json()["items"]
    contact_id = contacts[0]["id"]

    # não atendeu -> reagenda e troca de telefone
    dialer.DialerEngine.record_result(contact_id, "no_answer")
    with SessionLocal() as db:
        c = db.get(CampaignContact, contact_id)
        assert c.status == "no_answer" and c.phone_index == 1 and c.next_attempt_at is not None
    # tecla 1 -> transferido (final)
    dialer.DialerEngine.record_result(contact_id, "transferred", "1")
    with SessionLocal() as db:
        c = db.get(CampaignContact, contact_id)
        assert c.status == "transferred" and c.last_dtmf == "1"

    # cliente pagou: some da lista do IXC
    _fake_ixc(monkeypatch, [], {})
    with SessionLocal() as db:
        db.get(CampaignContact, contact_id).status = "pending"
        db.commit()
    assert client.post(f"/api/campaigns/{cid}/sync-ixc", headers=admin).json()["baixados_como_pagos"] == 1

    # dialplan da campanha gerado
    from .conftest import TMP
    dp = (TMP / "conf" / "extensions_pabx.conf").read_text()
    assert f"[dialer-c{cid}]" in dp
    assert f"exten => 1,1,UserEvent(DialerResult,CampaignId: {cid},ContactId: ${{CONTACT_ID}},Result: transferred,Digit: 1)" in dp
    assert "CHANNEL(hangup_handler_push)=dialer-hangup,s,1(" in dp

    # start / pause
    assert client.post(f"/api/campaigns/{cid}/start", headers=admin).json()["status"] == "running"
    assert client.post(f"/api/campaigns/{cid}/pause", headers=admin).json()["status"] == "paused"


def test_pick_jobs_respects_limits(client, admin, tenant):
    trunk = client.post("/api/trunks", json={"name": "T", "host": "sip.x.com", "dial_prefix": "0"}, headers=admin).json()
    cid = client.post(
        "/api/campaigns",
        json={"name": "C", "trunk_id": trunk["id"], "max_channels": 2, "schedule_days": [1, 2, 3, 4, 5, 6, 7],
              "schedule_start": "00:00", "schedule_end": "23:59", "source": "manual"},
        headers=admin,
    ).json()["id"]
    for i in range(5):
        client.post(f"/api/campaigns/{cid}/contacts", json={"name": f"C{i}", "phones": [f"1199999000{i}"]}, headers=admin)
    client.post(f"/api/campaigns/{cid}/start", headers=admin)

    class FakeAmi:
        connected = True

        def on_event(self, *a):
            pass

    eng = dialer.DialerEngine(FakeAmi())
    jobs = eng._pick_jobs()
    assert len(jobs) == 2
    assert jobs[0]["number"] == "011999990000"
    assert jobs[0]["endpoint"] == f"trunk_acme_{trunk['id']}"


def test_ixc_report_csv_and_webphone_contact(client, admin, tenant, monkeypatch):
    """Relatório de boletos do IXC sobe direto no discador; o webphone mostra nome, telefone e CPF (buscado no IXC)."""
    from app.asterisk import confgen

    cli = {"id": "12172", "razao": "VALDEMIR", "cnpj_cpf": "123.456.789-00", "telefone_celular": "(13) 97425-4993"}
    calls = _fake_ixc(monkeypatch, [], {"12172": cli, "(13) 97425-4993": cli})  # busca por ID e pelo telefone com máscara
    with SessionLocal() as db:
        db.add(IxcIntegration(tenant_id=tenant["id"], base_url="https://ixc.x", user_id="1", token="t",
                              client_url="https://ixc.x/app/cliente/{id}"))
        db.commit()
    trunk = client.post("/api/trunks", json={"name": "Erasoft", "host": "pabx.erasoft.local"}, headers=admin).json()
    cid = client.post("/api/campaigns", json={"name": "Boletos", "trunk_id": trunk["id"], "source": "manual",
                                              "flow": {"mode": "queue", "queue": "810"}}, headers=admin).json()["id"]
    csv = ('ID;Tipo de cobrança;ID;Razão social/nome;Bairro;Telefone celular;Telefone comercial\n'
           '"476513";"5";"12172";"VALDEMIR";"Vila";"(13) 97425-4993";"(13) 99205-0128"\n')
    r = client.post(f"/api/campaigns/{cid}/contacts/import-csv", files={"file": ("b.csv", csv.encode())}, headers=admin)
    assert r.json() == {"importados": 1, "ignorados": 0}
    with SessionLocal() as db:
        c = db.query(CampaignContact).filter_by(campaign_id=cid).one()
        assert (c.name, c.external_id, c.phones) == ("VALDEMIR", "12172", ["13974254993", "13992050128"])
        camp = db.get(Campaign, cid)
        assert "Set(__PABX_CONTACT=${CONTACT_ID})" in confgen.campaign_dialplan(camp, db.get(Tenant, tenant["id"]), {})

    ext = client.post("/api/extensions", json={"number": "103", "name": "Luis"}, headers=admin).json()
    me = client.get("/api/auth/me", headers=admin).json()
    client.put(f"/api/users/{me['id']}", json={**me, "extension_id": ext["id"]}, headers=admin)
    assert client.get(f"/api/webphone/contact/{c.id}", headers=admin).json() == {
        "id": "12172", "name": "VALDEMIR", "document": "123.456.789-00", "phone": "13974254993",
        "url": "https://ixc.x/app/cliente/12172"}
    assert client.get("/api/webphone/contact/999999", headers=admin).json() == {}
    # ligação de fora sem ser do discador: acha o cliente pelo número (o IXC guarda com máscara)
    calls.clear()
    r = client.get("/api/webphone/client/5513974254993", headers=admin).json()
    assert r["name"] == "VALDEMIR" and r["document"] == "123.456.789-00"
    assert calls[0][1]["query"] == "(13) 97425-4993"
    # mailing para o Erasoft: sem acento/ponto/traço; números só com dígitos; CPF completado pelo IXC
    with SessionLocal() as db:
        db.add(CampaignContact(campaign_id=cid, name="José D'Ávila-Souza Jr.", external_id="12173", phones=["11988887777"], document="987.654.321-00"))
        db.commit()
    r = client.get(f"/api/campaigns/{cid}/contacts/mailing.csv", headers=admin)
    assert r.text.splitlines() == ["ID;NOME;CPF;TELEFONE1;TELEFONE2", "12172;VALDEMIR;12345678900;13974254993;13992050128",
                                   "12173;Jose D Avila Souza Jr;98765432100;11988887777;"]
    # fila do Erasoft (7014) discada pelo tronco, com o número do cliente na bina
    with SessionLocal() as db:
        camp = db.get(Campaign, cid)
        camp.flow = {"mode": "trunk_queue", "queue": "7014"}
        db.commit()
        dp = confgen.campaign_dialplan(camp, db.get(Tenant, tenant["id"]), {})
    assert f"Dial(PJSIP/7014@trunk_{tenant['slug']}_{trunk['id']},300)" in dp and "Set(CALLERID(num)=${CONTACT_PHONE})" in dp
    # volta pelo Erasoft para o webphone: reconhece o contato discado há pouco (sem buscar telefone no IXC)
    with SessionLocal() as db:
        c2 = db.query(CampaignContact).filter_by(external_id="12173").one()
        c2.last_call_at = datetime.now(timezone.utc)
        db.commit()
    calls.clear()
    assert client.get("/api/webphone/client/011988887777", headers=admin).json() == {
        "id": "12173", "name": "José D'Ávila-Souza Jr.", "document": "987.654.321-00", "phone": "11988887777",
        "url": "https://ixc.x/app/cliente/12173"}
    assert calls == []
    # usuário só com PABX externo (sem ramal no painel) também vê o cliente
    me = client.get("/api/auth/me", headers=admin).json()
    client.put(f"/api/users/{me['id']}", json={**me, "extension_id": None}, headers=admin)
    assert client.get("/api/webphone/client/011988887777", headers=admin).json()["name"] == "José D'Ávila-Souza Jr."


def test_card_link_without_template(client, admin, tenant):
    """Sem modelo de link: o card abre a tela inicial do IXC (o webphone copia o ID para a busca)."""
    from app.routers.webphone import _with_url

    with SessionLocal() as db:
        db.add(IxcIntegration(tenant_id=tenant["id"], base_url="https://ixc.x.com.br/adm.php", user_id="1", token="t"))
        db.commit()
        t = db.get(Tenant, tenant["id"])
        assert _with_url({"id": "8387", "name": "X"}, t, db)["url"] == "https://ixc.x.com.br/adm.php"
        assert _with_url({}, t, db) == {}


def test_init_db_adds_new_columns(tmp_path):
    """Banco criado antes da coluna nova: a API adiciona a coluna ao subir."""
    from sqlalchemy import create_engine, inspect, text
    from app import main

    eng = create_engine(f"sqlite:///{tmp_path}/old.db")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE ixc_integrations (id INTEGER PRIMARY KEY, tenant_id INTEGER, base_url VARCHAR(200))"))
    orig = main.engine
    main.engine = eng
    try:
        main.init_db()
    finally:
        main.engine = orig
    assert "client_url" in {c["name"] for c in inspect(eng).get_columns("ixc_integrations")}
