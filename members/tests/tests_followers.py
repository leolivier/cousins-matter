from django.urls import reverse
from core.utils import get_test_absolute_url
from core.tests.tests_followers import TestFollowersMixin
from core.tests.test_django_q import django_q_sync_class
from .tests_member_base import MemberTestCase


@django_q_sync_class
class TestMemberFollower(TestFollowersMixin, MemberTestCase):
  def do_test_toggle_follow_member(self):
    follower = self.member
    followed = self.create_member(is_active=True)
    # follower follows followed
    url = reverse("members:toggle_follow", args=[followed.username])
    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(followed.followers.first(), follower)
    return followed

  def do_test_toggle_unfollow_member(self, followed):
    # test unfollow
    self.client.login(username=self.member.email, password=self.member.password)  # login as follower (ie self.member)
    url = reverse("members:toggle_follow", args=[followed.username])
    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(followed.followers.count(), 0)

  def test_toggle_follow_get_rejected(self):
    followed = self.create_member(is_active=True)
    response = self.client.get(reverse("members:toggle_follow", args=[followed.username]))
    self.assertEqual(response.status_code, 405)
    self.assertEqual(followed.followers.count(), 0)

  def test_toggle_follow_htmx_redirects(self):
    followed = self.create_member(is_active=True)
    url = reverse("members:toggle_follow", args=[followed.username])
    response = self.client.post(url, HTTP_HX_REQUEST="true")
    self.assertEqual(response["HX-Redirect"], reverse("members:detail", args=[followed.username]))
    self.assertEqual(followed.followers.first(), self.member)

  def test_follow_member(self):
    """Tests that the follow member view works correctly."""
    follower = self.member
    followed = self.do_test_toggle_follow_member()
    followed_url = get_test_absolute_url(reverse("members:detail", args=[followed.username]))
    # now check the email to the owner to inform about the new follower
    self.check_new_follower_email(
      follower=follower,
      owner=followed,
      followed_object=followed,
      followed_url=followed_url,
    )

    # test unfollow
    self.do_test_toggle_unfollow_member(followed)
