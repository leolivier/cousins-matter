from django.db import migrations


def backfill_verified_email_addresses(apps, schema_editor):
  """Give every active member a verified allauth EmailAddress so mandatory
  email verification does not lock out existing accounts after the upgrade."""
  Member = apps.get_model("members", "Member")
  EmailAddress = apps.get_model("account", "EmailAddress")
  for member in Member.objects.filter(is_active=True).exclude(email="").iterator():
    email = member.email.lower()
    existing = EmailAddress.objects.filter(user_id=member.pk, email=email).first()
    if existing:
      existing.verified = True
      existing.primary = True
      existing.save(update_fields=["verified", "primary"])
    else:
      EmailAddress.objects.filter(user_id=member.pk, primary=True).update(primary=False)
      EmailAddress.objects.create(user_id=member.pk, email=email, primary=True, verified=True)


class Migration(migrations.Migration):
  dependencies = [
    ("members", "0022_alter_member_avatar"),
    ("account", "0009_emailaddress_unique_primary_email"),
  ]

  operations = [
    migrations.RunPython(backfill_verified_email_addresses, migrations.RunPython.noop),
  ]
