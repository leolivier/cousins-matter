from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django_q.models import Schedule

from core.tasks_schedules import next_backup_run, setup_backup_schedule

PARIS = ZoneInfo("Europe/Paris")


class NextBackupRunTests(SimpleTestCase):
  def test_before_the_hour_runs_today(self):
    now = datetime(2026, 11, 28, 2, 30, tzinfo=PARIS)
    self.assertEqual(next_backup_run(3, now), datetime(2026, 11, 28, 3, 0, tzinfo=PARIS))

  def test_at_the_hour_runs_now(self):
    now = datetime(2026, 11, 28, 3, 0, tzinfo=PARIS)
    self.assertEqual(next_backup_run(3, now), now)

  def test_after_the_hour_runs_tomorrow(self):
    now = datetime(2026, 11, 28, 4, 0, tzinfo=PARIS)
    self.assertEqual(next_backup_run(3, now), datetime(2026, 11, 29, 3, 0, tzinfo=PARIS))

  def test_midnight_hour(self):
    now = datetime(2026, 11, 28, 0, 0, tzinfo=PARIS)
    self.assertEqual(next_backup_run(0, now), now)


class SetupBackupScheduleTests(TestCase):
  def setUp(self):
    Schedule.objects.filter(name="Daily database backup").delete()

  def test_creates_a_daily_schedule_at_the_configured_hour(self):
    with patch("sys.argv", ["manage.py", "runserver"]), override_settings(BACKUP_SCHEDULE_HOUR=4):
      setup_backup_schedule()
    schedule = Schedule.objects.get(name="Daily database backup")
    self.assertEqual(schedule.func, "core.backup.enqueue_backup")
    self.assertEqual(schedule.schedule_type, Schedule.DAILY)
    self.assertEqual(schedule.repeats, -1)
    self.assertEqual(timezone.localtime(schedule.next_run).hour, 4)

  def test_moves_an_existing_schedule_when_the_hour_changes(self):
    Schedule.objects.create(
      name="Daily database backup",
      func="core.backup.enqueue_backup",
      schedule_type=Schedule.DAILY,
      repeats=-1,
      next_run=timezone.localtime().replace(hour=1, minute=0, second=0, microsecond=0),
    )
    with patch("sys.argv", ["manage.py", "runserver"]), override_settings(BACKUP_SCHEDULE_HOUR=5):
      setup_backup_schedule()
    schedule = Schedule.objects.get(name="Daily database backup")
    self.assertEqual(timezone.localtime(schedule.next_run).hour, 5)

  def test_skips_during_management_commands(self):
    with patch("sys.argv", ["manage.py", "test"]):
      setup_backup_schedule()
    self.assertFalse(Schedule.objects.filter(name="Daily database backup").exists())
