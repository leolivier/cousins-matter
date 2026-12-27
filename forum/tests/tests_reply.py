from django.test import tag
from django.urls import reverse

from core.tests.tests_followers import TestFollowersMixin
from forum.tests.tests_post import ForumTestCase
from core.tests.test_django_q import django_q_sync_class
from tenants.models import Tenant
from ..models import Message
from .factories import MessageFactory, PostFactory


class PostReplyTestCase(ForumTestCase):
  def test_post_reply(self):
    """Tests replying to a forum post."""
    url = reverse("forum:reply", args=[self.post.id])
    reply_msg_content = "a reply"
    response = self.client.post(url, {"content": reply_msg_content}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, reply_msg_content)
    msgs = Message.objects.filter(post=self.post)
    self.assertEqual(msgs.count(), 2)
    amsgs = {msg.content for msg in msgs}
    self.assertSetEqual(amsgs, {self.message.content, reply_msg_content}, "message contents not equal to what was created")

  def test_edit_reply(self):
    """Tests editing a reply to a forum post."""
    msg = Message(content="a reply to be modified", post=self.post, author=self.member)
    msg.save()
    url = reverse("forum:edit_reply", args=[msg.id])
    reply_msg_content = "a modified reply"
    response = self.client.post(url, {"content": reply_msg_content})
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, reply_msg_content)
    msg.refresh_from_db()
    self.assertEqual(msg.content, reply_msg_content)
    # print("edit reply response:", response.__dict__)

  def test_delete_reply(self):
    """Tests deleting a reply to a forum post."""
    msg = Message(content="a reply to be deleted", post=self.post, author=self.member)
    msg.save()
    url = reverse("forum:delete_reply", args=[msg.id])
    cnt = Message.objects.filter(post=self.post.id).count()
    response = self.client.post(url)
    self.assertEqual(response.status_code, 200)
    new_cnt = Message.objects.filter(post=self.post.id).count()
    self.assertEqual(new_cnt, cnt - 1)
    self.assertEqual(response.content, b"")
    # print("delete reply response:", response.__dict__)
    # TODO: how to check the removal inside the page which is done using HTMX?

  def test_delete_reply_rejects_get(self):
    msg = Message(content="a reply to keep", post=self.post, author=self.member)
    msg.save()
    response = self.client.get(reverse("forum:delete_reply", args=[msg.id]))
    self.assertEqual(response.status_code, 405)
    self.assertTrue(Message.objects.filter(pk=msg.pk).exists())

  def test_toggle_follow_rejects_get(self):
    response = self.client.get(reverse("forum:toggle_follow", args=[self.post.id]))
    self.assertEqual(response.status_code, 405)
    self.assertEqual(self.post.followers.count(), 0)

  def test_add_reply_invalid(self):
    """Tests adding an empty reply returns an error with a client refresh."""
    url = reverse("forum:reply", args=[self.post.id])
    response = self.client.post(url, {"content": ""}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertHXRefresh(response)
    # can't test the error message because it's not displayed in the response

  def test_add_reply_unknown_post(self):
    before = Message.unscoped.count()
    response = self.client.post(reverse("forum:reply", args=[999999]), {"content": "a reply"})
    self.assertEqual(response.status_code, 404)
    self.assertEqual(Message.unscoped.count(), before)

  def test_add_reply_other_tenant_post(self):
    tenant = Tenant.objects.create(name="Other", slug="t-forum-reply-other")
    post = PostFactory(tenant=tenant, first_message=MessageFactory(tenant=tenant), create_thread=False)
    before = Message.unscoped.count()
    response = self.client.post(reverse("forum:reply", args=[post.id]), {"content": "a reply"})
    self.assertEqual(response.status_code, 404)
    self.assertEqual(Message.unscoped.count(), before)

  def test_edit_reply_get(self):
    """Tests the GET request for editing a reply returns a form."""
    msg = Message(content="a reply to be edited via GET", post=self.post, author=self.member)
    msg.save()
    url = reverse("forum:edit_reply", args=[msg.id])
    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, msg.content)

  def test_delete_first_message_fails(self):
    """Tests that deleting the first message of a thread raises a ValidationError."""
    url = reverse("forum:delete_reply", args=[self.message.id])
    from django.core.exceptions import ValidationError

    with self.assertRaises(ValidationError):
      self.client.post(url)


@tag("followers")
@django_q_sync_class
class TestFollower(TestFollowersMixin, ForumTestCase):
  def test_follow_post(self):
    """Tests following a forum post."""
    original_poster = self.member
    self.assertEqual(self.post.first_message.author, original_poster)

    follower = self.create_member(is_active=True)
    self.client.login(username=follower.email, password=follower.password)
    # follower follows the post
    url = reverse("forum:toggle_follow", args=[self.post.id])
    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(self.post.followers.first(), follower)
    # self.print_response(response)

    # create yet another member who will post a reply to the post
    new_poster = self.create_member(is_active=True)
    self.client.login(username=new_poster.email, password=new_poster.password)
    # poster posts a reply to the post
    url = reverse("forum:reply", args=[self.post.id])
    reply_msg_content = "a reply"
    response = self.client.post(url, {"content": reply_msg_content}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, reply_msg_content)
    message = Message.objects.get(post=self.post, content=reply_msg_content)
    self.assertEqual(message.author, new_poster)

    self.check_followers_emails(
      follower=follower,
      sender=new_poster,
      owner=original_poster,
      url=reverse("forum:display", args=[self.post.id]),
      followed_object=self.post,
      created_object=message,
      created_content=reply_msg_content,
    )

    # login back as self.member
    self.client.login(username=self.member.email, password=self.member.password)
