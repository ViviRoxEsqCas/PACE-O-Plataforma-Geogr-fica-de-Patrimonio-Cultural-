"""Token con caducidad para las cuentas de visitante."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import AuthenticationFailed


def vencido(token) -> bool:
    return timezone.now() - token.created >= timedelta(days=settings.SOCIAL_TOKEN_DIAS)


def token_vigente(usuario) -> Token:
    """Devuelve el token de la cuenta; si caducó, lo reemplaza por uno nuevo."""
    token, _ = Token.objects.get_or_create(user=usuario)
    if vencido(token):
        token.delete()
        token = Token.objects.create(user=usuario)
    return token


class TokenConCaducidad(TokenAuthentication):
    def authenticate_credentials(self, key):
        usuario, token = super().authenticate_credentials(key)
        if vencido(token):
            token.delete()
            raise AuthenticationFailed("La sesión caducó. Vuelva a ingresar.")
        return usuario, token
