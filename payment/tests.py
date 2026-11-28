from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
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

    @patch("payment.views.async_task")
    @patch("payment.views.stripe.checkout.Session.retrieve")
    def test_payment_success_endpoint_marks_paid(self, mock_retrieve, mock_async_task):
        payment = Payment.objects.create(
            status=Payment.Status.PENDING,
            type=Payment.Type.PAYMENT,
            borrowing=self.borrowing,
            session_url="https://checkout.stripe.com/c/pay/cs_test_paid",
            session_id="cs_test_paid",
            money_to_pay=Decimal("6.00"),
        )
        mock_retrieve.return_value = SimpleNamespace(payment_status="paid")

        res = self.client.get(PAYMENT_SUCCESS_URL, {"session_id": "cs_test_paid"})

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        mock_async_task.assert_called_once()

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
        self.assertEqual(len(res.data), 1)
