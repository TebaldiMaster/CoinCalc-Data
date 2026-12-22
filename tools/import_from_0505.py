#!/usr/bin/env python3
"""Deterministic importer from 05.05 coverage CSV into normalized CoinCalc-Data db/ tables."""

import csv
import hashlib
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_DIR = ROOT / "db"
CARDS_DIR = DB_DIR / "cards"
SOURCE_CSV = Path("/home/tebaldi/Documents/Codex/2026-12-17/c/outputs/CoinCalc-05.05-cobertura.csv")

NETWORK_MAP = {
    "Visa": "visa",
    "Mastercard": "mastercard",
    "American Express": "amex",
    "JCB": "jcb",
    "UnionPay": "unionpay",
    "Discover": "discover",
    "Diners Club": "diners",
    "Elo": "elo",
}

CURRENCY_MINOR_UNITS = {
    "CLP": 0, "JPY": 0, "KRW": 0, "PYG": 0,
}

MARKET_TIMEZONES = {
    "AE": "Asia/Dubai", "AR": "America/Argentina/Buenos_Aires", "AT": "Europe/Vienna",
    "AU": "Australia/Sydney", "BE": "Europe/Brussels", "BG": "Europe/Sofia",
    "BR": "America/Sao_Paulo", "CA": "America/Toronto", "CH": "Europe/Zurich",
    "CL": "America/Santiago", "CN": "Asia/Shanghai", "CO": "America/Bogota",
    "CY": "Asia/Nicosia", "CZ": "Europe/Prague", "DE": "Europe/Berlin",
    "DK": "Europe/Copenhagen", "EC": "America/Guayaquil", "EE": "Europe/Tallinn",
    "ES": "Europe/Madrid", "FI": "Europe/Helsinki", "FR": "Europe/Paris",
    "GB": "Europe/London", "GR": "Europe/Athens", "HK": "Asia/Hong_Kong",
    "HR": "Europe/Zagreb", "HU": "Europe/Budapest", "ID": "Asia/Jakarta",
    "IE": "Europe/Dublin", "IL": "Asia/Jerusalem", "IN": "Asia/Kolkata",
    "IT": "Europe/Rome", "JP": "Asia/Tokyo", "KR": "Asia/Seoul",
    "LI": "Europe/Vaduz", "LT": "Europe/Vilnius", "LU": "Europe/Luxembourg",
    "LV": "Europe/Riga", "MT": "Europe/Malta", "MX": "America/Mexico_City",
    "MY": "Asia/Kuala_Lumpur", "NL": "Europe/Amsterdam", "NO": "Europe/Oslo",
    "NZ": "Pacific/Auckland", "PA": "America/Panama", "PE": "America/Lima",
    "PH": "Asia/Manila", "PL": "Europe/Warsaw", "PT": "Europe/Lisbon",
    "PY": "America/Asuncion", "RU": "Europe/Moscow", "SA": "Asia/Riyadh",
    "SE": "Europe/Stockholm", "SG": "Asia/Singapore", "SI": "Europe/Ljubljana",
    "SK": "Europe/Bratislava", "SV": "America/El_Salvador", "TH": "Asia/Bangkok",
    "TR": "Europe/Istanbul", "TW": "Asia/Taipei", "US": "America/New_York",
    "UY": "America/Montevideo", "ZA": "Africa/Johannesburg",
}

DASFN_ENDPOINTS = {
    "br.banco_do_brasil": "https://api-dadosabertos-ws.bb.com.br/dadosabertos/v1/taxasCartoes/itens/ultimo",
    "br.caixa_economica_federal": "https://api.caixa.gov.br:8443/dadosabertos/taxasCartoes/1.2.0/itens/ultimo",
    "br.c6_bank": "https://dadosabertos-p.c6bank.info/cartao/taxasCartoes/itens/ultimo",
    "br.banrisul": "https://www.banrisul.com.br/bob/data/opendata/cartoes/itens/ultimo",
    "br.unicred": "https://api.e-unicred.com.br/dados-abertos/v1/taxas-cartoes/itens/ultimo",
    "br.banco_bmg": "https://api-partners.bancobmg.com.br/bacen-dados-abertos/v1/taxascartoes/itens/ultimo",
    "br.nubank": "http://dadosabertos.nubank.com.br/taxasCartoes/itens/ultimo",
}

PTAX_URL = "https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/CotacaoDolarDia(dataCotacao=@dataCotacao)?@dataCotacao='12-21-2026'&$format=json"

