from datetime import date
from django.urls import reverse
from django.utils.translation import gettext as _
from django.core.exceptions import ValidationError
from core.utils import create_test_image, protected_media_url
from galleries.models import Photo, Gallery
from galleries.views.views_photo import PhotoAddView, PhotoDetailView
from .tests_utils import GalleryBaseTestCase
from .tests_gallery import get_gallery_name

COUNTER = 0


def get_photo_name():
  global COUNTER
  COUNTER += 1
  return "photo #" + str(COUNTER)


class PhotoTestsBase(GalleryBaseTestCase):
  def setUp(self):
    super().setUp()
    self.root_gallery = Gallery(name=get_gallery_name(), description="a test root gallery")
    self.root_gallery.save()
    self.sub_gallery = Gallery(name=get_gallery_name(), description="a test sub gallery", parent=self.root_gallery)
    self.sub_gallery.save()
    self.image = create_test_image(__file__, "test-image-1.jpg")


class CreatePhotoTests(PhotoTestsBase):
  def test_create_photo_no_gallery(self):
    """Tests creating a photo with no gallery."""
    with self.assertRaises(ValidationError):
      p = Photo(name=get_photo_name(), date=date.today(), image=self.image, gallery=None)
      p.save()

  def test_create_photo_no_date(self):
    """Tests creating a photo with no date."""
    with self.assertRaises(ValidationError):
      p = Photo(name=get_photo_name(), image=self.image, gallery=self.root_gallery)
      p.save()

  def test_create_photo_no_image(self):
    """Tests creating a photo with no image."""
    with self.assertRaises(ValidationError):
      p = Photo(name=get_photo_name(), gallery=self.root_gallery, date=date.today(), description="a test photo")
      p.save()

  def test_create_photo(self):
    """Tests creating a photo."""
    name = get_photo_name()
    p = Photo(name=name, gallery=self.root_gallery, date=date.today(), image=self.image, description="a test photo")
    p.save()
    self.assertTrue(Photo.objects.filter(name=name).exists())

  def test_create_photo_too_big(self):
    """Tests creating a photo that is too big."""
    image = create_test_image(__file__, "image-toobig.jpg")
    with self.assertRaises(ValidationError):
      p = Photo(
        name=get_photo_name(), gallery=self.root_gallery, date=date.today(), image=image, description="a too big photo"
      )
      p.save()


