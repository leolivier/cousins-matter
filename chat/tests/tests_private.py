import random
import json
from django.core.exceptions import ValidationError
from django.template.defaultfilters import slugify
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from members.tests.tests_member_base import MemberTestCase
from ..models import ChatMessage, ChatRoom, PrivateChatRoom
from core.templatetags.cm_tags import icon


class PrivateChatRoomTestsMixin:
  def get_lists_buttons(self, slug):
    members_icon = icon("members")
    return f"""
  <a class="button" href="{reverse("chat:private_room_members", args=[slug])}">
    {members_icon} <span>{_("Room Members")}</span>
  </a>
  <a class="button" href="{reverse("chat:private_room_admins", args=[slug])}">
    {members_icon} <span>{_("Room Admins")}</span>
  </a>"""

  def do_check_private_chat_room(self, room_name):
    slug = slugify(room_name)
    url = reverse("chat:new_private_room")
    response = self.client.post(url, data={"name": room_name}, follow=True)
    # self.print_response(response)
    # should be redirected to room detail. if not, it means there was an error
    self.assertTemplateUsed(response, "chat/room_detail.html")
    self.assertContains(response, f'<div hx-target="this" hx-swap="outerHTML"><span>{room_name}</span></div>', html=True)

    self.assertContains(response, self.get_lists_buttons(slug), html=True)
    rooms = ChatRoom.objects.filter(slug=slug)
    self.assertEqual(rooms.count(), 1)
    room = PrivateChatRoom.objects.get(name=room_name)
    self.assertEqual(room.slug, slug)
    return room

  def check_private_chat_room_list(self, response, room, nmsgs, nmembers):
    profile = _("profile")
    admin = room.admins.first()
    self.assertIsNotNone(admin)
    tr_nmsgs = ngettext("%(nmsgs)s message", "%(nmsgs)s messages", nmsgs) % {"nmsgs": nmsgs}
    tr_nmembers = ngettext("%(nfollowers)s member", "%(nfollowers)s members", nmembers) % {"nfollowers": nmembers}
    self.assertContains(
      response,
      f"""
<div class="panel-block is-flex is-flex-wrap-wrap is-align-items-flex-start">
  <div class="panel-icon mini-avatar is-flex is-align-items-center is-justify-content-center is-flex-shrink-5 image">
    <img class="is-rounded" src="{self.member.avatar_mini_url}" alt="{self.member.username}">
  </div>
  <div class="is-flex-shrink-1 has-text-primary has-text-weight-bold mr-5">
    {admin.full_name}
    <a href="{reverse("members:detail", args=[admin.username])}" aria-label="{profile}">
      {icon("member-link")}
    </a>
    <br>
    <span class="tag mr-3">{tr_nmsgs}</span>
    <span class="tag ">{tr_nmembers}</span>
  </div>
  <div class="is-flex-grow-1">
    <a class="title is-size-6" href="{reverse("chat:private_room", args=[room.slug])}">{room.name}</a>
  </div>
  <div class="mr-1 buttons has-addons is-rounded">
  {self.get_lists_buttons(room.slug)}
  </div>
</div>
""",
      html=True,
    )

  def get_leave_text(self, room):
    leave_room = _("Leave this room")
    areyousure = _("Are you sure you want to leave this room?")

    return f"""
    <button class="button"
        hx-post="{reverse("chat:leave_private_room", args=[room.slug])}"
        hx-confirm="{areyousure}"
        title="{leave_room}">
      {icon("leave-group")}
      <span class="is-hidden-mobile">{leave_room}</span>
    </button>"""

  def get_remove_text(self, room, member, is_admin=False):
    if is_admin:
      remove_member = _("Remove Admin from Room")
      areyousure = _("Are you sure you want to remove this admin from the room?")
      remove_url = reverse("chat:remove_admin_from_private_room", args=[room.slug, member.username])
    else:
      remove_member = _("Remove Member from Room")
      areyousure = _("Are you sure you want to remove this member from the room?")
      remove_url = reverse("chat:remove_member_from_private_room", args=[room.slug, member.username])

    return f"""
<button class="button"
    hx-post="{remove_url}"
    hx-confirm="{areyousure}"
    title="{remove_member}">
  {icon("leave-group")}
  <span class="is-hidden-mobile">{remove_member}</span>
</button>"""

  def check_private_members_list(self, response, room, member):
    self.assertContains(
      response,
      f"""
<div class="panel-block is-flex is-flex-wrap-wrap is-align-items-flex-start">
  <div class="panel-icon mini-avatar is-flex is-align-items-center is-justify-content-center is-flex-shrink-5 image">
    <img class="is-rounded" src="{member.avatar_mini_url}"	alt="{member.username}">
  </div>
  <div class="has-text-primary has-text-weight-bold has-text-left is-flex-grow-1 mr-5">
    {member.full_name}
    <a href="{reverse("members:detail", args=[member.username])}" aria-label="{_("profile")}">
      {icon("member-link")}
    </a>
  </div>
  {self.get_remove_text(room, member)}
</div>""",
      html=True,
    )

  def check_private_admins_list(self, response, room, admin):
    self.assertContains(
      response,
      f"""
<div class="panel-block is-flex is-flex-wrap-wrap is-align-items-flex-start">
  <div class="panel-icon mini-avatar is-flex is-align-items-center is-justify-content-center is-flex-shrink-5 image">
    <img class="is-rounded" src="{admin.avatar_mini_url}"	alt="{admin.username}">
  </div>
  <div class="has-text-primary has-text-weight-bold has-text-left is-flex-grow-1 mr-5">
    {admin.full_name}
    <a href="{reverse("members:detail", args=[admin.username])}" aria-label="{_("profile")}">
      {icon("member-link")}
    </a>
  </div>
   {self.get_remove_text(room, admin, is_admin=True)}
</div>""",
      html=True,
    )