OFFICIAL_OPEN_APIS = [
    PTAX_URL,
    "https://www.datos.gov.co/resource/32sa-8pi3.json",
    "https://api.bsi.si/exchange/daily",
    "https://data.gov.sg/api/action/datastore_search",
    "https://www.mnb.hu/arfolyamok.asmx?wsdl",
    "https://custom.resbank.co.za/SarbWebApi/swagger/v1/swagger.json",
]

OPEN_API_DOMAINS = (
    "olinda.bcb.gov.br", "api-dadosabertos-ws.bb.com.br", "api.caixa.gov.br",
    "dadosabertos-p.c6bank.info", "api-partners.bancobmg.com.br", "api.e-unicred.com.br",
    "dadosabertos.nubank.com.br", "opendata.api.bb.com.br", "api.openbanking.caixa.gov.br",
    "openbanking.banrisul.com.br", "api-bmg.bancobmg.com.br", "datos.gov.co",
    "api.bsi.si", "data.gov.sg", "mnb.hu", "custom.resbank.co.za", "datosabiertos.gob.pa",
)

HTML_DAILY_FX_ISSUERS = {"br.inter", "at.card_complete", "pl.pko_bp", "tr.akbank"}
WAF_FALLBACK_ISSUERS = {"br.bradesco", "br.santander"}


def slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-zA-Z0-9]+", "_", norm.strip().lower()).strip("_")
    return s or "item"


