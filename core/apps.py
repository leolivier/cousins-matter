from django.apps import AppConfig
from django.db.models.signals import post_migrate
from django.utils.translation import gettext_lazy as _


def setup_notification_schedules_handler(sender, **kwargs):
  """
  Signal handler to setup notification schedules after migration.
  """
  from .tasks_schedules import (
    remove_obsolete_backup_schedule,
    setup_gallery_zip_cleanup_schedule,
    setup_notification_schedules,
    setup_q_heartbeat_schedule,
  )

  setup_notification_schedules()
  setup_gallery_zip_cleanup_schedule()
  setup_q_heartbeat_schedule()
  remove_obsolete_backup_schedule()


class CousinsMatterConfig(AppConfig):
  default_auto_field = "django.db.models.BigAutoField"
  name = "core"
  verbose_name = _("Cousins Matter!")

  def ready(self):
    post_migrate.connect(setup_notification_schedules_handler, sender=self)
