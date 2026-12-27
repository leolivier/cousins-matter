from django.test import tag
from django.urls import reverse
from core.tests.tests_followers import TestFollowersMixin
from forum.tests.tests_post import ForumTestCase
from core.tests.test_django_q import django_q_sync_class
from tenants.models import Tenant

from ..models import Comment
from .factories import MessageFactory


@tag("followers")
class CommentCreateTestCase(ForumTestCase):
  def tearDown(self):
    Comment.objects.all().delete()
    super().tearDown()

  def test_add_comment_view(self):
    """Tests adding a comment to a forum message."""
    # login as a new member
    new_member = self.create_member(is_active=True)
    self.client.login(username=new_member.email, password=new_member.password)
    url = reverse("forum:add_comment", args=[self.message.id])
    content = "a wonderful comment"
    response = self.client.post(url, {"content": content}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "core/followers/email-followers-on-change.html")
    self.assertTemplateUsed(response, "display_comment")
    comment = Comment.objects.filter(message=self.message.id)
    self.assertEqual(comment.count(), 1)
    self.assertEqual(comment.first().content, content)

  def test_add_comment_unknown_message(self):
    before = Comment.unscoped.count()
    response = self.client.post(reverse("forum:add_comment", args=[999999]), {"content": "a comment"})
    self.assertEqual(response.status_code, 404)
    self.assertEqual(Comment.unscoped.count(), before)

  def test_add_comment_other_tenant_message(self):
    tenant = Tenant.objects.create(name="Other", slug="t-forum-comment-other")
    message = MessageFactory(tenant=tenant)
    before = Comment.unscoped.count()
    response = self.client.post(reverse("forum:add_comment", args=[message.id]), {"content": "a comment"})
    self.assertEqual(response.status_code, 404)
    self.assertEqual(Comment.unscoped.count(), before)

  def test_edit_comment(self):
    comment = Comment(content="a comment to be modified", message=self.message, author=self.member)
    comment.save()
    url = reverse("forum:edit_comment", args=[comment.id])
    comment_content = "a modified comment"
    response = self.client.post(url, {"content": comment_content})
    # pprint(vars(response))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "display_comment")
    comment.refresh_from_db()
    self.assertEqual(comment.content, comment_content)
    # TODO: how to check the edit inside the page which is done in javascript?

  def test_delete_comment(self):
    """Tests deleting a comment from a forum message."""
    comment = Comment(content="a comment to be deleted", message=self.message, author=self.member)
    comment.save()
    url = reverse("forum:delete_comment", args=[comment.id])
    cnt = Comment.objects.filter(message=self.message.id).count()
    response = self.client.post(url)
    self.assertEqual(response.status_code, 200)
    new_cnt = Comment.objects.filter(message=self.message.id).count()
    self.assertEqual(new_cnt, cnt - 1)
    # TODO: how to check the removal inside the page which is done with htmx?

  def test_delete_comment_rejects_get(self):
    comment = Comment(content="a comment to keep", message=self.message, author=self.member)
    comment.save()
    response = self.client.get(reverse("forum:delete_comment", args=[comment.id]))
    self.assertEqual(response.status_code, 405)
    self.assertTrue(Comment.objects.filter(pk=comment.pk).exists())

  def test_add_comment_get(self):
    """Tests the GET request for adding a comment returns a form."""
    url = reverse("forum:add_comment", args=[self.message.id])
    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "forum_add_comment")

  def test_edit_comment_get(self):
    """Tests the GET request for editing a comment returns a form."""
    comment = Comment(content="comment to edit via GET", message=self.message, author=self.member)
    comment.save()
    url = reverse("forum:edit_comment", args=[comment.id])
    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, comment.content)


@tag("followers")
@django_q_sync_class
class TestFollower(TestFollowersMixin, ForumTestCase):
  def test_follow_post_on_comment(self):
    """
    Tests that when a follower follows a post and then a member posts a comment on the post,
    the follower receives an email notification.
    """
    original_poster = self.member
    self.assertEqual(self.post.first_message.author, original_poster)

    follower = self.create_member(is_active=True)
    self.client.login(username=follower.email, password=follower.password)
    # follower follows the post
    url = reverse("forum:toggle_follow", args=[self.post.id])
    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertIsNotNone(self.post.followers.filter(username=follower.username).first())
    # self.print_response(response)

    # create yet another member who will post a comment to the first message of the post
    member = self.create_member(is_active=True)
    self.client.login(username=member.email, password=member.password)
    # poster posts a comment on the first message to the post
    url = reverse("forum:add_comment", args=[self.post.first_message.id])
    comment_msg_content = "a comment"
    response = self.client.post(url, {"content": comment_msg_content}, follow=True)
    self.assertEqual(response.status_code, 200)

    message = self.post.first_message
    comment = Comment.objects.get(message=message.id, content=comment_msg_content)

    self.check_followers_emails(
      follower=follower,
      sender=comment.author,
      owner=original_poster,
      url=reverse("forum:display", args=[self.post.id]),
      followed_object=self.post,
      created_object=comment,
      created_content=comment_msg_content,
    )
    # login back as self.member
    self.client.login(username=self.member.email, password=self.member.password)
