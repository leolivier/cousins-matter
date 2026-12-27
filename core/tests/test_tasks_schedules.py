from unittest.mock import patch

from django.test import TestCase
from django_q.models import Schedule

from core.services import QHEALTH_HEARTBEAT_KEY, QHEALTH_HEARTBEAT_TTL, q_heartbeat
from core.tasks_schedules import remove_obsolete_backup_schedule, setup_q_heartbeat_schedule


class QHeartbeatTests(TestCase):
  def test_q_heartbeat_writes_redis_key_with_ttl(self):
    with patch("core.services.redis_client") as mock_redis:
      q_heartbeat()
    mock_redis.set.assert_called_once_with(QHEALTH_HEARTBEAT_KEY, "1", ex=QHEALTH_HEARTBEAT_TTL)

  def test_schedule_is_registered_once_per_minute(self):
    setup_q_heartbeat_schedule()
    setup_q_heartbeat_schedule()
    schedule = Schedule.objects.get(name="Django-Q heartbeat")
    self.assertEqual(schedule.func, "core.services.q_heartbeat")
    self.assertEqual(schedule.schedule_type, Schedule.MINUTES)
    self.assertEqual(schedule.minutes, 1)
    self.assertEqual(schedule.repeats, -1)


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
