import json
import os
import unittest
from decimal import Decimal
from unittest.mock import patch

from app.payments import create_khqr_payment


class PaymentPayloadTests(unittest.TestCase):
    def test_khr_amount_is_serialized_as_whole_riel(self):
        with patch("app.payments.httpx.post") as mock_post:
            mock_post.return_value.json.return_value = {"qr": "sample"}
            mock_post.return_value.raise_for_status.return_value = None
            with patch.dict(
                os.environ,
                {"PAY_ID_CLIENT": "client", "PAY_SECRET_KEY": "secret"},
            ), patch(
                "app.payments.PAYMENT_GATEWAY_BASE_URL",
                "https://gateway.example",
            ):
                reference, result = create_khqr_payment(
                    Decimal("106000"), "KHR", reference="order-reference"
                )

        sent_body = json.loads(mock_post.call_args.kwargs["content"])
        self.assertEqual(reference, "order-reference")
        self.assertEqual(result, {"qr": "sample"})
        self.assertEqual(sent_body["amount"], 106000)
        self.assertIsInstance(sent_body["amount"], int)
        self.assertEqual(sent_body["currency"], "KHR")


if __name__ == "__main__":
    unittest.main()
