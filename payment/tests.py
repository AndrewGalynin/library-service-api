from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
import stripe
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from book.models import Book
from borrowing.models import Borrowing
from payment.models import Payment
from payment.stripe_helper import calculate_fine_amount, create_stripe_session

PAYMENTS_URL = reverse("payment:payment-list")
PAYMENT_WEBHOOK_URL = reverse("payment:payment-webhook")
PAYMENT_SUCCESS_URL = reverse("payment:payment-success")
PAYMENT_CANCEL_URL = reverse("payment:payment-cancel")


class PaymentApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="payer@library.com",
            first_name="Max",
            last_name="Payne",
            password="Password123",
        )
        self.book = Book.objects.create(
            title="Clean Code",
            author="Robert C. Martin",
            cover=Book.CoverType.HARD,
            inventory=4,
            daily_fee=Decimal("2.00"),
        )
        self.borrowing = Borrowing.objects.create(
            user=self.user,
            book=self.book,
            expected_return_date=timezone.now().date() + timedelta(days=3),
        )

    @patch("payment.stripe_helper.stripe.checkout.Session.create")
    def test_create_stripe_session_creates_pending_payment(self, mock_create):
        mock_create.return_value = SimpleNamespace(
            id="cs_test_12345",
            url="https://checkout.stripe.com/c/pay/cs_test_12345",
        )
        factory = RequestFactory()
        request = factory.post("/api/borrowings/")

        payment = create_stripe_session(
            borrowing=self.borrowing,
            request=request,
            payment_type=Payment.Type.PAYMENT,
        )

        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(payment.session_id, "cs_test_12345")
        self.assertEqual(payment.money_to_pay, Decimal("6.00"))

    def test_calculate_fine_amount_overdue(self):
        self.borrowing.expected_return_date = timezone.now().date() - timedelta(days=2)
        self.borrowing.actual_return_date = timezone.now().date()

        fine = calculate_fine_amount(self.borrowing)
        self.assertEqual(fine, Decimal("8.00"))

    @patch("payment.stripe_helper.async_task")
    @patch("payment.views.stripe.Webhook.construct_event")
    def test_stripe_webhook_marks_payment_paid(
        self, mock_construct_event, mock_async_task
    ):
        payment = Payment.objects.create(
            status=Payment.Status.PENDING,
            type=Payment.Type.PAYMENT,
            borrowing=self.borrowing,
            session_url="https://checkout.stripe.com/c/pay/cs_test_webhook",
            session_id="cs_test_webhook",
            money_to_pay=Decimal("6.00"),
        )
        mock_construct_event.return_value = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_webhook",
                    "payment_status": "paid",
                }
            },
        }

        res = self.client.post(
            PAYMENT_WEBHOOK_URL,
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="t=123,v1=valid_sig",
        )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        mock_async_task.assert_called_once()

    @patch("payment.views.stripe.Webhook.construct_event")
    def test_stripe_webhook_invalid_signature_fails(self, mock_construct_event):
        mock_construct_event.side_effect = stripe.SignatureVerificationError(
            "Invalid signature", "sig_header"
        )

        res = self.client.post(
            PAYMENT_WEBHOOK_URL,
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="invalid",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_payment_success_endpoint_is_read_only(self):
        payment = Payment.objects.create(
            status=Payment.Status.PENDING,
            type=Payment.Type.PAYMENT,
            borrowing=self.borrowing,
            session_url="https://checkout.stripe.com/c/pay/cs_test_readonly",
            session_id="cs_test_readonly",
            money_to_pay=Decimal("6.00"),
        )

        res = self.client.get(PAYMENT_SUCCESS_URL, {"session_id": "cs_test_readonly"})

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PENDING)

    def test_payment_cancel_endpoint(self):
        res = self.client.get(PAYMENT_CANCEL_URL)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("detail", res.data)

    def test_list_payments_authenticated_user(self):
        Payment.objects.create(
            status=Payment.Status.PENDING,
            type=Payment.Type.PAYMENT,
            borrowing=self.borrowing,
            session_url="https://checkout.stripe.com/c/pay/cs_test_list",
            session_id="cs_test_list",
            money_to_pay=Decimal("6.00"),
        )
        self.client.force_authenticate(user=self.user)
        res = self.client.get(PAYMENTS_URL)

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.data["results"]), 1)
