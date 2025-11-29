from __future__ import annotations

import frappe
from frappe import _
from lxml import etree
import uuid
from typing import TYPE_CHECKING

from frappe.utils import date_diff, getdate
from sg_peppol.validation import validate_invoice_xsd
from sg_peppol.schematron import get_peppol_schematron_errors

if TYPE_CHECKING:
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

UOM_CODE_MAP = {
    "Nos": "C62",
    "PCS": "C62",
    "Unit": "C62",
    "Qty": "C62"
}


@frappe.whitelist()
def download_peppol_xml(invoice_id: str):
    """Download UBL XML for this invoice."""
    xml_bytes = get_peppol_xml(invoice_id)

    frappe.local.response.filename = f"{invoice_id}.xml"
    frappe.local.response.filecontent = xml_bytes
    frappe.local.response.type = "download"


def get_peppol_xml(invoice: str | SalesInvoice) -> bytes:
    if isinstance(invoice, str):
        invoice = frappe.get_doc("Sales Invoice", invoice)

    invoice.check_permission("read")

    builder = PeppolInvoiceBuilder(invoice)
    root = builder.build()

    return etree.tostring(
        root,
        xml_declaration=True,
        encoding="UTF-8",
        pretty_print=True,
    )


class PeppolInvoiceBuilder:
    def __init__(self, invoice: "SalesInvoice"):
        self.inv = invoice

        self.company = frappe.get_doc("Company", invoice.company)
        self.customer = frappe.get_doc("Customer", invoice.customer)

        self.supplier_address = None
        self.buyer_address = None

        if getattr(invoice, "company_address", None):
            self.supplier_address = frappe.get_doc("Address", invoice.company_address)
        if getattr(invoice, "customer_address", None):
            self.buyer_address = frappe.get_doc("Address", invoice.customer_address)

    # ---------------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------------
    def _cbc(self, parent, tag: str, text=None):
        el = etree.SubElement(parent, "{%s}%s" % (parent.nsmap["cbc"], tag))
        if text is not None:
            el.text = str(text)
        return el

    def _cac(self, parent, tag: str):
        return etree.SubElement(parent, "{%s}%s" % (parent.nsmap["cac"], tag))

    def _get_country_code(self, country_name):
        if not country_name:
            return None
        code = frappe.db.get_value("Country", country_name, "code")
        if code:
            code = code.strip().upper()
            if len(code) in (2, 3):
                return code
        return None

    # ---------------------------------------------------------------------
    # Build root
    # ---------------------------------------------------------------------
    def build(self):
        nsmap = {
            None: "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
            "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
            "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
        }

        inv = etree.Element("Invoice", nsmap=nsmap)
        self._add_header(inv)
        self._add_supplier_party(inv)
        self._add_customer_party(inv)

        self._add_tax_total(inv)
        self._add_totals(inv)
        self._add_invoice_lines(inv)

        return inv

    # ---------------------------------------------------------------------
    # Header
    # ---------------------------------------------------------------------
    def _add_header(self, inv):

        self._cbc(inv, "UBLVersionID", "2.1")

        self._cbc(
            inv,
            "CustomizationID",
            "urn:cen.eu:en16931:2017#conformant#"
            "urn:fdc:peppol.eu:2017:poacc:billing:international:sg:3.0",
        )

        self._cbc(inv, "ProfileID", "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0")

        self._cbc(inv, "ID", self.inv.name)

        uuid_val = getattr(self.inv, "peppol_uuid", None) or str(uuid.uuid4())
        self._cbc(inv, "UUID", uuid_val)

        self._cbc(inv, "IssueDate", str(getdate(self.inv.posting_date)))

        if getattr(self.inv, "due_date", None):
            self._cbc(inv, "DueDate", str(getdate(self.inv.due_date)))

        invoice_type = "381" if getattr(self.inv, "is_return", 0) else "380"
        self._cbc(inv, "InvoiceTypeCode", invoice_type)

        if self.inv.currency:
            self._cbc(inv, "DocumentCurrencyCode", self.inv.currency)

        if self.inv.company:
            self._cbc(inv, "AccountingCost", self.inv.company)

        buyer_ref = (
            getattr(self.inv, "buyer_reference", None)
            or getattr(self.inv, "po_no", None)
            or self.inv.customer_name
            or self.inv.customer
            or self.inv.name
        )
        self._cbc(inv, "BuyerReference", buyer_ref)

    # ---------------------------------------------------------------------
    # Supplier Party
    # ---------------------------------------------------------------------
    def _add_supplier_party(self, inv):
        cbc = inv.nsmap["cbc"]
        cac = inv.nsmap["cac"]

        party_wrapper = self._cac(inv, "AccountingSupplierParty")
        party = self._cac(party_wrapper, "Party")

        party_name = self.company.company_name or self.inv.company
        seller_tax_id = getattr(self.company, "tax_id", None) or "000000000A"

        # EndpointID
        endpoint_id = (
            getattr(self.company, "peppol_participant_id", None)
            or getattr(self.company, "peppol_endpoint_id", None)
            or "SGUEN0000000000"
        )
        eid = etree.SubElement(party, "{%s}EndpointID" % cbc)
        eid.text = endpoint_id
        eid.set("schemeID", "0195")

        # PartyName
        pn = etree.SubElement(party, "{%s}PartyName" % cac)
        etree.SubElement(pn, "{%s}Name" % cbc).text = party_name

        # Address
        if self.supplier_address:
            addr = self.supplier_address
            pa = etree.SubElement(party, "{%s}PostalAddress" % cac)

            etree.SubElement(pa, "{%s}StreetName" % cbc).text = addr.address_line1 or "N/A"
            if addr.address_line2:
                etree.SubElement(pa, "{%s}AdditionalStreetName" % cbc).text = addr.address_line2

            if addr.city:
                etree.SubElement(pa, "{%s}CityName" % cbc).text = addr.city

            etree.SubElement(pa, "{%s}PostalZone" % cbc).text = addr.pincode or "000000"

            if addr.state:
                etree.SubElement(pa, "{%s}CountrySubentity" % cbc).text = addr.state

            cc = self._get_country_code(addr.country) or "SG"
            country = etree.SubElement(pa, "{%s}Country" % cac)
            etree.SubElement(country, "{%s}IdentificationCode" % cbc).text = cc
        else:
            pa = etree.SubElement(party, "{%s}PostalAddress" % cac)
            etree.SubElement(pa, "{%s}StreetName" % cbc).text = "N/A"
            etree.SubElement(pa, "{%s}PostalZone" % cbc).text = "000000"
            country = etree.SubElement(pa, "{%s}Country" % cac)
            etree.SubElement(country, "{%s}IdentificationCode" % cbc).text = "SG"

        # PartyTaxScheme
        pts = etree.SubElement(party, "{%s}PartyTaxScheme" % cac)
        etree.SubElement(pts, "{%s}CompanyID" % cbc).text = seller_tax_id
        ts = etree.SubElement(pts, "{%s}TaxScheme" % cac)
        etree.SubElement(ts, "{%s}ID" % cbc).text = "GST"

        # Legal entity
        ple = etree.SubElement(party, "{%s}PartyLegalEntity" % cac)
        etree.SubElement(ple, "{%s}RegistrationName" % cbc).text = party_name
        etree.SubElement(ple, "{%s}CompanyID" % cbc).text = seller_tax_id

    # ---------------------------------------------------------------------
    # Customer Party
    # ---------------------------------------------------------------------
    def _add_customer_party(self, inv):
        cbc = inv.nsmap["cbc"]
        cac = inv.nsmap["cac"]

        party_wrapper = self._cac(inv, "AccountingCustomerParty")
        party = self._cac(party_wrapper, "Party")

        buyer_name = self.inv.customer_name or self.customer.customer_name

        # Buyer EndpointID
        eid = etree.SubElement(party, "{%s}EndpointID" % cbc)
        eid.text = getattr(self.customer, "peppol_participant_id", None) or "SGUEN9999999999"
        eid.set("schemeID", "0195")

        # Name
        pn = etree.SubElement(party, "{%s}PartyName" % cac)
        etree.SubElement(pn, "{%s}Name" % cbc).text = buyer_name

        # Address
        if self.buyer_address:
            addr = self.buyer_address
            pa = etree.SubElement(party, "{%s}PostalAddress" % cac)

            etree.SubElement(pa, "{%s}StreetName" % cbc).text = addr.address_line1 or "N/A"
            if addr.address_line2:
                etree.SubElement(pa, "{%s}AdditionalStreetName" % cbc).text = addr.address_line2

            if addr.city:
                etree.SubElement(pa, "{%s}CityName" % cbc).text = addr.city

            etree.SubElement(pa, "{%s}PostalZone" % cbc).text = addr.pincode or "000000"

            if addr.state:
                etree.SubElement(pa, "{%s}CountrySubentity" % cbc).text = addr.state

            cc = self._get_country_code(addr.country) or "SG"
            country = etree.SubElement(pa, "{%s}Country" % cac)
            etree.SubElement(country, "{%s}IdentificationCode" % cbc).text = cc
        else:
            pa = etree.SubElement(party, "{%s}PostalAddress" % cac)
            etree.SubElement(pa, "{%s}StreetName" % cbc).text = "N/A"
            etree.SubElement(pa, "{%s}PostalZone" % cbc).text = "000000"
            country = etree.SubElement(pa, "{%s}Country" % cac)
            etree.SubElement(country, "{%s}IdentificationCode" % cbc).text = "SG"

        ple = etree.SubElement(party, "{%s}PartyLegalEntity" % cac)
        etree.SubElement(ple, "{%s}RegistrationName" % cbc).text = buyer_name

    # ---------------------------------------------------------------------
    # Invoice Lines
    # ---------------------------------------------------------------------
    def _add_invoice_lines(self, inv):
        cbc = inv.nsmap["cbc"]
        cac = inv.nsmap["cac"]

        gst_rate = 0.0
        for tax in self.inv.taxes:
            if tax.charge_type in ("On Net Total", "On Previous Row Total"):
                if tax.rate:
                    gst_rate = float(tax.rate)

        for idx, item in enumerate(self.inv.items, start=1):
            line = etree.SubElement(inv, "{%s}InvoiceLine" % cac)
            etree.SubElement(line, "{%s}ID" % cbc).text = str(idx)

            qty_el = etree.SubElement(line, "{%s}InvoicedQuantity" % cbc)
            qty_el.text = str(item.qty)
            qty_el.set("unitCode", UOM_CODE_MAP.get(item.uom, "C62"))

            le = etree.SubElement(line, "{%s}LineExtensionAmount" % cbc)
            le.text = f"{item.amount:.2f}"
            le.set("currencyID", self.inv.currency)

            item_el = etree.SubElement(line, "{%s}Item" % cac)

            if item.description:
                desc = etree.SubElement(item_el, "{%s}Description" % cbc)
                desc.text = item.description

            name = etree.SubElement(item_el, "{%s}Name" % cbc)
            name.text = item.item_name or item.item_code or "Item"

            tax_cat = etree.SubElement(item_el, "{%s}ClassifiedTaxCategory" % cac)
            etree.SubElement(tax_cat, "{%s}ID" % cbc).text = "SR"
            etree.SubElement(tax_cat, "{%s}Percent" % cbc).text = f"{gst_rate:.2f}"
            ts = etree.SubElement(tax_cat, "{%s}TaxScheme" % cac)
            etree.SubElement(ts, "{%s}ID" % cbc).text = "GST"

            price = etree.SubElement(line, "{%s}Price" % cac)
            pa = etree.SubElement(price, "{%s}PriceAmount" % cbc)
            pa.text = f"{item.rate:.4f}"
            pa.set("currencyID", self.inv.currency)

    # ---------------------------------------------------------------------
    # Tax Total
    # ---------------------------------------------------------------------
    def _add_tax_total(self, inv):
        cbc = inv.nsmap["cbc"]
        cac = inv.nsmap["cac"]

        total_tax_amount = 0
        gst_rate = 0

        for tax in self.inv.taxes:
            if tax.charge_type in ("On Net Total", "On Previous Row Total"):
                total_tax_amount += float(tax.tax_amount or 0)
                if tax.rate:
                    gst_rate = float(tax.rate)

        tax_total = etree.SubElement(inv, "{%s}TaxTotal" % cac)

        ta = etree.SubElement(tax_total, "{%s}TaxAmount" % cbc)
        ta.text = f"{total_tax_amount:.2f}"
        ta.set("currencyID", self.inv.currency)

        sub = etree.SubElement(tax_total, "{%s}TaxSubtotal" % cac)
        tb = etree.SubElement(sub, "{%s}TaxableAmount" % cbc)
        tb.text = f"{self.inv.net_total:.2f}"
        tb.set("currencyID", self.inv.currency)

        tsa = etree.SubElement(sub, "{%s}TaxAmount" % cbc)
        tsa.text = f"{total_tax_amount:.2f}"
        tsa.set("currencyID", self.inv.currency)

        tc = etree.SubElement(sub, "{%s}TaxCategory" % cac)
        etree.SubElement(tc, "{%s}ID" % cbc).text = "SR"
        etree.SubElement(tc, "{%s}Percent" % cbc).text = f"{gst_rate:.2f}"

        ts = etree.SubElement(tc, "{%s}TaxScheme" % cac)
        etree.SubElement(ts, "{%s}ID" % cbc).text = "GST"

    # ---------------------------------------------------------------------
    # Monetary Totals
    # ---------------------------------------------------------------------
    def _add_totals(self, inv):
        cbc = inv.nsmap["cbc"]
        cac = inv.nsmap["cac"]

        total_el = etree.SubElement(inv, "{%s}LegalMonetaryTotal" % cac)

        le = etree.SubElement(total_el, "{%s}LineExtensionAmount" % cbc)
        le.text = f"{self.inv.total:.2f}"
        le.set("currencyID", self.inv.currency)

        te = etree.SubElement(total_el, "{%s}TaxExclusiveAmount" % cbc)
        te.text = f"{self.inv.net_total:.2f}"
        te.set("currencyID", self.inv.currency)

        ti = etree.SubElement(total_el, "{%s}TaxInclusiveAmount" % cbc)
        ti.text = f"{self.inv.grand_total:.2f}"
        ti.set("currencyID", self.inv.currency)

        pa = etree.SubElement(total_el, "{%s}PayableAmount" % cbc)
        pa.text = f"{self.inv.grand_total:.2f}"
        pa.set("currencyID", self.inv.currency)


