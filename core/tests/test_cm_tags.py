from django.template import Context, Template
from members.tests.tests_member_base import MemberTestCase


class TitleTagEscapingTest(MemberTestCase):
  def test_title_escapes_html(self):
    rendered = Template("{% load cm_tags %}{% title t %}").render(Context({"t": "<script>alert(1)</script>"}))
    self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
    self.assertNotIn("<script>", rendered)
