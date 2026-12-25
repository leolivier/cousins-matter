"""Authorization tests for the chat WebSocket consumer.

Anonymous clients must be refused, private rooms are members-only, and the
author and target room come from the authenticated connection, never from
client-supplied payload fields.
"""

from asgiref.sync import sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser
from django.test import tag

from chat.models import ChatMessage, ChatRoom, PrivateChatRoom
from chat.routing import websocket_urlpatterns
from chat.tests.tests_mixin import ChatMessageSenderMixin
from core.tests.test_django_q import async_django_q_sync_class
from members.tests.tests_member_base import AsyncMemberTestCase


@tag("needs-redis")
@async_django_q_sync_class
class ChatConsumerAuthorizationTests(ChatMessageSenderMixin, AsyncMemberTestCase):
  def _comm(self, room_slug, user):
    communicator = WebsocketCommunicator(URLRouter(websocket_urlpatterns), f"chat/ws/{room_slug}")
    communicator.scope["user"] = user
    return communicator

  async def test_anonymous_connection_is_closed(self):
    communicator = self._comm(self.slug, AnonymousUser())
    connected, _ = await communicator.connect()
    self.assertFalse(connected)

  async def test_missing_user_connection_is_closed(self):
    communicator = WebsocketCommunicator(URLRouter(websocket_urlpatterns), f"chat/ws/{self.slug}")
    connected, _ = await communicator.connect()
    self.assertFalse(connected)

  async def test_private_room_rejects_non_member(self):
    room = await sync_to_async(PrivateChatRoom.objects.create)(name="secret room")
    communicator = self._comm(room.slug, self.member)
    connected, _ = await communicator.connect()
    self.assertFalse(connected, "non-member must not join a private room")

  async def test_private_room_accepts_member(self):
    room = await sync_to_async(PrivateChatRoom.objects.create)(name="member room")
    await sync_to_async(room.followers.add)(self.member)
    communicator = self._comm(room.slug, self.member)
    connected, _ = await communicator.connect()
    self.assertTrue(connected)
    await communicator.disconnect()

  async def test_forged_member_id_is_ignored(self):
    other = await self.acreate_member(is_active=True)
    data = {
      "action": "create_chat_message",
      "args": {"message": "forged", "member": other.id, "username": other.username, "room": self.slug},
    }
    communicator = await self._send_msg(self.slug, data, disconnect=False, sender=self.member)
    await communicator.receive_json_from()
    msg = await ChatMessage.objects.aget(room=self.room, content="forged")
    self.assertEqual(msg.member_id, self.member.id)
    await communicator.disconnect()

  async def test_client_room_payload_cannot_target_another_room(self):
    other_room = await sync_to_async(ChatRoom.objects.create)(name="other room")
    data = {
      "action": "create_chat_message",
      "args": {"message": "wrong room", "member": self.member.id, "room": other_room.slug},
    }
    communicator = await self._send_msg(self.slug, data, disconnect=False, sender=self.member)
    await communicator.receive_json_from()
    self.assertTrue(await ChatMessage.objects.filter(room=self.room, content="wrong room").aexists())
    self.assertFalse(await ChatMessage.objects.filter(room=other_room, content="wrong room").aexists())
    await communicator.disconnect()
