const DOCTYPE = "Sales Order";

const core_onload = frappe.listview_settings[DOCTYPE].onload;

frappe.listview_settings[DOCTYPE].onload = async function (list_view) {
	core_onload(list_view);
	transaction_parser.create_transaction_parser_dialog(DOCTYPE, list_view); // eslint-disable-line no-undef
};