class PrivateChatRoomTests(PrivateChatRoomTestsMixin, MemberTestCase):
  def test_create_chat_room(self):
    """Tests creating a private chat room."""
    room_name = "a clean private room"
    slug = slugify(room_name)
    self.assertFalse(ChatRoom.objects.filter(slug=slug).exists())
    self.do_check_private_chat_room(room_name)
    # try a second time with the exact same name
    # the way it is coded, this will redirect to the existing room and create an error
    self.do_check_private_chat_room(room_name)
    # now, try with a direct creation, and check it raises a ValidationError
    with self.assertRaises(ValidationError):
      PrivateChatRoom.objects.create(name=room_name)
    with self.assertRaises(ValidationError):
      ChatRoom.objects.create(name=room_name)
    # and finally, try with a different room name but which has the same slug
    new_room_name = "#" + room_name + "!"
    new_slug = slugify(new_room_name)
    self.assertEqual(new_slug, slug)
    url = reverse("chat:new_private_room")
    response = self.client.post(url, {"name": new_room_name}, follow=True)
    # self.print_response(response)
    self.assertContainsMessage(
      response,
      "error",
      _("Another room with a similar name already exists ('%(similar_room_name)s'). Please choose a different name.")
      % {"similar_room_name": room_name},
    )
    PrivateChatRoom.objects.all().delete()

  def test_list_private_rooms(self):
    """Tests listing private chat rooms."""
    rooms = []
    for i in range(5):
      name = "Private Chat Room #%i" % i
      url = reverse("chat:new_private_room")
      response = self.client.post(url, data={"name": name}, follow=True)
      rooms.append(PrivateChatRoom.objects.get(name=name))
    ChatMessage.objects.create(room=rooms[0], content="a message", member=self.member)
    response = self.client.get(reverse("chat:private_chat_rooms"))
    # self.print_response(response)
    for i in range(5):
      self.check_private_chat_room_list(response, rooms[i], 1 if i == 0 else 0, 1)
    PrivateChatRoom.objects.all().delete()