def source_id_for(url: str) -> str:
    return "src." + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def classify_source(url: str) -> dict:
    m = re.match(r"^https?://([^/:]+)", url.strip())
    domain = m.group(1).lower() if m else "unknown"
    low = url.lower()
    if "taxascartoes" in low or "taxas-cartoes" in low or "opendata/cartoes" in low or "cc-taxa-conversao" in low:
        kind, cat, access, reuse = "bcb_dasfn_api", "fx_rate_daily", "direct_json_200", "open_public_api"
    elif "open-banking" in low or "opendata-creditcards" in low:
        kind, cat, access, reuse = "open_finance_api", "issuer_tariff_weekly", "direct_json_200", "open_public_api"
    elif "legis.senado.gov.br" in domain or "planalto.gov.br" in domain or "norma" in low:
        kind, cat, access, reuse = "legal_norm", "tax_regulation_6h", "direct_html_200", "factual_citation_only"
    elif any(d in domain for d in OPEN_API_DOMAINS):
        kind, cat, access, reuse = "central_bank_api", "fx_rate_daily", "direct_json_200", "open_public_api"
    elif ".pdf" in low:
        kind, cat, access, reuse = "official_pdf", "issuer_tariff_weekly", "direct_pdf_200", "factual_citation_only"
    else:
        kind, cat, access, reuse = "official_html", "issuer_tariff_weekly", "direct_html_200", "factual_citation_only"
    return {
        "source_id": source_id_for(url),
        "url": url,
        "domain": domain,
        "kind": kind,
        "collector_category": cat,
        "access_mode": access,
        "reuse_permission": reuse,
        "last_verified_at": "2026-12-21",
    }


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def parse_fx_model(iso: str, issuer_id: str, product: str, cond: str) -> dict:
    low = cond.lower()
    interm = "USD" if any(k in low for k in ["via usd", "via dólar", "para usd", "em usd", "para dólar", "dólar americano"]) else None
    timing = "settlement_date" if any(k in low for k in ["liquidação", "compensação", "processamento", "fechamento"]) else (
        "authorization_date" if "autorização" in low else "purchase_date"
    )

    # 1. Brazilian issuers (strictly avoid confusing 3.5% IOF with commercial markup!)
    if iso == "BR":
        if issuer_id == "br.unicred":
            return {"base_rate_kind": "issuer_daily_series", "intermediate_currency": "USD", "quote_timing": "purchase_date", "markup_mode": "zero", "markup_pct": "0.00", "fixed_fee_amount": None, "fixed_fee_currency": None}
        if issuer_id == "br.mercado_pago":
            return {"base_rate_kind": "central_bank_ptax", "intermediate_currency": "USD", "quote_timing": "authorization_date", "markup_mode": "zero", "markup_pct": "0.00", "fixed_fee_amount": None, "fixed_fee_currency": None}
        if issuer_id == "br.nubank":
            pct = "3.50" if "ultravioleta" in product.lower() else "4.00"
            return {"base_rate_kind": "central_bank_ptax", "intermediate_currency": "USD", "quote_timing": "authorization_date", "markup_mode": "added", "markup_pct": pct, "fixed_fee_amount": None, "fixed_fee_currency": None}
        if issuer_id in WAF_FALLBACK_ISSUERS:
            return {"base_rate_kind": "issuer_waf_fallback", "intermediate_currency": "USD", "quote_timing": "purchase_date", "markup_mode": "embedded", "markup_pct": None, "fixed_fee_amount": None, "fixed_fee_currency": None}
        return {"base_rate_kind": "issuer_daily_series", "intermediate_currency": "USD", "quote_timing": "purchase_date", "markup_mode": "embedded", "markup_pct": None, "fixed_fee_amount": None, "fixed_fee_currency": None}

    # 2. Special non-BR issuer-rate or hybrid rules
    if issuer_id == "za.absa":
        return {"base_rate_kind": "network", "intermediate_currency": interm, "quote_timing": "settlement_date", "markup_mode": "added", "markup_pct": "2.50", "fixed_fee_amount": None, "fixed_fee_currency": None}
    if issuer_id == "no.dnb":
        return {"base_rate_kind": "network", "intermediate_currency": interm, "quote_timing": "settlement_date", "markup_mode": "added", "markup_pct": "1.99", "fixed_fee_amount": None, "fixed_fee_currency": None}
    if issuer_id == "tr.akbank":
        return {"base_rate_kind": "issuer_daily_series", "intermediate_currency": "USD", "quote_timing": "settlement_date", "markup_mode": "added", "markup_pct": "2.00", "fixed_fee_amount": None, "fixed_fee_currency": None}
    if issuer_id == "at.card_complete":
        return {"base_rate_kind": "issuer_daily_series", "intermediate_currency": interm, "quote_timing": "settlement_date", "markup_mode": "added", "markup_pct": "1.65", "fixed_fee_amount": None, "fixed_fee_currency": None}

    base_kind = "central_bank_ecb" if ("bce" in low or "ecb" in low) and "bandeira" not in low else (
        "issuer_daily_series" if issuer_id == "pl.pko_bp" else "network"
    )

    # Strip known tax percentages before regex-matching commercial markup %
    cleaned = re.sub(r"(?:iva|vat|gst|imposto do selo|rg(?:\s+arca)?|tributo)\s*(?:de\s*)?\d+(?:[.,]\d+)?\s*%", "", low)
    cleaned = re.sub(r"\d+(?:[.,]\d+)?\s*%\s*(?:de\s*)?(?:iva|vat|gst|imposto do selo)", "", cleaned)

    # Check explicit zero markup
    if re.search(r"\b(0(?:[.,]0+)?\s*%|sem\s+tarifa|sem\s+acréscimo|sem\s+comiss[ãa]o|isen[çc][ãa]o|gratuit[ao]|no\s+foreign\s+transaction\s+fee|brez\s+nadomestila)\b", cleaned):
        return {"base_rate_kind": base_kind, "intermediate_currency": interm, "quote_timing": timing, "markup_mode": "zero", "markup_pct": "0.00", "fixed_fee_amount": None, "fixed_fee_currency": None}

    pcts = re.findall(r"(\d+(?:[.,]\d+)?)\s*%", cleaned)
    if len(pcts) == 1:
        val = pcts[0].replace(",", ".")
        if "." not in val:
            val = val + ".00"
        return {"base_rate_kind": base_kind, "intermediate_currency": interm, "quote_timing": timing, "markup_mode": "added", "markup_pct": val, "fixed_fee_amount": None, "fixed_fee_currency": None}

    return {"base_rate_kind": base_kind, "intermediate_currency": interm, "quote_timing": timing, "markup_mode": "tiered", "markup_pct": None, "fixed_fee_amount": None, "fixed_fee_currency": None}


def detect_tax_ids(iso: str, cond: str) -> list[str]:
    low = cond.lower()
    ids = []
    if iso == "BR":
        ids.append("br.iof.credit_intl")
    elif iso == "PT" and "imposto do selo" in low:
        ids.append("pt.imposto_selo.fx_fee")
    elif iso == "IN" and "gst" in low:
        ids.append("in.gst.forex_markup")
    elif iso == "AE" and ("iva" in low or "vat" in low):
        ids.append("ae.vat.fx_fee")
    elif iso == "SA" and ("iva" in low or "vat" in low):
        ids.append("sa.vat.fx_fee")
    elif iso == "UY" and "iva" in low:
        ids.append("uy.iva.fx_fee")
    elif iso == "AR" and ("rg " in low or "percep" in low):
        ids.append("ar.rg_arca.fx_intl")
    return sorted(set(ids))


