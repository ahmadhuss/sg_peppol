import os
from lxml import etree
import frappe


def validate_invoice_xsd(xml_string: str) -> list[str]:
    """Validate given SG Peppol invoice XML against UBL-Invoice-2.1.xsd.

    Returns a list of error messages. Empty list = structurally valid.
    """
    base_path = frappe.get_app_path("sg_peppol", "xsd", "ubl_xsd")
    xsd_path = os.path.join(base_path, "maindoc", "UBL-Invoice-2.1.xsd")

    # Parser that knows how to resolve relative imports from the XSD
    parser = etree.XMLParser(remove_blank_text=True)
    with open(xsd_path, "rb") as f:
        schema_doc = etree.parse(f, parser)

    schema = etree.XMLSchema(schema_doc)

    xml_doc = etree.fromstring(xml_string.encode("utf-8"), parser)

    errors: list[str] = []
    if not schema.validate(xml_doc):
        for e in schema.error_log:
            errors.append(str(e))
    return errors
