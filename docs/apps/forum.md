---
type: App Reference
title: Forum
description: Discussion forum — posts with replies (messages) and comments, follower subscriptions with notifications on new content
tags: ["app", "forum"]
status: draft
stale_after: 2028-12-27
generated: { by: claude-code/glm-5.3-flash, at: 2026-09-04T22:23:24Z }
---

# Forum

`forum` is a classic thread model: a `Post` opens a thread with a
first `Message`, other members reply with further `Message`s, and
replies can be commented. Subscribing to a post ("follow") drives
email/in-app notifications through the generic
[followers machinery](/apps/core.md#followers-and-notification-batching).
Navbar visibility is gated by the `show_forums`
[feature flag](/apps/core.md#feature-flags-and-context-processors).

**Tenant note:** `Post`, `Message` and `Comment` inherit
[TenantModel](/apps/tenants.md) — tenant-scoped (`tenant` FK +
`TenantManager`, RLS backstop via `tenants.0006_rls_forum`; conversion
migration `forum.0007_tenant` backfilled legacy content to the default
tenant). Forum content is invisible cross-tenant.

## Models (forum/models.py)

- `Message` — `author` FK `Member`, `content`
  (`max_length=settings.MESSAGE_MAX_SIZE`, config/settings/base.py),
  nullable `post` FK (the first message is created before its post),
  `created`/`modified` timestamps.
- `Post` — `title`, `first_message` FK (`related_name="first_of_post"`,
  author of it is the post **owner** via the `owner` property),
  `followers` M2M to active members (`related_name="followed_posts"`)
  — this is the subscription list.
- `Comment` — `author` FK, `message` FK (a comment attaches to a
  reply `Message`), `content` capped by
  `MESSAGE_COMMENTS_MAX_SIZE` (400).

**Render-time sanitization:** `Message.content` and reply content are
rich text (Summernote) rendered with `{% autoescape off %}` in
templates/forum/forum/post_detail.html — they go through the
`sanitize` template filter (nh3 allowlist cleaner,
[core](/apps/core.md)) which strips scripts, event handlers and
non-https URLs at render time, so legacy stored content is cleaned too.
Data entry itself performs no validation, do not rely on the stored
value being HTML-safe.

## Notifications on new content (forum/views/views_follow.py)

Thin wrappers over [core.followers](/apps/core.md), each passing the
canonical post URL `reverse("forum:display", post_id)`:

- `check_followers_on_new_post(request, post)` — after creating a
  post, notify the **author's** followers
  (`check_followers(request, post, request.user, url)`, no
  `new_object`).
- `check_followers_on_message(request, message)` — a reply notifies
  the post's followers **plus** the owner's followers
  (`new_internal_object=message`, `author=message.author`).
- `check_followers_on_comment(request, comment)` — same with the
  comment as the new object.

Batching (immediate email vs `NotificationEvent` rows) is decided by
each recipient's `email_batch_frequency`
([Members](/apps/members.md) /
[Notifications](/modules/notifications.md)).

## Subscription (follow/unfollow)

`toggle_follow` view (`<int:pk>/toggle-follow`, name
`forum:toggle_follow`) is POST-only and delegates to
`followers.toggle_follow`, which toggles the current member in
`Post.followers` and redirects back to the post (`HX-Redirect` for
HTMX requests). The follow button posts via HTMX. That same M2M is the
notification recipient list: `core.followers` reads
`followed_object.followers` by convention, so following a post is what
subscribes you to it.

## Views and URLs (forum/urls.py, `app_name = "forum"`)

- `""` / `page/<int:page>` — `PostsListView` on
  `get_posts_list_queryset()` (forum/services.py): message and
  follower counts annotated with `distinct=True` (two aggregates in
  one queryset would cross-join and inflate both), most recent first;
  paginated by `core.utils.Paginator` with
  `DEFAULT_POSTS_PER_PAGE` (25).
- `create` — `PostCreateView` builds title + first-message forms and
  saves them through `do_create_post()` (forum/services.py), which
  writes message → post → back-link to the message inside
  `transaction.atomic()`; on failure the view deletes any partially
  saved rows. Notification happens only after the atomic block
  succeeds (it needs the request). Oversized bodies are answered with
  a 400 (`RequestDataTooBig`).
- `<int:pk>` (+ `/page_num`) — `PostDisplayView` renders the first
  message plus paginated replies from `get_post_replies_queryset()`
  (replies only, author and comments prefetched).
- `edit`, `delete` — `check_edit_permission` (owner or staff,
  core.utils); delete goes through `confirm_delete_modal` and cascades
  to replies and comments.
- Replies: `<int:pk>/reply`, `edit_reply`, `delete_reply`; comments:
  `<int:message_id>/comments`, `edit_comment`, `delete_comment` —
  creation paths resolve the parent `Post`/`Message` tenant-scoped
  with `get_object_or_404` (unknown or foreign-tenant ids give 404)
  and then call the matching `check_followers_on_*` helper;
  `delete_reply`, `delete_comment` and `toggle_follow` are POST-only.
- `settings.DEBUG`-only test endpoints under `test/`
  (`views_test.py`) to generate posts/replies/comments.

## Performance

`get_posts_list_queryset(user)` (services.py) annotates `num_messages`, `num_followers` and
`is_following`; `post_list.html` passes them to the followers tags, so the list page query
count does not scale with the number of posts. Admins use `list_select_related`. Guarded by
`forum/tests/tests_queries.py`.

## See also

- [Core](/apps/core.md) — followers/batching machinery, pagination and modal helpers
- [Members](/apps/members.md) — `Member.followed_posts`, `email_batch_frequency`
- [Notifications](/modules/notifications.md) — batched notification lifecycle
- [Tenants](/apps/tenants.md) — tenant scoping of the forum models