def main() -> None:
    # The CSV predates the reviews made directly in db/, so a second import would undo them.
    if any(DB_DIR.rglob("*.json")):
        raise SystemExit(f"{DB_DIR} already has a catalog. This importer only creates the first one: edit db/ instead.")
    with SOURCE_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        raw_rows = list(csv.DictReader(f, delimiter=";"))
    assert len(raw_rows) == 724, f"Expected 724 rows, got {len(raw_rows)}"

    # 1. Networks
    networks = [
        {"network_id": "visa", "display_name": "Visa", "scope": "global", "alliance": None, "default_selected": False, "rate_feed_status": "public_calculator"},
        {"network_id": "mastercard", "display_name": "Mastercard", "scope": "global", "alliance": None, "default_selected": True, "rate_feed_status": "public_calculator"},
        {"network_id": "amex", "display_name": "American Express", "scope": "global", "alliance": None, "default_selected": False, "rate_feed_status": "reference_fallback"},
        {"network_id": "jcb", "display_name": "JCB", "scope": "global", "alliance": None, "default_selected": False, "rate_feed_status": "reference_fallback"},
        {"network_id": "unionpay", "display_name": "UnionPay", "scope": "global", "alliance": None, "default_selected": False, "rate_feed_status": "public_calculator"},
        {"network_id": "discover", "display_name": "Discover", "scope": "global", "alliance": "discover_diners", "default_selected": False, "rate_feed_status": "reference_fallback"},
        {"network_id": "diners", "display_name": "Diners Club", "scope": "global", "alliance": "discover_diners", "default_selected": False, "rate_feed_status": "reference_fallback"},
        {"network_id": "elo", "display_name": "Elo", "scope": "international_only", "alliance": "discover_diners", "default_selected": False, "rate_feed_status": "reference_fallback"},
    ]
    write_json(DB_DIR / "networks.json", networks)

    # 2. Collect URLs -> sources.json
    all_urls = set(OFFICIAL_OPEN_APIS) | set(DASFN_ENDPOINTS.values())
    for r in raw_rows:
        for u in (r["Fontes"] or "").split():
            if u.startswith("http"):
                assert "vertexaisearch" not in u, f"Forbidden redirect URL: {u}"
                all_urls.add(u.strip())
    sources = sorted([classify_source(u) for u in all_urls], key=lambda x: x["source_id"])
    write_json(DB_DIR / "sources.json", sources)

    # 3. Currencies & Markets
    curr_markets: dict[str, set[str]] = {}
    curr_verified: dict[str, bool] = {}
    markets_map: dict[str, dict] = {}
    for r in raw_rows:
        iso, mkt, cur = r["País ISO"], r["Mercado"], r["Fatura"]
        curr_markets.setdefault(cur, set()).add(iso)
        curr_verified[cur] = curr_verified.get(cur, False) or (r["Validação"] == "Verificado")
        if iso not in markets_map:
            markets_map[iso] = {
                "market_iso": iso,
                "name_pt_br": mkt,
                "billing_currency": cur,
                "timezone": MARKET_TIMEZONES[iso],
                "default_tax_rule_ids": ["br.iof.credit_intl"] if iso == "BR" else ([] if iso != "AR" else ["ar.rg_arca.fx_intl"]),
            }

    currencies = [
        {
            "currency_code": cur,
            "minor_units": CURRENCY_MINOR_UNITS.get(cur, 2),
            "rounding_mode": "half_even",
            "markets": sorted(curr_markets[cur]),
            "has_verified_cards": curr_verified[cur],
        }
        for cur in sorted(curr_markets)
    ]
    write_json(DB_DIR / "currencies.json", currencies)
    write_json(DB_DIR / "markets.json", [markets_map[k] for k in sorted(markets_map)])

    # 4. Taxes (independent versioned tax catalog)
    taxes = [
        {"tax_rule_id": "br.iof.credit_intl", "revision": 1, "market_iso": "BR", "tax_code": "IOF", "name": "Imposto sobre Operações Financeiras", "sphere": "federal", "rate_pct": "3.50", "tax_base": "converted_plus_markup", "valid_from": "2025-05-23", "valid_until": None, "status": "active", "source_ids": [source_id_for("https://legis.senado.gov.br/norma/41026545/publicacao/41049254")], "notes": "Decreto 12.499/2025; incide sobre compras internacionais no crédito."},
        {"tax_rule_id": "pt.imposto_selo.fx_fee", "revision": 1, "market_iso": "PT", "tax_code": "IS", "name": "Imposto do Selo", "sphere": "national", "rate_pct": "4.00", "tax_base": "markup_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Incide sobre comissões bancárias de serviço financeiro em Portugal."},
        {"tax_rule_id": "in.gst.forex_markup", "revision": 1, "market_iso": "IN", "tax_code": "GST", "name": "Goods and Services Tax", "sphere": "federal", "rate_pct": "18.00", "tax_base": "markup_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Incide sobre a tarifa de conversão cambial (forex markup) na Índia."},
        {"tax_rule_id": "ae.vat.fx_fee", "revision": 1, "market_iso": "AE", "tax_code": "VAT", "name": "Value Added Tax", "sphere": "federal", "rate_pct": "5.00", "tax_base": "markup_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Incide sobre tarifas de processamento internacional nos Emirados Árabes Unidos."},
        {"tax_rule_id": "sa.vat.fx_fee", "revision": 1, "market_iso": "SA", "tax_code": "VAT", "name": "Value Added Tax", "sphere": "national", "rate_pct": "15.00", "tax_base": "markup_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Incide sobre a comissão internacional de cartão na Arábia Saudita."},
        {"tax_rule_id": "uy.iva.fx_fee", "revision": 1, "market_iso": "UY", "tax_code": "IVA", "name": "Impuesto al Valor Agregado", "sphere": "national", "rate_pct": "22.00", "tax_base": "markup_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Incide sobre a comissão internacional de cartão no Uruguai."},
        {"tax_rule_id": "ar.rg_arca.fx_intl", "revision": 1, "market_iso": "AR", "tax_code": "RG", "name": "Percepción ARCA RG", "sphere": "federal", "rate_pct": "30.00", "tax_base": "principal_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Percepção tributária argentina sobre consumos em moeda estrangeira liquidados em ARS."},
        {"tax_rule_id": "ec.isd.intl", "revision": 1, "market_iso": "EC", "tax_code": "ISD", "name": "Impuesto a la Salida de Divisas", "sphere": "national", "rate_pct": "5.00", "tax_base": "principal_only", "valid_from": None, "valid_until": None, "status": "active", "source_ids": [], "notes": "Aplicável no Equador acima da cota anual isenta (fluxo Outros)."},
    ]
    write_json(DB_DIR / "taxes.json", taxes)

    # 5. Issuers & Currency Shards
    issuers_map: dict[str, dict] = {}
    cards_by_cur: dict[str, dict] = {
        cur: {"schema_version": 1, "currency": cur, "rules": [], "excluded": []}
        for cur in curr_markets
    }

    seen_rule_ids: set[str] = set()
    seen_entry_ids: set[str] = set()
    markup_modes_count: dict[str, int] = {}

    for r in raw_rows:
        iso, cur, brand, prod, net_raw, status, cond, fonts = (
            r["País ISO"], r["Fatura"], r["Emissor ou marca"], r["Produto"],
            r["Bandeira"], r["Validação"], r["Condição de precisão"], r["Fontes"]
        )
        issuer_id = f"{iso.lower()}.{slugify(brand)}"
        if issuer_id not in issuers_map:
            issuers_map[issuer_id] = {
                "issuer_id": issuer_id,
                "market_iso": iso,
                "brand_name": brand,
                "fx_provider_mode": "unavailable",
                "fx_source_id": None,
                "fallback_policy": "manual_other_only",
                "_has_ver": False,
                "_has_san": False,
            }

        src_ids = sorted({source_id_for(u) for u in (fonts or "").split() if u.startswith("http")})

        if status == "Verificado":
            issuers_map[issuer_id]["_has_ver"] = True
            net_id = NETWORK_MAP[net_raw]
            base_rule_id = f"{iso.lower()}.{slugify(brand)}.{net_id}.{slugify(prod)}.credit"
            rule_id = base_rule_id
            suffix = 2
            while rule_id in seen_rule_ids:
                rule_id = f"{base_rule_id}_{suffix}"
                suffix += 1
            seen_rule_ids.add(rule_id)

            fx_model = parse_fx_model(iso, issuer_id, prod, cond)
            markup_modes_count[fx_model["markup_mode"]] = markup_modes_count.get(fx_model["markup_mode"], 0) + 1

            benefit = None
            if issuer_id == "br.nubank" and "ultravioleta" in prod.lower():
                benefit = {"kind": "tax_cashback", "target_tax_rule_id": "br.iof.credit_intl", "rebate_pct": "100.00", "settlement_days": 7}
            elif issuer_id == "br.banco_do_brasil" and "1,1%" in cond:
                benefit = {"kind": "effective_tax_cap", "target_tax_rule_id": "br.iof.credit_intl", "effective_tax_pct": "1.10"}

            scheduled = []
            valid_until = None
            if issuer_id == "za.absa":
                valid_until = "2026-12-31"
                scheduled = [{"revision": 2, "valid_from": "2027-01-01", "markup_pct": "2.75", "note": "Absa 2027 Pricing Brochure Note 7"}]

            cards_by_cur[cur]["rules"].append({
                "rule_id": rule_id,
                "revision": 1,
                "issuer_id": issuer_id,
                "market_iso": iso,
                "billing_currency": cur,
                "network_id": net_id,
                "product_id": f"{issuer_id}.{slugify(prod)}",
                "product_name": prod,
                "operation": "credit_spot_purchase",
                "fx_model": fx_model,
                "tax_rule_ids": detect_tax_ids(iso, cond),
                "benefit": benefit,
                "scheduled_revisions": scheduled,
                "fallback_notice": "waf_daily_collection_fallback_to_estimate" if issuer_id in WAF_FALLBACK_ISSUERS else None,
                "valid_from": None,
                "valid_until": valid_until,
                "status": "verified",
                "verified_at": "2026-12-21",
                "condition_summary": cond,
                "source_ids": src_ids,
                "reuse_permission": "factual_parameters_only",
            })
        else:
            if status == "Sancionado":
                issuers_map[issuer_id]["_has_san"] = True
            net_id = NETWORK_MAP.get(net_raw)
            base_entry_id = f"{iso.lower()}.{slugify(brand)}.{slugify(prod)}.{slugify(net_raw)}"
            entry_id = base_entry_id
            suffix = 2
            while entry_id in seen_entry_ids:
                entry_id = f"{base_entry_id}_{suffix}"
                suffix += 1
            seen_entry_ids.add(entry_id)

            cards_by_cur[cur]["excluded"].append({
                "entry_id": entry_id,
                "issuer_id": issuer_id,
                "market_iso": iso,
                "billing_currency": cur,
                "product_name": prod,
                "network_id": net_id,
                "network_label": net_raw,
                "status": "sanctioned" if status == "Sancionado" else "unavailable",
                "reason_summary": cond,
                "source_ids": src_ids,
                "verified_at": "2026-12-21",
            })

    # Finalize issuer fx_provider_mode & fallback_policy
    issuers_list = []
    for iid in sorted(issuers_map):
        rec = issuers_map[iid]
        has_ver = rec.pop("_has_ver")
        has_san = rec.pop("_has_san")
        if iid in DASFN_ENDPOINTS:
            rec["fx_provider_mode"] = "issuer_dasfn_api"
            rec["fx_source_id"] = source_id_for(DASFN_ENDPOINTS[iid])
            rec["fallback_policy"] = "none"
        elif iid == "br.mercado_pago":
            rec["fx_provider_mode"] = "central_bank_ptax"
            rec["fx_source_id"] = source_id_for(PTAX_URL)
            rec["fallback_policy"] = "none"
        elif iid in HTML_DAILY_FX_ISSUERS:
            rec["fx_provider_mode"] = "issuer_html_table"
            rec["fallback_policy"] = "none"
        elif iid in WAF_FALLBACK_ISSUERS:
            rec["fx_provider_mode"] = "issuer_waf_fallback"
            rec["fallback_policy"] = "ptax_estimate_with_notice"
        elif has_ver:
            rec["fx_provider_mode"] = "network_rate"
            rec["fallback_policy"] = "none"
        elif has_san:
            rec["fx_provider_mode"] = "sanctioned"
            rec["fallback_policy"] = "manual_other_only"
        issuers_list.append(rec)

    write_json(DB_DIR / "issuers.json", issuers_list)
    for cur, payload in cards_by_cur.items():
        payload["rules"].sort(key=lambda x: x["rule_id"])
        payload["excluded"].sort(key=lambda x: x["entry_id"])
        write_json(CARDS_DIR / f"{cur}.json", payload)

    print(f"Imported 724 rows -> {len(issuers_list)} issuers, {len(sources)} sources, {len(currencies)} currencies, {len(markets_map)} markets.")
    print("Markup mode breakdown:", markup_modes_count)


if __name__ == "__main__":
    main()