def validate_doc(doc, event):
    """Validate the Sales Invoice form."""
    for tax_row in doc.taxes:
        if tax_row.charge_type == "On Item Quantity":
            frappe.msgprint(
                _("{0} row #{1}: Type '{2}' is not supported in e-invoice").format(
                    _(doc.meta.get_label("taxes")), tax_row.idx, _(tax_row.charge_type)
                ),
                alert=True,
                indicator="orange",
            )

    for ps in doc.payment_schedule:
        if ps.discount_date and date_diff(ps.discount_date, doc.posting_date) < 0:
            frappe.msgprint(
                _("{0} row #{1}: Discount Date should be after Posting Date").format(
                    _(doc.meta.get_label("payment_schedule")), ps.idx
                ),
                alert=True,
                indicator="orange",
            )

    validate_einvoice(doc)


def validate_einvoice(doc: SalesInvoice):
    doc.e_invoice_is_correct = 0
    doc.validation_errors = ""

    # Generate XML
    try:
        xml_bytes = get_peppol_xml(doc)
        xml_string = xml_bytes.decode("utf-8")
    except Exception as e:
        doc.validation_errors = _("Cannot create E Invoice: {0}").format(str(e))
        return

    # XSD validation (structural UBL 2.1)
    try:
        xsd_errors = validate_invoice_xsd(xml_string)
    except Exception as e:
        doc.validation_errors = _("Cannot validate E Invoice XSD: {0}").format(str(e))
        return

    if xsd_errors:
        doc.validation_errors = "\n".join(xsd_errors)
        return

    # Schematron validation (EN16931 + Peppol + SG Billing 3.0)
    try:
        sch_errors = get_peppol_schematron_errors(xml_string)
    except Exception as e:
        doc.validation_errors = _("Cannot validate E Invoice Schematron: {0}").format(str(e))
        return

    if sch_errors:
        doc.validation_errors = "\n\n".join(sch_errors)
    else:
        doc.e_invoice_is_correct = 1