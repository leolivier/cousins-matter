from django.test import TestCase
from django_q.models import Schedule

from core.tasks_schedules import remove_obsolete_backup_schedule


class RemoveObsoleteBackupScheduleTests(TestCase):
  def test_removes_the_old_qcluster_backup_schedule_only(self):
    Schedule.objects.create(
      name="Daily database backup",
      func="core.backup.enqueue_backup",
      schedule_type=Schedule.DAILY,
      repeats=-1,
    )
    Schedule.objects.create(
      name="Daily Notifications",
      func="core.tasks.process_batched_notifications",
      schedule_type=Schedule.DAILY,
      repeats=-1,
    )
    remove_obsolete_backup_schedule()
    self.assertFalse(Schedule.objects.filter(func="core.backup.enqueue_backup").exists())
    self.assertTrue(Schedule.objects.filter(name="Daily Notifications").exists())
