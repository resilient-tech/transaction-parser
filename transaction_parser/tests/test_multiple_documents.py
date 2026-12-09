import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from transaction_parser.tests.test_sales_order import SAMPLE_DATA
from transaction_parser.transaction_parser import _parse
from transaction_parser.transaction_parser.ai_integration.parser import AIParser
from transaction_parser.transaction_parser.controllers.sales_order import SalesOrder

PACKAGE = "transaction_parser.transaction_parser"


def get_document(document_number, **fields):
    document = json.loads(json.dumps(SAMPLE_DATA), object_hook=frappe._dict)
    document.update(document_number=document_number, **fields)
    return document


def get_unknown_company_document(document_number):
    document = get_document(document_number)
    document.vendor.name = "Unknown Company"
    document.buyer.billing.name = "Unknown Customer"
    document.buyer.shipping.name = "Unknown Customer"
    return document


class TestMultipleDocuments(FrappeTestCase):
    def setUp(self):
        self.file = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": "multiple_orders.csv",
                "content": b"order,quantity\nPO-MULTI-1,1\nPO-MULTI-2,1",
                "is_private": 1,
            }
        ).insert(ignore_permissions=True)

    def tearDown(self):
        frappe.db.rollback()

    def test_get_documents_normalizes_response_shapes(self):
        document = frappe._dict(document_number="PO-1")

        self.assertEqual(
            AIParser.get_documents(frappe._dict(documents=[document])), [document]
        )
        self.assertEqual(AIParser.get_documents([document]), [document])
        self.assertEqual(AIParser.get_documents(document), [document])

    @patch(f"{PACKAGE}.controllers.transaction.FileProcessor")
    @patch(f"{PACKAGE}.controllers.transaction.AIParser")
    def test_creates_one_document_per_order(self, mock_ai_parser, mock_file_processor):
        mock_ai_parser.return_value.parse.return_value = [
            get_document("PO-MULTI-1"),
            get_document("PO-MULTI-2"),
        ]

        controller = SalesOrder(company="_Test Company", party="_Test TP Customer")
        docs = [
            controller.create_document(data) for data in controller.parse([self.file])
        ]

        self.assertEqual([doc.po_no for doc in docs], ["PO-MULTI-1", "PO-MULTI-2"])
        self.assertCountEqual(
            frappe.get_all(
                "File",
                filters={
                    "file_url": self.file.file_url,
                    "attached_to_doctype": "Sales Order",
                },
                pluck="attached_to_name",
            ),
            [doc.name for doc in docs],
        )

    def test_multiple_files_merge_documents_by_number(self):
        primary = [
            get_document("PO-A", currency=None),
            get_document("PO-B", currency=None),
        ]
        secondary = [get_document("PO-C"), get_document("PO-A", currency="CHF")]

        documents = self.parse_multiple_files(primary, secondary)

        self.assertEqual([doc.document_number for doc in documents], ["PO-A", "PO-B"])
        self.assertEqual(documents[0].currency, "CHF")
        self.assertIsNone(documents[1].currency)

    def test_multiple_files_merge_single_documents_without_number(self):
        documents = self.parse_multiple_files(
            [get_document("PO-A", currency=None)],
            [get_document(None, currency="CHF")],
        )

        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0].document_number, "PO-A")
        self.assertEqual(documents[0].currency, "CHF")

    @patch(f"{PACKAGE}.email_failure")
    @patch(f"{PACKAGE}.enqueue_notification")
    @patch(f"{PACKAGE}.get_controller", return_value=SalesOrder)
    @patch(f"{PACKAGE}.controllers.transaction.FileProcessor")
    @patch(f"{PACKAGE}.controllers.transaction.AIParser")
    def test_failed_document_does_not_block_others(
        self,
        mock_ai_parser,
        mock_file_processor,
        mock_get_controller,
        mock_notification,
        mock_email_failure,
    ):
        mock_ai_parser.return_value.parse.return_value = [
            get_unknown_company_document("PO-MULTI-FAIL"),
            get_document("PO-MULTI-OK"),
        ]

        _parse(
            country="Other",
            transaction="Sales Order",
            file_urls=self.file.file_url,
            party="_Test TP Customer",
        )

        self.assertFalse(frappe.db.exists("Sales Order", {"po_no": "PO-MULTI-FAIL"}))
        self.assertTrue(frappe.db.exists("Sales Order", {"po_no": "PO-MULTI-OK"}))
        self.assertEqual(mock_notification.call_count, 2)
        mock_email_failure.assert_called_once()

    def parse_multiple_files(self, primary, secondary):
        controller = SalesOrder()
        controller.initialize()
        controller.files = ["primary", "secondary"]

        with patch.object(
            SalesOrder, "_parse_single_file", side_effect=[primary, secondary]
        ):
            return controller._parse_file_content()
