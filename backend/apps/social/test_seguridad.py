"""Pruebas de los controles de confidencialidad, integridad y disponibilidad añadidos para la defensa."""
import io
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.authtoken.models import Token

from apps.patrimonio.views import CategoriaViewSet
from config.seguridad import AccesoPanelThrottle

from .models import PerfilVisitante, Valoracion
from .tests import CLAVE, BaseSocial, registrar
from .throttles import AccesoThrottle, RegistroThrottle

User = get_user_model()


def foto(formato="JPEG", tamano=(800, 400), orientacion=None):
    exif = Image.Exif()
    exif[0x010F] = "TelefonoDePrueba"
    exif[0x8825] = {1: "S", 2: (16.0, 29.0, 44.0), 3: "W", 4: (68.0, 8.0, 1.0)}  # GPS
    if orientacion:
        exif[0x0112] = orientacion
    datos = io.BytesIO()
    Image.new("RGB", tamano, "red").save(datos, formato, exif=exif)
    return SimpleUploadedFile(f"casa.{formato.lower()}", datos.getvalue(), f"image/{formato.lower()}")


class ConfidencialidadTests(BaseSocial):
    def subir(self, campo, archivo):
        usuario, cliente = registrar("fotografa")
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ajustes = override_settings(MEDIA_ROOT=carpeta.name)
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        respuesta = cliente.patch("/api/cuentas/yo/", {campo: archivo}, format="multipart")
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return usuario, getattr(PerfilVisitante.objects.get(usuario=usuario), campo)

    def test_la_foto_se_guarda_sin_exif_ni_gps(self):
        for formato in ("JPEG", "PNG", "WEBP"):
            with self.subTest(formato=formato):
                User.objects.filter(username="fotografa").delete()
                _, guardada = self.subir("foto", foto(formato))
                with Image.open(guardada.path) as imagen:
                    self.assertEqual(imagen.format, formato)
                    self.assertEqual(dict(imagen.getexif()), {})

    def test_el_banner_se_guarda_sin_exif_y_respeta_la_orientacion(self):
        _, guardado = self.subir("banner", foto(tamano=(400, 800), orientacion=6))  # girada 90°
        with Image.open(guardado.path) as imagen:
            self.assertEqual(imagen.size, (800, 400))
            self.assertEqual(dict(imagen.getexif()), {})

    def test_el_nombre_de_la_foto_no_es_adivinable(self):
        usuario, guardada = self.subir("foto", foto())
        self.assertRegex(guardada.name, rf"^perfiles/usuario_{usuario.id}_[0-9a-f]{{32}}\.jpg$")

    def test_token_caducado_se_rechaza_y_el_ingreso_entrega_uno_nuevo(self):
        usuario, cliente = registrar("antigua")
        viejo = Token.objects.get(user=usuario).key
        Token.objects.filter(key=viejo).update(created=timezone.now() - timedelta(days=15))
        self.assertEqual(cliente.get("/api/cuentas/yo/").status_code, 401)
        self.assertFalse(Token.objects.filter(key=viejo).exists())
        r = cliente.post("/api/cuentas/acceso/", {"username": "antigua", "password": CLAVE}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotEqual(r.json()["token"], viejo)

    def test_un_token_propio_no_evita_el_limite_de_ingreso(self):
        registrar("victima")
        _, atacante = registrar("atacante")
        with patch.object(AccesoThrottle, "THROTTLE_RATES", {"social_acceso": "3/hour"}):
            codigos = [atacante.post("/api/cuentas/acceso/", {"username": "victima", "password": "mala"}, format="json").status_code for _ in range(5)]
        self.assertEqual(codigos, [400, 400, 400, 429, 429])

    def test_un_token_propio_no_evita_el_limite_de_registro(self):
        _, atacante = registrar("atacante")
        with patch.object(RegistroThrottle, "THROTTLE_RATES", {"social_registro": "2/hour"}):
            codigos = [atacante.post("/api/cuentas/registro/", {"username": f"spam{i}", "password": CLAVE}, format="json").status_code for i in range(3)]
        self.assertEqual(codigos, [201, 201, 429])

    def test_el_ingreso_al_panel_tiene_limite(self):
        User.objects.create_user("jefa", password=CLAVE, is_staff=True)
        with patch.object(AccesoPanelThrottle, "THROTTLE_RATES", {"panel_acceso": "3/hour"}):
            codigos = [self.client.post("/admin/login/", {"username": "jefa", "password": "mala"}).status_code for _ in range(4)]
            self.assertEqual(self.client.get("/admin/login/").status_code, 200)  # ver el formulario no cuenta
        self.assertEqual(codigos, [200, 200, 200, 429])

    def test_cabeceras_de_seguridad(self):
        r = self.anonimo.get("/api/categorias/")
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["Referrer-Policy"], "strict-origin-when-cross-origin")


class IntegridadTests(BaseSocial):
    def test_un_comentario_oculto_no_reaparece_borrando_y_republicando(self):
        autor, cliente = registrar("autor")
        url = f"/api/bienes/{self.plaza.id}/mi-valoracion/"
        cliente.put(url, {"estrellas": 1, "comentario": "Texto que se va a moderar"}, format="json")
        Valoracion.objects.filter(usuario=autor).update(comentario_oculto=True)
        self.assertEqual(cliente.delete(url).status_code, 409)
        cliente.put(url, {"estrellas": 2, "comentario": "Texto que se va a moderar"}, format="json")
        self.assertEqual(self.anonimo.get(f"/api/bienes/{self.plaza.id}/valoraciones/").json()["count"], 0)

    def test_entradas_anomalas_no_producen_error_500(self):
        casos = [
            "/api/bienes/?q=%00", "/api/bienes/?categoria=%C2%B2", "/api/perfiles/?q=a%00", "/api/perfiles/a%00/",
            f"/api/bienes/{self.plaza.id}/valoraciones/?page=999999999999999999999",
        ]
        for url in casos:
            with self.subTest(url=url):
                self.assertLess(self.anonimo.get(url).status_code, 500)
        for cuerpo in ([1, 2], {"username": "a\x00", "password": "b"}):
            with self.subTest(cuerpo=cuerpo):
                self.assertEqual(self.anonimo.post("/api/cuentas/acceso/", cuerpo, format="json").status_code, 400)


class DisponibilidadTests(BaseSocial):
    def test_base_de_datos_caida_responde_503_y_queda_registrado(self):
        with patch.object(CategoriaViewSet, "get_queryset", side_effect=OperationalError("sin conexión")):
            with self.assertLogs("paceno", level="ERROR"):
                r = self.anonimo.get("/api/categorias/")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r["Retry-After"], "30")
        self.assertIn("no está disponible", r.json()["detail"])
