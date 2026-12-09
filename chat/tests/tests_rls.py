"""RLS scoping of the WebSocket message writes.

The consumer has no TenantMiddleware and the async ORM evaluates queries on
other threads, so each write must enter tenant_context itself or the RLS backstop
rejects it (and the row falls back to the default tenant).
"""

from asgiref.sync import sync_to_async
from django.db.models.signals import pre_save

from chat.models import ChatMessage, ChatRoom
from chat.tests.tests_mixin import ChatMessageSenderMixin
from members.tests.tests_member_base import AsyncMemberTestCase
from tenants.scoping import get_current_tenant


class ConsumerRlsScopingTests(ChatMessageSenderMixin, AsyncMemberTestCase):
  def _capture_tenants(self):
    seen = []

    def capture(sender, instance, **kwargs):
      seen.append(get_current_tenant())

    pre_save.connect(capture, sender=ChatMessage, weak=False)
    self.addCleanup(pre_save.disconnect, capture, sender=ChatMessage)
    return seen

  async def test_create_message_runs_in_the_tenant_context(self):
    room = await sync_to_async(ChatRoom.objects.create)(name="rls create room")
    seen = self._capture_tenants()
    await self.send_chat_message("hello", room.slug, sender=self.member)
    self.assertTrue(seen, "no ChatMessage save observed")
    self.assertTrue(all(t is not None and t.pk == self.member.tenant_id for t in seen))

  async def test_update_message_runs_in_the_tenant_context(self):
    room = await sync_to_async(ChatRoom.objects.create)(name="rls update room")
    message = await sync_to_async(ChatMessage.objects.create)(member=self.member, room=room, content="before")
    seen = self._capture_tenants()
    await self.send_updated_message(room.slug, message.pk, "after", sender=self.member)
    self.assertTrue(seen, "no ChatMessage save observed")
    self.assertTrue(all(t is not None and t.pk == self.member.tenant_id for t in seen))
