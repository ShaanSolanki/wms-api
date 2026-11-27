from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from warehouse.permissions import IsAdmin

from .models import User
from .serializers import (
    CreateUserSerializer,
    LoginSerializer,
    ResetPasswordSerializer,
    UpdateUserSerializer,
    UserSerializer,
)


def revoke_refresh_tokens(user: User) -> None:
    """Blacklist every refresh token of `user`, so they cannot get new access tokens."""
    for token in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=token)


class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"  # Slows password guessing; rate in settings.


class MeView(APIView):
    @extend_schema(responses=UserSerializer)
    def get(self, request):
        return Response(UserSerializer(request.user).data)


class LogoutView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        request={"application/json": {"type": "object", "properties": {"refresh": {"type": "string"}}}},
        responses={204: None},
    )
    def post(self, request):
        try:
            RefreshToken(request.data.get("refresh", "")).blacklist()
        except TokenError:
            pass  # Already invalid; logging out is still a success.
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAdmin]
    queryset = User.objects.order_by("username")

    def get_serializer_class(self):
        return CreateUserSerializer if self.request.method == "POST" else UserSerializer

    def create(self, request, *args, **kwargs):
        serializer = CreateUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class UserDetailView(generics.RetrieveUpdateAPIView):
    """PATCH role / is_active / names. Guards stop admins locking everyone out."""

    permission_classes = [IsAdmin]
    queryset = User.objects.all()
    http_method_names = ["get", "patch"]

    def get_serializer_class(self):
        return UpdateUserSerializer if self.request.method == "PATCH" else UserSerializer

    def update(self, request, *args, **kwargs):
        user = self.get_object()
        serializer = UpdateUserSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_role = serializer.validated_data.get("role", user.role)
        new_active = serializer.validated_data.get("is_active", user.is_active)
        loses_admin = user.role == User.Role.ADMIN and user.is_active and (new_role != User.Role.ADMIN or not new_active)

        with transaction.atomic():
            if loses_admin:
                if user.pk == request.user.pk:
                    raise serializers.ValidationError(
                        {"non_field_errors": ["You cannot remove your own admin access."]}
                    )
                other_admins = (
                    User.objects.select_for_update()
                    .filter(role=User.Role.ADMIN, is_active=True)
                    .exclude(pk=user.pk)
                )
                if not other_admins.exists():
                    raise serializers.ValidationError(
                        {"non_field_errors": ["At least one active admin must remain."]}
                    )
            serializer.save()
            if not new_active:
                revoke_refresh_tokens(user)
        return Response(UserSerializer(user).data)


class ResetPasswordView(APIView):
    permission_classes = [IsAdmin]

    @extend_schema(request=ResetPasswordSerializer, responses={204: None})
    def post(self, request, pk: int):
        user = generics.get_object_or_404(User, pk=pk)
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        password = serializer.validated_data["password"]
        try:
            validate_password(password, user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})
        user.set_password(password)
        user.save(update_fields=["password"])
        revoke_refresh_tokens(user)  # Old sessions must log in again with the new password.
        return Response(status=status.HTTP_204_NO_CONTENT)
