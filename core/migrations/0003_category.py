from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0002_activitylog")]

    operations = [
        migrations.CreateModel(
            name="Category",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, verbose_name="Nama kategori")),
                ("name_key", models.CharField(editable=False, max_length=300, unique=True)),
                ("is_archived", models.BooleanField(default=False, verbose_name="Diarsipkan")),
            ],
            options={"verbose_name": "kategori", "verbose_name_plural": "kategori", "ordering": ("name", "pk")},
        ),
    ]
