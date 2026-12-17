from django.urls import reverse

from core.utils import privacy_policy_url
from members.tests.tests_member_base import MemberTestCase


class TestPrivacyPolicyLinks(MemberTestCase):
  def test_footer_and_about_menu_link_to_the_platform_policy(self):
    "The footer and the About menu both link to the platform privacy policy."
    response = self.client.get(reverse("core:about"))
    self.assertContains(response, f'href="{privacy_policy_url()}"', count=2)
