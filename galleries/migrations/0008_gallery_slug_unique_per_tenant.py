from django.conf import settings
from django.db import migrations, models


def dedupe_gallery_slugs(apps, schema_editor):
  """Give every duplicated slug a unique suffix before the new constraint lands.

  Duplicates were possible when the galleries had different parents (the previous rule) or
  when the slug was set explicitly; both make the flat gallery URL ambiguous.
  """
  Gallery = apps.get_model("galleries", "Gallery")
  db = schema_editor.connection.alias
  galleries = list(Gallery.objects.using(db).order_by("tenant_id", "id"))
  # every slug of the table is taken, including those of the rows not visited yet
  taken = {(g.tenant_id, g.slug) for g in galleries}
  kept = set()
  for gallery in galleries:
    key = (gallery.tenant_id, gallery.slug)
    if key not in kept:
      kept.add(key)
      continue
    base = gallery.slug[:67]  # slug max_length is 70: keep room for the "-<n>" suffix
    n = 2
    while (gallery.tenant_id, f"{base}-{n}") in taken:
      n += 1
    gallery.slug = f"{base}-{n}"
    gallery.save(using=db, update_fields=["slug"])
    taken.add((gallery.tenant_id, gallery.slug))
    print(f"galleries: duplicate slug {base!r} renamed to {gallery.slug!r} (gallery {gallery.pk})")


class Migration(migrations.Migration):
  dependencies = [
    ("galleries", "0007_tenant"),
    ("tenants", "0012_rls_tenant_export"),
    migrations.swappable_dependency(settings.AUTH_USER_MODEL),
  ]

  operations = [
    migrations.RunPython(dedupe_gallery_slugs, migrations.RunPython.noop),
    migrations.RemoveConstraint(
      model_name="gallery",
      name="slugs must be unique inside a parent gallery",
    ),
    migrations.RemoveIndex(
      model_name="gallery",
      name="galleries_g_tenant__148567_idx",
    ),
    migrations.AddConstraint(
      model_name="gallery",
      constraint=models.UniqueConstraint(fields=("tenant", "slug"), name="slugs must be unique inside a tenant"),
    ),
  ]