class CreatePhotoViewTests(PhotoTestsBase):
  def test_create_photo_view(self):
    """Tests creating a photo through the view."""
    ap_url = reverse("galleries:add_photo", kwargs={"gallery": self.root_gallery.slug})
    response = self.client.get(ap_url, follow=True)
    # print("response:", response)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "galleries/photo_form.html")
    self.assertIs(response.resolver_match.func.view_class, PhotoAddView)
    # check rich editor by class richtextarea, the rest is dynamic in the browser, can't be tested
    self.assertContains(
      response,
      """<div class="control"> <textarea name="description" cols="40" rows="10"
                           maxlength="3000" class="richtextarea" id="id_description"> </textarea> </div>""",
      html=True,
    )

    formdata = {"name": "a photo", "description": "a description", "gallery": self.root_gallery.id, "date": date.today()}
    formclass = PhotoAddView().get_form_class()
    form = formclass(data=formdata, files={"image": self.image})
    print(form.errors)  # doesn't print anything if there are no errors
    self.assertTrue(form.is_valid())

    formdata["image"] = self.image
    response = self.client.post(ap_url, formdata, format="multipart", follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "galleries/photo_detail.html")
    self.assertIs(response.resolver_match.func.view_class, PhotoDetailView)
    # back-to-gallery link must use the gallery slug, not its id (galleries:detail is keyed by slug);
    # assert on the href attribute: the slug can also appear in media paths (e.g. /protected_media/galleries/<slug>/...)
    self.assertContains(response, f'href="{reverse("galleries:detail", kwargs={"slug": self.root_gallery.slug})}"')
    self.assertTrue(Photo.objects.filter(name=formdata["name"]).exists())
    photo = Photo.objects.get(name=formdata["name"])
    self.assertEqual(photo.gallery, self.root_gallery)
    self.assertEqual(photo.date, formdata["date"])
    self.assertEqual(photo.description, formdata["description"])
    # self.assertEqual(photo.image, self.image)  # not working if image already existed in media, it is renamed

  def get_several_photos(self, nb_photos, page_num, first, last, gallery):
    """
    Create nb_photos photos in this gallery if first page and return them in a list
    If not first page, the photos were created in first page, return a list containing only the page photos
    + the one just before and just after.
    """
    if page_num == 1:
      for i in range(nb_photos):
        image = create_test_image(__file__, f"test-image-{i + 1}.jpg")
        p = Photo(name=get_photo_name(), gallery=gallery, date=date.today(), image=image)
        p.save()
    photos = Photo.objects.filter(gallery=gallery)[first:last]
    return photos

  def get_photo_dicts(self, photos, nb_photos, page_num, last):
    photo_dicts = [p.__dict__ for p in photos]
    nb_dicts = len(photo_dicts)
    for idx, p in enumerate(photo_dicts):
      image_name = str(p["image"])  # can be a FieldFile or a string path depending on Django internals
      pmu = protected_media_url(image_name)
      if idx > 0:
        photo_dicts[idx - 1]["next_url"] = pmu
      if idx < nb_dicts - 1:
        photo_dicts[idx + 1]["previous_url"] = pmu

    # print('first, last, nb_photos:', first, last, nb_photos)

    if page_num > 1:
      del photo_dicts[0]  # remove the first photo of the page which is indeed the last of the previous page
    if last < nb_photos:  # not last page
      del photo_dicts[-1]  # remove the last photo of the page which is indeed the first of the next page
    return photo_dicts

  def check_display_several_photos(self, page_size, nb_photos, page_num=1, gallery=None):
    # create a sub gallery if not provided
    if gallery is None:
      gallery = Gallery(name=get_gallery_name(), description="a multi photo test sub gallery", parent=self.root_gallery)
      gallery.save()
    first = max(0, (page_size * (page_num - 1)) - 1)
    last = min((page_size * page_num) + 1, nb_photos)
    photos = self.get_several_photos(nb_photos, page_num, first, last, gallery)
    if page_num > 1:
      url = reverse("galleries:detail_page", kwargs={"slug": gallery.slug, "page": page_num}) + f"?page_size={page_size}"
    else:
      url = reverse("galleries:detail", kwargs={"slug": gallery.slug}) + f"?page_size={page_size}"
    response = self.client.get(url)
    # self.print_response(response)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "galleries/photos_gallery.html")
    photo_dicts = self.get_photo_dicts(photos, nb_photos, page_num, last)

    for idx, p in enumerate(photo_dicts):
      content = f'''
  <div class="cell has-text-centered">
    <figure class="image thumbnail mx-auto">
      <img src="{protected_media_url(p["thumbnail"])}"
        class="gallery-image mx-auto"
        loading="lazy" decoding="async"
        data-fullscreen="{protected_media_url(str(p["image"]))}"
        data-swipe-url="{reverse("galleries:get_fullscreen_photo", kwargs={"pk": p["id"]})}"
        data-pk="{p["id"]}"
        data-is-video="false"
      >
    </figure>
    <p>{p["name"]}</p>
  </div>
    '''
      if idx < page_size:
        self.assertContains(response, content, html=True)
      else:
        self.assertNotContains(response, content, html=True)

    self.assertContains(
      response,
      f"""
<div id="fullscreen-overlay">
	<div id="fullscreen-top-right-actions">
		<button id="fullscreen-slideshow-toggle" class="button is-ghost has-text-white"
				title="{_("Play/Pause slideshow")}">
			<span class="icon is-large">
				<i class="mdi mdi-play mdi-48px" id="fullscreen-slideshow-icon"></i>
			</span>
		</button>
		<a class="button has-text-link-invert has-background-link is-ghost"
			id="detail-fullscreen" href="">{_("Detail")}</a>
		<button class="button has-text-link-invert has-background-link is-ghost" id="close-fullscreen">{_("Close")}</button>
	</div>
  <button id="prev-image" class="navigation-arrow">❮</button>
  <button id="next-image" class="navigation-arrow">❯</button>
  <div id="swipe-container" class="swipe-container"></div>
</div>
""",
      html=True,
    )

    if nb_photos > (page_size * page_num):  # test next page
      self.check_display_several_photos(page_size, nb_photos, page_num + 1, gallery)

  def test_display_several_photos(self):
    """Tests displaying several photos."""
    self.check_display_several_photos(10, 9)
    self.check_display_several_photos(10, 10)
    self.check_display_several_photos(10, 11)


