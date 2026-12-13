from django.test import SimpleTestCase


class HalamanBerandaTests(SimpleTestCase):
    def test_beranda_menampilkan_layout_dasar(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sistem Kasir POS UMKM")
        self.assertContains(response, '<html lang="id">')


class KonfigurasiDatabaseTests(SimpleTestCase):
    def test_database_dikonfigurasi_menggunakan_mariadb(self):
        from django.conf import settings

        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.mysql")
