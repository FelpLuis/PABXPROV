"""Integração com a API (webservice v1) do IXC Provedor.

Autenticação: HTTP Basic com base64("<id_usuario>:<token>") e header `ixcsoft: listar`
para consultas. Tabelas usadas:
  - fn_areceber : títulos a receber (status 'A' = em aberto)
  - cliente     : cadastro do cliente (nome, CPF/CNPJ, telefones)
"""
from __future__ import annotations

import base64
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx

log = logging.getLogger("pabx.ixc")

PHONE_FIELDS = ("telefone_celular", "whatsapp", "fone", "telefone_comercial")


def normalize_phone(raw: str | None) -> str | None:
    """Normaliza telefone brasileiro para DDD+número (10 ou 11 dígitos)."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("55") and len(digits) in (12, 13):
        digits = digits[2:]
    digits = digits.lstrip("0")
    if len(digits) == 11 and digits[2] != "9":
        return None
    if len(digits) not in (10, 11):
        return None
    if digits[:2] in ("00", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10"):
        return None
    return digits


def plain_text(value: str | None) -> str:
    """Sem acento, ponto, traço ou outro símbolo (mailing e bina do Erasoft)."""
    plain = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^A-Za-z0-9 ]", " ", plain).split())


@dataclass
class Debtor:
    client_id: str
    name: str
    document: str | None
    phones: list[str]
    amount_due: float = 0.0
    oldest_due_date: str | None = None
    invoices: list[dict] = field(default_factory=list)


@dataclass
class IxcFilters:
    min_days_overdue: int = 5
    max_days_overdue: int = 180
    min_amount: float = 0.0
    filial_id: str | None = None
    max_clients: int = 5000

    @classmethod
    def from_dict(cls, data: dict | None) -> IxcFilters:
        data = data or {}
        return cls(
            min_days_overdue=int(data.get("min_days_overdue", 5)),
            max_days_overdue=int(data.get("max_days_overdue", 180)),
            min_amount=float(data.get("min_amount", 0) or 0),
            filial_id=(str(data["filial_id"]) if data.get("filial_id") not in (None, "") else None),
            max_clients=int(data.get("max_clients", 5000)),
        )


class IxcClient:
    def __init__(self, base_url: str, user_id: str, token: str, verify_ssl: bool = True, timeout: float = 30):
        # aceita a URL copiada do navegador (…/adm.php, …/webservice/v1): a API fica na raiz
        base = re.sub(r"(/adm\.php|/webservice/v1)+/?$", "", base_url.strip().rstrip("/"), flags=re.I)
        self.base = base.rstrip("/") + "/webservice/v1"
        auth = base64.b64encode(f"{user_id}:{token}".encode()).decode()
        self.headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json", "ixcsoft": "listar"}
        self.verify = verify_ssl
        self.timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(headers=self.headers, verify=self.verify, timeout=self.timeout)

    def list(
        self,
        client: httpx.Client,
        table: str,
        qtype: str,
        query: str,
        oper: str = "=",
        page: int = 1,
        rp: int = 500,
        sortname: str | None = None,
        sortorder: str = "asc",
        grid: list[dict] | None = None,
    ) -> dict:
        body = {
            "qtype": qtype,
            "query": query,
            "oper": oper,
            "page": str(page),
            "rp": str(rp),
            "sortname": sortname or f"{table}.id",
            "sortorder": sortorder,
        }
        if grid:
            body["grid_param"] = json.dumps(grid)
        resp = client.post(f"{self.base}/{table}", json=body)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and data.get("type") == "error":
            raise RuntimeError(f"IXC: {data.get('message')}")
        return data

    def test_connection(self) -> dict:
        with self._client() as c:
            data = self.list(c, "cliente", "cliente.id", "0", oper=">", rp=1)
        return {"ok": True, "total_clientes": int(data.get("total", 0) or 0)}

    def fetch_open_invoices(self, filters: IxcFilters, today: date | None = None) -> list[dict]:
        today = today or date.today()
        newest = today - timedelta(days=filters.min_days_overdue)
        oldest = today - timedelta(days=filters.max_days_overdue)
        grid = [
            {"TB": "fn_areceber.data_vencimento", "OP": "<=", "P": newest.isoformat()},
            {"TB": "fn_areceber.data_vencimento", "OP": ">=", "P": oldest.isoformat()},
        ]
        if filters.filial_id:
            grid.append({"TB": "fn_areceber.filial_id", "OP": "=", "P": filters.filial_id})
        invoices: list[dict] = []
        page = 1
        with self._client() as c:
            while True:
                data = self.list(
                    c, "fn_areceber", "fn_areceber.status", "A", page=page, rp=1000,
                    sortname="fn_areceber.data_vencimento", grid=grid,
                )
                rows = data.get("registros") or []
                invoices.extend(rows)
                total = int(data.get("total", 0) or 0)
                if not rows or len(invoices) >= total or page >= 200:
                    break
                page += 1
        return invoices

    def fetch_client(self, client: httpx.Client, client_id: str) -> dict | None:
        data = self.list(client, "cliente", "cliente.id", str(client_id), rp=1)
        rows = data.get("registros") or []
        return rows[0] if rows else None

    def find_client_by_phone(self, phone: str) -> dict | None:
        """Cliente com este telefone em algum campo; o IXC costuma guardar com máscara: (13) 97425-4993."""
        p = normalize_phone(phone)
        if not p:
            return None
        masked = f"({p[:2]}) {p[2:-4]}-{p[-4:]}"
        with self._client() as c:
            for f in PHONE_FIELDS:
                for q in (masked, p):
                    rows = self.list(c, "cliente", f"cliente.{f}", q, rp=1).get("registros") or []
                    if rows:
                        return rows[0]
        return None

    def fetch_debtors(self, filters: IxcFilters, today: date | None = None) -> list[Debtor]:
        """Agrupa os títulos vencidos por cliente e busca os telefones de cada um."""
        today = today or date.today()
        by_client: dict[str, Debtor] = {}
        for inv in self.fetch_open_invoices(filters, today):
            cid = str(inv.get("id_cliente") or "")
            if not cid:
                continue
            amount = _to_float(inv.get("valor_aberto")) or _to_float(inv.get("valor"))
            debtor = by_client.setdefault(cid, Debtor(client_id=cid, name="", document=None, phones=[]))
            debtor.amount_due = round(debtor.amount_due + amount, 2)
            due = inv.get("data_vencimento")
            if due and (debtor.oldest_due_date is None or due < debtor.oldest_due_date):
                debtor.oldest_due_date = due
            debtor.invoices.append(
                {"id": str(inv.get("id")), "vencimento": due, "valor": amount, "linha_digitavel": inv.get("linha_digitavel")}
            )

        selected = [d for d in by_client.values() if d.amount_due >= filters.min_amount]
        selected.sort(key=lambda d: d.oldest_due_date or "")
        selected = selected[: filters.max_clients]

        result: list[Debtor] = []
        with self._client() as c:
            for debtor in selected:
                try:
                    cli = self.fetch_client(c, debtor.client_id)
                except httpx.HTTPError as exc:
                    log.warning("Falha ao buscar cliente %s no IXC: %s", debtor.client_id, exc)
                    continue
                if not cli:
                    continue
                debtor.name = (cli.get("razao") or cli.get("fantasia") or f"Cliente {debtor.client_id}").strip()
                debtor.document = cli.get("cnpj_cpf")
                phones: list[str] = []
                for f in PHONE_FIELDS:
                    p = normalize_phone(cli.get(f))
                    if p and p not in phones:
                        phones.append(p)
                debtor.phones = phones
                if phones:
                    result.append(debtor)
        return result


def _to_float(value) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0