class DeletePhotoViewTest(PhotoTestsBase):
  def setUp(self):
    super().setUp()
    self.name = get_photo_name()
    self.photo = Photo(name=self.name, gallery=self.root_gallery, date=date.today(), image=self.image)
    self.photo.save()
    self.url = reverse("galleries:delete_photo", args=[self.photo.id])

  def test_delete_photo_no_owner(self):
    """Tests deleting a photo with no owner (should fail)."""
    response = self.client.post(self.url, follow=True)
    self.assertTrue(Photo.objects.filter(pk=self.photo.id).exists())
    self.assertEqual(response.status_code, 403)
    # self.assertContainsMessage(response, "success", _("Photo deleted"))

  def test_delete_photo_as_owner(self):
    """Tests deleting a photo as the photo owner."""
    self.photo.uploaded_by = self.member
    self.photo.save()

    image_name = self.photo.image.name
    thumbnail_name = self.photo.thumbnail.name
    storage = self.photo.image.storage

    self.assertTrue(storage.exists(image_name))
    if thumbnail_name:
      self.assertTrue(storage.exists(thumbnail_name))

    # file deletion is deferred to transaction commit (auto_delete_file_on_delete), so the
    # test must simulate the commit for the callbacks to run
    with self.captureOnCommitCallbacks(execute=True):
      response = self.client.post(self.url, follow=True)

    self.assertFalse(Photo.objects.filter(pk=self.photo.id).exists())
    self.assertEqual(response.status_code, 200)
    # HTMX redirect after delete must point to the gallery slug, not its id
    # (HttpResponseClientRedirect carries the URL in the HX-Redirect header, body is empty)
    self.assertEqual(response.headers["HX-Redirect"], reverse("galleries:detail", kwargs={"slug": self.root_gallery.slug}))

    self.assertFalse(storage.exists(image_name))
    if thumbnail_name:
      self.assertFalse(storage.exists(thumbnail_name))

  def test_delete_photo_as_gallery_owner(self):
    """Tests deleting a photo as the gallery owner."""
    other_member = self.create_member()
    self.photo.uploaded_by = other_member
    self.photo.save()
    self.root_gallery.owner = self.member
    self.root_gallery.save()
    response = self.client.post(self.url, follow=True)
    self.assertFalse(Photo.objects.filter(pk=self.photo.id).exists())
    self.assertEqual(response.status_code, 200)
    # self.assertContainsMessage(response, "success", _("Photo deleted"))

  def test_delete_photo_unauthorized(self):
    """Tests deleting a photo without proper permissions."""
    other_member = self.create_member()
    self.photo.uploaded_by = other_member
    self.photo.save()
    response = self.client.post(self.url, follow=True)
    self.assertEqual(response.status_code, 403)  # Forbidden
    self.assertTrue(Photo.objects.filter(pk=self.photo.id).exists())

  def test_delete_nonexistent_photo(self):
    """Tests deleting a photo that doesn't exist."""
    url = reverse("galleries:delete_photo", args=[99999])
    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 404)

  def test_delete_photo_as_superuser(self):
    """Tests deleting a photo as a superuser."""
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.post(self.url, follow=True)
    self.assertFalse(Photo.objects.filter(pk=self.photo.id).exists())
    self.assertEqual(response.status_code, 200)

  def test_get_delete_photo(self):
    self.photo.uploaded_by = self.member
    self.photo.save()
    response = self.client.get(self.url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "core/common/confirm-delete-modal.html")


