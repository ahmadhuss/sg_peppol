import os
from pathlib import Path

from lxml import etree
from saxonche import PySaxonProcessor

# Folder where this file lives (…/sg_peppol/sg_peppol/schematron)
BASE_DIR = Path(__file__).parent


def run_schematron_xsl(xsl_name: str, xml_string: str) -> list[str]:
    """Run a compiled Schematron XSLT against the given invoice XML.

    Returns a list of human-readable error messages.
    """
    stylesheet_path = BASE_DIR / xsl_name
    errors: list[str] = []

    if not stylesheet_path.is_file():
        # Extra safety: easier to debug if path is wrong
        raise FileNotFoundError(f"Schematron XSL not found: {stylesheet_path}")

    with PySaxonProcessor(license=False) as proc:
        xslt30 = proc.new_xslt30_processor()

        # Parse XML into Saxon's XDM
        input_node = proc.parse_xml(xml_text=xml_string)

        # Compile the Schematron XSL stylesheet (same as eu_einvoice)
        executable = xslt30.compile_stylesheet(
            stylesheet_file=str(stylesheet_path)
        )

        # Run it: result is SVRL XML as string
        svrl_str = executable.transform_to_string(xdm_node=input_node)

    # Parse SVRL and extract failed-assert messages
    root = etree.fromstring(svrl_str.encode("utf-8"))
    ns = {"svrl": "http://purl.oclc.org/dsdl/svrl"}

    for failed in root.findall(".//svrl:failed-assert", ns):
        text = failed.findtext("svrl:text", default="", namespaces=ns)
        if not text:
            continue
        text = text.strip()
        location = failed.get("location", "")

        if location:
            pretty = f"{text}\nLocation: {location}"
        else:
            pretty = text

        errors.append(pretty)

    return errors


def get_peppol_schematron_errors(xml_string: str) -> list[str]:
    """Run all relevant SG Peppol BIS Billing 3.0 schemas and collect errors."""
    all_errors: list[str] = []

    for xsl in [
        "SG-Subset-CEN-EN16931-UBL.xsl",
        "SG-Subset-PEPPOL-EN16931-UBL.xsl",
        "SG-Billing3-UBL.xsl",
    ]:
        all_errors.extend(run_schematron_xsl(xsl, xml_string))

    return all_errors