from django.db import migrations

PRIVACY_URL_SUFFIX = "/about/privacy-policy/"


def delete_tenant_privacy_pages(apps, schema_editor):
  """Drop the per-family privacy pages: the policy is platform-level now."""
  FlatPage = apps.get_model("pages", "FlatPage")
  db = schema_editor.connection.alias
  FlatPage.objects.using(db).filter(url__endswith=PRIVACY_URL_SUFFIX).delete()


class Migration(migrations.Migration):
  dependencies = [
    ("pages", "0004_tenant"),
  ]

  operations = [
    # irreversible: the rows held family-specific content and their replacement
    # is the platform policy (PRIVACY_URL)
    migrations.RunPython(delete_tenant_privacy_pages, migrations.RunPython.noop),
  ]