class PhotoEditViewTest(PhotoTestsBase):
  def setUp(self):
    super().setUp()
    self.name = get_photo_name()
    self.photo = Photo(name=self.name, gallery=self.root_gallery, date=date.today(), image=self.image)
    self.photo.save()
    self.url = reverse("galleries:edit_photo", args=[self.photo.id])
    self.update_data = {
      "name": "Updated photo name",
      "description": "Updated description",
      "gallery": self.root_gallery.id,
      "date": date.today(),
    }

  def test_edit_photo_no_owner(self):
    """Ownerless photos (and galleries) are managed by tenant admins only."""
    self.assertEqual(self.client.get(self.url).status_code, 403)
    response = self.client.post(self.url, self.update_data, follow=True)
    self.assertEqual(response.status_code, 403)
    self.assertEqual(Photo.objects.get(pk=self.photo.id).name, self.name)

  def test_edit_photo_no_owner_as_superuser(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.post(self.url, self.update_data, follow=True)
    self.assertRedirects(response, reverse("galleries:photo", kwargs={"pk": self.photo.id}), 302, 200)
    self.assertEqual(Photo.objects.get(pk=self.photo.id).name, "Updated photo name")

  def test_edit_photo_as_owner(self):
    """Tests editing a photo as the photo owner."""
    self.photo.uploaded_by = self.member
    self.photo.save()
    response = self.client.post(self.url, self.update_data, follow=True)
    self.assertRedirects(response, reverse("galleries:photo", kwargs={"pk": self.photo.id}), 302, 200)
    updated_photo = Photo.objects.get(pk=self.photo.id)
    self.assertEqual(updated_photo.name, "Updated photo name")
    self.assertContainsMessage(response, "success", _("Photo updated successfully"))

  def test_edit_photo_unauthorized(self):
    """Tests editing a photo without proper permissions."""
    other_member = self.create_member()
    self.photo.uploaded_by = other_member
    self.photo.save()
    response = self.client.post(self.url, self.update_data, follow=True)
    self.assertEqual(response.status_code, 403)  # Forbidden
    unchanged_photo = Photo.objects.get(pk=self.photo.id)
    self.assertEqual(unchanged_photo.name, self.name)

  def test_edit_photo_change_gallery_moves_files(self):
    """Tests editing a photo and changing its gallery moves the files."""
    self.photo.uploaded_by = self.member
    self.photo.save()

    old_image_name = self.photo.image.name
    old_thumbnail_name = self.photo.thumbnail.name
    storage = self.photo.image.storage

    self.assertTrue(storage.exists(old_image_name))
    if old_thumbnail_name:
      self.assertTrue(storage.exists(old_thumbnail_name))

    self.update_data["gallery"] = self.sub_gallery.id

    response = self.client.post(self.url, self.update_data, follow=True)
    self.assertRedirects(response, reverse("galleries:photo", kwargs={"pk": self.photo.id}), 302, 200)

    updated_photo = Photo.objects.get(pk=self.photo.id)
    self.assertEqual(updated_photo.gallery, self.sub_gallery)

    new_image_name = updated_photo.image.name
    new_thumbnail_name = updated_photo.thumbnail.name

    self.assertNotEqual(old_image_name, new_image_name)
    self.assertTrue(storage.exists(new_image_name))
    self.assertFalse(storage.exists(old_image_name))

    if new_thumbnail_name:
      self.assertNotEqual(old_thumbnail_name, new_thumbnail_name)
      self.assertTrue(storage.exists(new_thumbnail_name))
      self.assertFalse(storage.exists(old_thumbnail_name))

  def test_edit_nonexistent_photo(self):
    """Tests editing a photo that doesn't exist."""
    url = reverse("galleries:edit_photo", args=[99999])
    response = self.client.post(url, self.update_data, follow=True)
    self.assertEqual(response.status_code, 404)


class PhotoFullscreenViewTests(PhotoTestsBase):
  def setUp(self):
    super().setUp()
    # Create 3 photos in order
    self.photos = []
    for i in range(3):
      name = f"ordered photo {i + 1}"
      p = Photo(name=name, gallery=self.root_gallery, date=date.today(), image=self.image)
      p.save()
      self.photos.append(p)

    self.photo1 = self.photos[0]
    self.photo2 = self.photos[1]
    self.photo3 = self.photos[2]

  def test_get_fullscreen_photo_none(self):
    """Tests getting a photo in fullscreen with no side parameter."""
    url = reverse("galleries:get_fullscreen_photo", args=[self.photo2.id])
    # HTMX request
    response = self.client.get(url, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "image")
    self.assertEqual(response.context["pk"], self.photo2.id)
    self.assertEqual(response.context["photo_name"], self.photo2.name)
    self.assertContains(response, f'<p id="fullscreen-caption">{self.photo2.name}</p>', html=True)

  def test_get_fullscreen_photo_next(self):
    """Tests getting the next photo in fullscreen."""
    url = reverse("galleries:get_fullscreen_photo", args=[self.photo1.id])
    # Request next from photo 1 -> should get photo 2
    response = self.client.get(url, {"side": "next"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo2.id)
    self.assertEqual(response.context["photo_name"], self.photo2.name)

  def test_get_fullscreen_photo_prev(self):
    """Tests getting the previous photo in fullscreen."""
    url = reverse("galleries:get_fullscreen_photo", args=[self.photo3.id])
    # Request prev from photo 3 -> should get photo 2
    response = self.client.get(url, {"side": "prev"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo2.id)

  def test_get_fullscreen_photo_next_limit(self):
    """Tests getting the next photo from the last one (should move to first)."""
    url = reverse("galleries:get_fullscreen_photo", args=[self.photo3.id])
    # Request next from photo 3 (last) -> should get photo 1
    response = self.client.get(url, {"side": "next"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo1.id)

  def test_get_fullscreen_photo_prev_limit(self):
    """Tests getting the previous photo from the first one (should move to last)."""
    url = reverse("galleries:get_fullscreen_photo", args=[self.photo1.id])
    # Request prev from photo 1 (first) -> should get photo 3
    response = self.client.get(url, {"side": "prev"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo3.id)
