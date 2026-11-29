import stripe
from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from payment.models import Payment
from payment.serializers import PaymentSerializer
from payment.stripe_helper import fulfill_checkout_session

stripe.api_key = settings.STRIPE_SECRET_KEY


class PaymentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Payment.objects.select_related(
        "borrowing", "borrowing__book", "borrowing__user"
    )
    serializer_class = PaymentSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        queryset = super().get_queryset()
        if not self.request.user.is_staff:
            queryset = queryset.filter(borrowing__user=self.request.user)
        return queryset

    @extend_schema(
        summary="Stripe Checkout webhook",
        description=(
            "Receives signed webhook events from Stripe "
            "(`checkout.session.completed`), "
            "verifies the `Stripe-Signature` header, "
            "marks the Payment as PAID, "
            "and dispatches a Telegram notification."
        ),
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        methods=["POST"],
        detail=False,
        url_path="webhook",
        permission_classes=(AllowAny,),
        authentication_classes=(),
    )
    def webhook(self, request):
        payload = request.body
        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")

        try:
            event = stripe.Webhook.construct_event(
                payload=payload,
                sig_header=sig_header,
                secret=settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.SignatureVerificationError):
            return Response(
                {"detail": "Invalid webhook payload or signature."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if event["type"] == "checkout.session.completed":
            session = event["data"]["object"]
            if session.get("payment_status") == "paid":
                fulfill_checkout_session(session["id"])

        return Response({"status": "ok"}, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Stripe Checkout success redirect",
        description=(
            "Read-only UX landing page after Stripe Checkout redirect. "
            "Displays the payment status without mutating database state "
            "(payment confirmation is handled by the Stripe webhook)."
        ),
        parameters=[
            OpenApiParameter(
                name="session_id",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=True,
                description="Stripe Checkout Session ID "
                "returned in the redirect URL.",
            ),
        ],
        responses={200: PaymentSerializer},
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="success",
        permission_classes=(AllowAny,),
    )
    def success(self, request):
        session_id = request.query_params.get("session_id")
        if not session_id:
            return Response(
                {"detail": "session_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment = get_object_or_404(Payment, session_id=session_id)
        serializer = self.get_serializer(payment)
        return Response(
            {
                "detail": (
                    "Thank you! Your checkout session was completed. "
                    "Payment confirmation is processed via Stripe webhook."
                ),
                "payment": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        summary="Handle cancelled Stripe payment",
        description=(
            "Callback endpoint for Stripe Checkout cancel redirect. "
            "Informs the user that payment is paused."
        ),
    )
    @action(
        methods=["GET"],
        detail=False,
        url_path="cancel",
        permission_classes=(AllowAny,),
    )
    def cancel(self, request):
        return Response(
            {
                "detail": (
                    "Payment was cancelled or paused. "
                    "The payment session remains available for 24 hours."
                )
            },
            status=status.HTTP_200_OK,
        )
