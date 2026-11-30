"""Controles transversales: entradas inválidas, caídas de la base de datos y fuerza bruta sobre el panel."""
import logging

from django.db import InterfaceError, OperationalError
from django.http import HttpResponse, HttpResponseBadRequest
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import exception_handler

registro = logging.getLogger("paceno")


class RechazarCaracterNulo:
    """PostgreSQL no admite el carácter NUL en textos: en la ruta o la consulta provocaba un error 500."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        valores = [request.path_info]
        for clave, lista in request.GET.lists():
            valores.append(clave)
            valores.extend(lista)
        if any("\x00" in v for v in valores):
            return HttpResponseBadRequest("Solicitud no válida.", content_type="text/plain; charset=utf-8")
        return self.get_response(request)


def manejar_excepcion(exc, contexto):
    if isinstance(exc, (OperationalError, InterfaceError)):
        registro.error("Base de datos no disponible", exc_info=exc)
        return Response(
            {"detail": "El servicio no está disponible en este momento. Inténtalo de nuevo en unos minutos."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": "30"},
        )
    return exception_handler(exc, contexto)


class AccesoPanelThrottle(SimpleRateThrottle):
    """Cuenta cada envío del formulario de ingreso, por dirección IP (respeta NUM_PROXIES)."""

    scope = "panel_acceso"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def limitar_ingreso_al_panel(vista):
    def envoltura(request, *args, **kwargs):
        if request.method == "POST" and not AccesoPanelThrottle().allow_request(request, None):
            return HttpResponse(
                "Demasiados intentos de ingreso. Espere un rato antes de volver a intentarlo.",
                status=429, content_type="text/plain; charset=utf-8",
            )
        return vista(request, *args, **kwargs)

    return envoltura