class TestPrivateMembersAndAdmins(PrivateChatRoomTestsMixin, MemberTestCase):
  def setUp(self):
    super().setUp()
    # first create 5 active members
    for i in range(5):
      self.create_member(is_active=True)
    # then create a private room
    self.room = self.do_check_private_chat_room("a clean new private room")

  def tearDown(self):
    PrivateChatRoom.objects.all().delete()
    super().tearDown()

  def _search_form_content(self):
    trigger = (
      "input[this.value.length == 0 || this.value.length >= 3] changed delay:300ms, "
      "keyup[key=='Enter' && (this.value.length == 0 || this.value.length >= 3)]"
    )
    vals = {
      "render_with": "chat/private/add-member.html#member_search_results",
      "render_empty_query": "false",
    }
    return f"""<form class="full-width">
    <div class="dropdown full-width" id="member-search-dropdown">
      <div class="dropdown-trigger full-width">
        <div class="field has-addons">
          <div class="control is-expanded has-icons-left is-relative">
            <span class="htmx-indicator">
              <span class="icon is-large">
                <i class="mdi mdi-24px mdi-loading" aria-hidden="true"></i>
              </span>
            </span>
            <input class="input" type="search"
                   name="q"
                   placeholder="{_("Search....")}"
                   hx-get="{reverse("members:search_members")}"
                   hx-vals='{json.dumps(vals)}'
                   hx-trigger="{trigger}"
                   hx-target="#search-results"
                   hx-indicator=".htmx-indicator"
                   autocomplete="off"
                   id="member-search-input"
                   data-min-length="3"
                   >
            {icon("search", "is-small is-left")}
            <div class="dropdown-menu full-width" id="dropdown-menu" role="menu">
                <div class="dropdown-content" id="search-results">
                </div>
            </div>
          </div>
          <div class="control">
            <button class="button" type="button" disabled="true" id="add-member-button"
              hx-post="{reverse("chat:add_member_to_private_room", args=[self.room.slug])}"
              hx-include="#member-id">
              {icon("new-member")} {_("Add member to the room")}
            </button>
          </div>
        </div>
      </div>
    </div>
    <input type="hidden" name="member-id" id="member-id">
</form>"""

  def test_list_private_members(self):
    """Tests listing private chat room members."""
    # check creator of the private room was automatically added in the room members and admins
    self.assertIn(self.member, self.room.followers.all())
    self.assertIn(self.member, self.room.admins.all())
    # then add created members to the private room
    for member in self.created_members:
      response = self.client.post(
        reverse("chat:add_member_to_private_room", args=[self.room.slug]),
        {"member-id": member.id},
        follow=True,
      )
      back_to_room = _("Back to room")
      self.assertContains(
        response,
        f"""
<div class="buttons has-addons is-rounded ml-auto">
  <a class="button" title="{back_to_room}" href="{reverse("chat:private_room", args=[self.room.slug])}">
    {icon("back")}
    <span class="is-hidden-mobile">{back_to_room}</span>
  </a>
  {self.get_leave_text(self.room)}
</div>""",
        html=True,
      )
      # print(cleaned_content)
      self.assertContains(response, self._search_form_content(), html=True)
    # then list the members
    response = self.client.get(reverse("chat:private_room_members", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    for member in (*self.created_members, self.member):
      self.check_private_members_list(response, self.room, member)
    # then delete some members and remove some others from the list
    self.created_members[0].delete()
    response = self.client.post(
      reverse(
        "chat:remove_member_from_private_room",
        args=[self.room.slug, self.created_members[1].username],
      ),
      follow=True,
    )
    # self.print_response(response)
    # then list the members again (this is the default redirection)
    self.assertTemplateUsed(response, "chat/private/room_members.html")
    self.assertNotContains(response, self.created_members[0].full_name)
    self.assertContainsMessage(
      response,
      "success",
      _("%s has been removed from the room") % self.created_members[1].full_name,
    )
    for member in (self.member, *self.created_members):
      self.check_private_members_list(response, self.room, self.member)
    del self.created_members[0]

  def test_list_private_admins(self):
    """Tests listing private chat room admins."""
    # try adding as an admin a user who is not a member of the room, should fail
    response = self.client.post(
      reverse("chat:add_admin_to_private_room", args=[self.room.slug]),
      {"member-id": self.created_members[0].id},
      follow=True,
    )
    self.assertNotIn(self.created_members[0], self.room.admins.all())
    self.assertContainsMessage(response, "error", _("Only members of this private room can become admins"))
    # then add created members to the private room
    for member in self.created_members:
      response = self.client.post(
        reverse("chat:add_member_to_private_room", args=[self.room.slug]),
        {"member-id": member.id},
        follow=True,
      )
      back_to_room = _("Back to room")
      self.assertContains(
        response,
        f"""
<div class="buttons has-addons is-rounded ml-auto">
  <a class="button" title="{back_to_room}" href="{reverse("chat:private_room", args=[self.room.slug])}">
    {icon("back")}
    <span class="is-hidden-mobile">{back_to_room}</span>
  </a>
  {self.get_leave_text(self.room)}
</div>""",
        html=True,
      )
      self.assertContains(response, self._search_form_content(), html=True)
    # now, select a random member
    second_member = random.choice(self.created_members)
    # then list the members
    response = self.client.get(reverse("chat:private_room_admins", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    # only self.member and not second_member should be in the list
    self.check_private_admins_list(response, self.room, self.member)
    self.assertNotContains(response, second_member.full_name)

    # now, add a random member to self.room admins
    self.room.admins.add(second_member)
    self.room.save()
    self.assertEqual(self.room.admins.count(), 2)
    self.assertIn(second_member, self.room.admins.all())
    # and retest
    response = self.client.get(reverse("chat:private_room_admins", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    for admin in [self.member, second_member]:
      self.check_private_admins_list(response, self.room, admin)
    for member in [member for member in self.created_members if member != second_member]:
      self.assertNotContains(response, member.full_name)

  def test_remove_member_from_private_room(self):
    self.assertEqual(self.room.followers.count(), 1)
    first_member = self.room.followers.first()
    self.assertEqual(first_member, self.member)
    response = self.client.post(
      reverse(
        "chat:remove_member_from_private_room",
        args=[self.room.slug, first_member.username],
      ),
      follow=True,
    )
    self.assertContainsMessage(
      response,
      "error",
      # actually, we remove ourselves
      _("You are the only member in this private room. Please add another one before removing yourself."),
    )
    # now, add a random member to self.room
    second_member = random.choice(self.created_members)
    self.room.followers.add(second_member)
    self.room.save()
    self.assertEqual(self.room.followers.count(), 2)
    # and retest
    response = self.client.post(
      reverse(
        "chat:remove_member_from_private_room",
        args=[self.room.slug, second_member.username],
      ),
      follow=True,
    )
    # self.print_response(response)
    self.assertContainsMessage(
      response,
      "success",
      _("%s has been removed from the room") % second_member.full_name,
    )
    self.assertEqual(PrivateChatRoom.objects.filter(name=self.room.name).count(), 1)

  def test_leave_private_room(self):
    # only one member and one admin and both are the same: self.member = connected user
    self.assertEqual(self.room.followers.count(), 1)
    self.assertEqual(self.room.admins.count(), 1)
    first_member = self.room.followers.first()
    self.assertEqual(first_member, self.member)
    from django.contrib.auth import get_user

    auth_member = get_user(self.client)
    self.assertEqual(first_member, auth_member)
    self.assertEqual(first_member, self.room.admins.first())

    response = self.client.post(reverse("chat:leave_private_room", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    self.assertContainsMessage(
      response,
      "error",
      _("You are the only member in this private room. Please add another one before removing yourself."),
    )
    # now, add a random member to self.room
    second_member = random.choice(self.created_members)
    self.room.followers.add(second_member)
    self.room.save()
    self.assertEqual(self.room.followers.count(), 2)
    # and retest
    response = self.client.post(reverse("chat:leave_private_room", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(
      response,
      "error",
      _(
        "You are the only admin in this private room. "
        "If you leave the room, no one will be left. "
        "Please add another admin from the members before you remove yourself."
      ),
    )
    # so add member as admin
    self.room.admins.add(second_member)
    self.room.save()
    # and retest
    response = self.client.post(reverse("chat:leave_private_room", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    self.assertContainsMessage(response, "success", _("You have left the room"))
    self.assertEqual(PrivateChatRoom.objects.filter(name=self.room.name).count(), 1)

  def test_private_room_actions_reject_get(self):
    other = self.created_members[0]
    self.room.followers.add(other)
    urls = [
      reverse("chat:remove_member_from_private_room", args=[self.room.slug, other.username]),
      reverse("chat:leave_private_room", args=[self.room.slug]),
      reverse("chat:remove_admin_from_private_room", args=[self.room.slug, other.username]),
      reverse("chat:leave_private_room_admins", args=[self.room.slug]),
    ]
    for url in urls:
      response = self.client.get(url)
      self.assertEqual(response.status_code, 405)
    self.assertIn(self.member, self.room.followers.all())
    self.assertIn(self.member, self.room.admins.all())

  def test_permissions(self):
    """Tests permissions for private chat rooms."""
    # create a second room as self.member
    second_room = self.do_check_private_chat_room("a second room")
    # login as someone who didn't create the rooms
    member = random.choice(self.created_members)
    self.client.login(username=member.email, password=member.password)
    response = self.client.get(reverse("chat:private_chat_rooms"), follow=True)
    self.assertTemplateUsed(response, "chat/chat_rooms.html")
    # none of the rooms should be visible
    self.assertNotContains(response, self.room.name)
    self.assertNotContains(response, second_room.name)
    # now, add the new member to self.room
    self.room.followers.add(member)
    self.room.save()
    response = self.client.get(reverse("chat:private_chat_rooms"), follow=True)
    # self.print_response(response)
    self.assertTemplateUsed(response, "chat/chat_rooms.html")
    # only self.room should be visible in the list of private rooms and its admin is self.member
    self.check_private_chat_room_list(response, self.room, 0, 2)
    self.assertNotContains(response, second_room.name)

    # check a non member can't access a private room
    response = self.client.get(reverse("chat:private_room", args=[second_room.slug]), follow=True)
    self.assertContainsMessage(response, "error", _("You are not a member of this private room"))
    self.assertTemplateUsed(response, "chat/chat_rooms.html")

    # check a member can access a private room
    response = self.client.get(reverse("chat:private_room", args=[self.room.slug]), follow=True)
    # self.print_response(response)
    self.assertTemplateUsed(response, "chat/room_detail.html")
    self.assertContains(
      response,
      f"""
<div class="mr-1 buttons has-addons is-rounded">
  {self.get_leave_text(self.room)}
  <a class="button" href="{reverse("chat:private_room_members", args=[self.room.slug])}">
    {icon("members")} <span>{_("Room Members")}</span>
  </a>
  <a class="button" href="{reverse("chat:private_room_admins", args=[self.room.slug])}">
    {icon("members")} <span>{_("Room Admins")}</span>
  </a>
</div>""",
      html=True,
    )

    # check a non admin can't add a member to a private room
    response = self.client.post(
      reverse("chat:add_member_to_private_room", args=[self.room.slug]),
      {"admin-id": self.member.id},
      follow=True,
    )
    self.assertContainsMessage(response, "error", _("You are not an admin of this private room"))
    self.assertTemplateUsed(response, "chat/chat_rooms.html")

  def test_list_private_room_members_not_member(self):
    member = self.created_members[0]
    self.client.login(username=member.email, password=member.password)
    response = self.client.get(reverse("chat:private_room_members", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(response, "error", _("You are not a member of this private room"))

  def test_add_member_to_private_room_invalid_method(self):
    with self.assertRaises(ValidationError):
      self.client.get(reverse("chat:add_member_to_private_room", args=[self.room.slug]))

  def test_add_member_to_private_room_already_member(self):
    member = self.created_members[0]
    self.room.followers.add(member)
    response = self.client.post(
      reverse("chat:add_member_to_private_room", args=[self.room.slug]), {"member-id": member.id}, follow=True
    )
    self.assertContainsMessage(response, "error", _("This user is already a member of this private room"))

  def test_remove_member_from_private_room_not_admin(self):
    member = self.created_members[0]
    self.room.followers.add(member)
    other_member = self.created_members[1]
    self.client.login(username=other_member.email, password=other_member.password)
    response = self.client.post(
      reverse("chat:remove_member_from_private_room", args=[self.room.slug, member.username]), follow=True
    )
    self.assertContainsMessage(response, "error", _("You are not an admin of this private room"))

  def test_remove_member_from_private_room_not_member(self):
    member = self.created_members[0]
    # member is NOT in room followers
    response = self.client.post(
      reverse("chat:remove_member_from_private_room", args=[self.room.slug, member.username]), follow=True
    )
    self.assertContainsMessage(response, "error", _("This user is not a member of this private room"))

  def test_remove_member_who_is_admin(self):
    member = self.created_members[0]
    self.room.followers.add(member)
    self.room.admins.add(member)
    self.client.post(reverse("chat:remove_member_from_private_room", args=[self.room.slug, member.username]), follow=True)
    self.assertNotIn(member, self.room.followers.all())
    self.assertNotIn(member, self.room.admins.all())

  def test_leave_private_room_not_member(self):
    member = self.created_members[0]
    self.client.login(username=member.email, password=member.password)
    response = self.client.post(reverse("chat:leave_private_room", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(response, "error", _("You are not a member of this private room"))

  def test_list_private_room_admins_not_member(self):
    member = self.created_members[0]
    self.client.login(username=member.email, password=member.password)
    response = self.client.get(reverse("chat:private_room_admins", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(response, "error", _("You are not a member of this private room"))

  def test_add_admin_to_private_room_invalid_method(self):
    # This hits line 294 raise ValidationError
    with self.assertRaises(ValidationError):
      self.client.get(reverse("chat:add_admin_to_private_room", args=[self.room.slug]))

  def test_add_admin_to_private_room_already_admin(self):
    response = self.client.post(
      reverse("chat:add_admin_to_private_room", args=[self.room.slug]), {"member-id": self.member.id}, follow=True
    )
    self.assertContainsMessage(response, "error", _("This user is already an admin of this private room"))

  def test_remove_admin_from_private_room(self):
    # Permission check
    other_member = self.created_members[0]
    self.room.followers.add(other_member)
    self.client.login(username=other_member.email, password=other_member.password)
    response = self.client.post(
      reverse("chat:remove_admin_from_private_room", args=[self.room.slug, self.member.username]), follow=True
    )
    self.assertContainsMessage(response, "error", _("You are not an admin of this private room"))

    # Success case (2 admins)
    self.client.login(username=self.member.email, password=self.member.password)
    self.room.followers.add(other_member)
    self.room.admins.add(other_member)
    response = self.client.post(
      reverse("chat:remove_admin_from_private_room", args=[self.room.slug, other_member.username]), follow=True
    )
    self.assertIn(other_member, self.room.followers.all())
    self.assertNotIn(other_member, self.room.admins.all())

    # Failure case (not an admin)
    response = self.client.post(
      reverse("chat:remove_admin_from_private_room", args=[self.room.slug, other_member.username]), follow=True
    )
    self.assertContainsMessage(response, "error", _("This member is not an admin of this private room"))

    # Failure case (only one admin)
    response = self.client.post(
      reverse("chat:remove_admin_from_private_room", args=[self.room.slug, self.member.username]), follow=True
    )
    self.assertContainsMessage(
      response,
      "error",
      _(
        "You are the only admin in this private room. If you leave the room, no one "
        + "will be left. Please add another admin from the members before you remove yourself."
      ),
    )

  def test_leave_private_room_admins(self):
    # Permission check
    other_member = self.created_members[0]
    self.room.followers.add(other_member)
    self.client.login(username=other_member.email, password=other_member.password)
    response = self.client.post(reverse("chat:leave_private_room_admins", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(response, "error", _("You are not an admin of this private room"))

    # Failure case (only one admin)
    self.client.login(username=self.member.email, password=self.member.password)
    response = self.client.post(reverse("chat:leave_private_room_admins", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(
      response,
      "error",
      # I am trying to leave the room but am the only admin, so should not be able to leave
      _(
        "You are the only admin in this private room. If you leave the room, no one "
        + "will be left. Please add another admin from the members before you remove yourself."
      ),
    )

    # Success case
    self.room.admins.add(other_member)
    response = self.client.post(reverse("chat:leave_private_room_admins", args=[self.room.slug]), follow=True)
    self.assertContainsMessage(response, "success", _("You have been removed from the admins of this private room."))
    self.assertNotIn(self.member, self.room.admins.all())
