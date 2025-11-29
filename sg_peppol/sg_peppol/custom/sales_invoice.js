frappe.ui.form.on("Sales Invoice", {
	refresh: function (frm) {
		frm.trigger("add_einvoice_button");
	},
	add_einvoice_button: function (frm) {
		frm.page.add_menu_item(__("Download eInvoice"), () => {
			window.open(
				`/api/method/sg_peppol.sg_peppol.custom.sales_invoice.download_peppol_xml?invoice_id=${encodeURIComponent(
					frm.doc.name
				)}`,
				"_blank"
			);
		});
	},
});
