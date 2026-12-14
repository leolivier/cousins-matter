"""AppConfig for django-verify-email.

The package's ``increase_count`` post_save receiver unconditionally creates a
``LinkCounter`` for every new user. A ``LinkCounter`` row can outlive its member
(member deleted outside the ORM cascade, e.g. imported from a v1 database);
when PostgreSQL later hands that member id to a new member, the ``create()``
hits the ``requester_id`` unique constraint and creating the member 500s.
"""

from verify_email.apps import VerifyEmailConfig as BaseVerifyEmailConfig


def ensure_link_counter(sender, instance, created, **kwargs):
  """Create the member's verify-email counter, adopting a leftover row."""
  if not created:
    return
  from verify_email.models import LinkCounter

  LinkCounter.objects.update_or_create(requester=instance, defaults={"sent_count": 1})


class VerifyEmailConfig(BaseVerifyEmailConfig):
  default_auto_field = "django.db.models.BigAutoField"

  def ready(self):
    from django.contrib.auth import get_user_model
    from django.db.models.signals import post_save

    from verify_email.signals import increase_count, save_count

    super().ready()
    user_model = get_user_model()
    post_save.disconnect(increase_count, sender=user_model)
    post_save.connect(
      ensure_link_counter,
      sender=user_model,
      dispatch_uid="core.verify_email_app.ensure_link_counter",
    )
    # save_count saves the counter: reconnect it after ours so it finds it.
    post_save.disconnect(save_count, sender=user_model)
    post_save.connect(save_count, sender=user_model)
