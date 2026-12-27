from django.conf import settings
from django.core.files.storage import default_storage
from datetime import date
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import gettext as _

from core.templatetags.cm_tags import icon
from core.utils import create_test_image
from galleries.models import Gallery, Photo
from galleries.views.views_gallery import GalleryCreateView, GalleryDetailView, GalleryUpdateView
from tenants.models import Tenant
from tenants.scoping import set_current_tenant, tenant_context
from tenants.storage import tenant_path
from .tests_utils import GalleryBaseTestCase

COUNTER = 0


def get_gallery_name():
  global COUNTER
  COUNTER += 1
  return "root gallery" + str(COUNTER)


class CreateGalleryTest(GalleryBaseTestCase):
  def test_create_root_gallery(self):
    """Tests creating a root gallery."""
    gal_name = get_gallery_name()
    rg = Gallery(name=gal_name, description="a test root gallery")
    rg.save()
    self.assertTrue(Gallery.objects.filter(name=gal_name).exists())
    # re read from db
    rg.refresh_from_db()
    self.assertTrue(rg.cover_url() == settings.DEFAULT_GALLERY_COVER_URL)

  def test_create_sub_gallery(self):
    """Tests creating a sub gallery."""
    rgal_name = get_gallery_name()
    rg = Gallery(name=rgal_name)
    rg.save()
    sgal_name = get_gallery_name()
    sg = Gallery(name=sgal_name, description="a test sub gallery", parent=rg)
    sg.save()
    self.assertTrue(Gallery.objects.filter(name=sgal_name, parent=rg).exists())
    self.assertTrue(Gallery.objects.get(name=rgal_name, parent=None).children.first().name == sgal_name)

  def test_create_gallery_with_cover(self):
    """Tests creating a gallery with a cover."""
    gal = Gallery(name=get_gallery_name(), description="a gallery with a cover")
    gal.save()
    cover_file = "test-image-1.jpg"
    cover_image = create_test_image(__file__, cover_file)
    cover = Photo(name="a cover", image=cover_image, date=date.today(), gallery=gal)
    cover.save()
    gal.cover = cover
    gal.save()
    cover_url = settings.MEDIA_URL + tenant_path(gal, settings.GALLERIES_DIR, gal.full_path(), "thumbnails", "test-image-1")
    self.assertTrue(default_storage.exists(cover.image.name))
    # print("cover_url", cover_url, "gal.cover_url()", gal.cover_url())
    self.assertTrue(gal.cover_url().startswith(cover_url))

  def test_create_galleries_with_same_name(self):
    """Tests creating galleries with the same name."""
    rgal_name = get_gallery_name()
    rg = Gallery(name=rgal_name)
    rg.save()
    with self.assertRaises(ValidationError):
      Gallery(name=rgal_name).save()

    sgal_name = get_gallery_name()
    Gallery(name=sgal_name, parent=rg).save()
    with self.assertRaises(ValidationError):
      Gallery(name=sgal_name, parent=rg).save()

    # the gallery URL is the bare slug (galleries:detail), so the slug must be unique across
    # the tenant: two same-named sub-galleries under different parents used to be created
    # and then made get(slug=...) raise MultipleObjectsReturned
    other_root = Gallery(name=get_gallery_name())
    other_root.save()
    with self.assertRaises(ValidationError):
      Gallery(name=sgal_name, parent=other_root).save()


class CreateGalleryViewTest(GalleryBaseTestCase):
  def test_create_root_gallery(self):
    """Tests creating a root gallery through the view."""
    url = reverse("galleries:create")
    response = self.client.get(url)
    # print(response.content)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "galleries/gallery_form.html")
    self.assertIs(response.resolver_match.func.view_class, GalleryCreateView)
    # check rich editor by class richtextarea, the rest is dynamic in the browser, can't be tested
    self.assertContains(
      response,
      """<div class="control"> <textarea name="description" cols="40" rows="10"
                           maxlength="3000" class="richtextarea" id="id_description"> </textarea> </div>""",
      html=True,
    )
    # check cover field is empty
    self.assertContains(
      response,
      f"""
<div id="div_id_cover" class="field">
  <label for="id_cover" class="label">{_("Cover Photo")}</label>
  <div class="control">
    <div class="select">
      <select name="cover" id="id_cover">
        <option value="" selected="">- Select an option -</option>
      </select>
    </div>
  </div>
</div>""",
      html=True,
    )
    gal_name = get_gallery_name()
    response = self.client.post(url, {"name": gal_name, "description": "a test root gallery"}, follow=True)
    rg = Gallery.objects.filter(name=gal_name).first()
    self.assertIsNotNone(rg)
    self.assertTrue(rg.cover_url() == settings.DEFAULT_GALLERY_COVER_URL)

  def test_create_sub_gallery(self):
    """Tests creating a sub gallery through the view."""
    # create a root gallery directly
    rgal_name = get_gallery_name()
    rg = Gallery(name=rgal_name)
    rg.save()
    # create a sub gallery through view
    url = reverse("galleries:create")
    sgal_name = get_gallery_name()
    response = self.client.post(url, {"name": sgal_name, "description": "a test sub gallery", "parent": rg.id}, follow=True)
    self.assertTrue(response.status_code, 200)
    # self.print_response(response)
    # get the sub gallery by name and parent
    sg = Gallery.objects.filter(name=sgal_name, parent=rg).first()
    self.assertIsNotNone(sg)
    # check redirects to the newly created gallery detail
    self.assertRedirects(response, reverse("galleries:detail", args=[sg.slug]), 302, 200)
    # check the response contains the sub gallery details (name, photo count)
    self.assertContains(
      response,
      f'''
<div class="container">
  <figure class="image gallery-cover is-pulled-left mr-3 mb-3 is-flex is-align-items-center is-justify-content-center">
    <img src="{sg.cover_url()}" loading="lazy" decoding="async">
  </figure>
  <span class="title is-4">{sg.name}</span>
  <span class="tag">{_("No photo")}</span>
  <p>{sg.description}</p>
</div>''',
      html=True,
    )
    # check root gallery has the sub gallery for child
    self.assertTrue(rg.children.first().name == sgal_name)
    # check the root gallery appears as the parent gallery in the details
    self.assertContains(
      response,
      f'''<a class="button" href="{reverse("galleries:detail", args=[rg.slug])}"
      title="{_("Back to %(gname)s") % {"gname": rg.name}}">
      {icon("back")}
    </a>''',
      html=True,
    )

    # check the sub gallery appears in the root gallery children list
    response = self.client.get(reverse("galleries:detail", args=[rg.slug]), follow=True)
    # self.print_response(response)
    url = reverse("galleries:detail", args=[sg.slug])
    self.assertContains(
      response,
      f'''
<p class="content has-text-centered mr-3">{_("Children galleries")}</p>
<div class="grid">
  <a class="cell mr-2" href="{url}">
    <figure class="image sub-gallery-cover mx-auto">
      <img src="{sg.cover_url()}" loading="lazy" decoding="async">
    </figure>
    <p class="has-text-centered">{sg.name}</p>
  </a>
</div>''',
      html=True,
    )

  def test_modify_gallery(self):
    """Tests modifying a gallery through the view."""
    # create a gallery
    gal_name = get_gallery_name()
    rg = Gallery(name=gal_name, owner=self.member)
    rg.save()
    # add 3 photos in it
    photos = [
      Photo(name=f"Photo#{i + 1}", image=create_test_image(__file__, f"test-image-{i + 1}.jpg"), date=date.today(), gallery=rg)
      for i in range(3)
    ]
    for p in photos:
      p.save()
    url = reverse("galleries:edit", args=[rg.slug])
    response = self.client.get(url, follow=True)
    self.assertTrue(response.status_code, 200)
    self.assertIs(response.resolver_match.func.view_class, GalleryUpdateView)
    # check cover field contains the gallery photos
    self.assertContains(
      response,
      f"""
<div id="div_id_cover" class="field">
  <label for="id_cover" class="label">{_("Cover Photo")}</label>
  <div class="control">
    <div class="select">
      <select name="cover" id="id_cover">
        <option value="" selected="">- Select an option -</option>
        {"".join([f'<option value="{p.id}">{p}</option>' for p in photos])}
      </select>
    </div>
  </div>
</div>""",
      html=True,
    )
    gal_name = get_gallery_name()
    response = self.client.post(url, {"name": gal_name, "description": rg.description}, follow=True)
    self.assertTrue(response.status_code, 200)
    self.assertIs(response.resolver_match.func.view_class, GalleryDetailView)
    # print(response.content)
    rg.refresh_from_db()
    self.assertEqual(rg.name, gal_name)

  def test_gallery_detail_invalid_page_size(self):
    """Invalid or huge page_size values must not 500 or bypass the allowed page sizes."""
    gal = Gallery(name=get_gallery_name())
    gal.save()
    url = reverse("galleries:detail", args=[gal.slug])
    for page_size in ("abc", "1000000"):
      response = self.client.get(url, {"page_size": page_size})
      self.assertEqual(response.status_code, 200)
      self.assertEqual(response.context["page_size"], settings.DEFAULT_GALLERY_PAGE_SIZE)

  def rec_build_tree(self, n, N=0, parent=None):
    if n == 0:
      return ""
    name = get_gallery_name()
    gal = Gallery(name=name, parent=parent, description=f"a test gallery named {name}")
    gal.save()
    url = reverse("galleries:detail", args=[gal.slug])
    left_margin = (
      "".join(['<div class="ml-6">&nbsp;</div>' for i in range(N - 1)]) + f'<div class="ml-6">{icon("menu-right")}</div>'
      if N
      else ""
    )

    html = f'''
<div class="panel-block is-flex is-flex-wrap-wrap is-align-items-flex-start">
  {left_margin}
  <figure class="image gallery-cover is-pulled-left mr-3">
    <a href="{url}">
      <img src="{gal.cover_url()}" loading="lazy" decoding="async">
    </a>
  </figure>
  <a class="content has-text-primary-dark" href="{url}">
    <p><strong>{gal.name}</strong><span class="tag">{_("No photo")}</span>
      <br>{gal.description}
    </p>
  </a>
</div>
{self.rec_build_tree(n - 1, N + 1, gal)}
'''
    return html

  def test_tree_view(self):
    """Tests the tree view of galleries."""
    htmls = self.rec_build_tree(4)
    url = reverse("galleries:galleries")
    response = self.client.get(url)
    # self.print_response(response)
    self.assertContains(response, htmls, html=True)


class DeleteGalleryViewTest(GalleryBaseTestCase):
  def rec_build_tree(self, n, parent, image):
    # create n embedded galleries with one photo in each one
    if n == 0:
      return []
    gal = Gallery(name=get_gallery_name(), parent=parent, owner=self.member)
    gal.save()
    p = Photo(name=get_gallery_name(), gallery=gal, date=date.today(), image=image)
    p.save()
    res = self.rec_build_tree(n - 1, gal, image)
    return [(gal.slug, p.id)] + res

  def test_delete_gallery(self):
    """Tests deleting a gallery through the view."""
    image = create_test_image(__file__, "test-image-1.jpg")
    lst = self.rec_build_tree(3, None, image)
    # find the 1rst gallery below root
    gal = lst[1][0]
    self.assertIsNotNone(gal)
    # delete the gallery
    url = reverse("galleries:delete_gallery", kwargs={"slug": gal})
    response = self.client.post(url, follow=True)
    self.assertTrue(response.status_code, 200)
    # self.print_response(response)
    # check root not removed
    gslug, pid = lst[0]
    self.assertTrue(Gallery.objects.filter(slug=gslug).exists())
    self.assertTrue(Photo.objects.filter(pk=pid).exists())
    # check others removed
    self.assertFalse(Gallery.objects.filter(slug=gal).exists())
    for gslug, pid in lst[1:]:
      self.assertFalse(Gallery.objects.filter(slug=gslug).exists())
      self.assertFalse(Photo.objects.filter(pk=pid).exists())


class OwnerlessGalleryPermissionTest(GalleryBaseTestCase):
  """An ownerless gallery is managed by tenant admins, not by every member."""

  def setUp(self):
    super().setUp()
    self.gallery = Gallery.objects.create(name="orphan")

  def test_regular_member_cannot_edit_or_delete(self):
    self.assertEqual(self.client.get(reverse("galleries:edit", args=[self.gallery.slug])).status_code, 403)
    response = self.client.post(reverse("galleries:delete_gallery", kwargs={"slug": self.gallery.slug}))
    self.assertEqual(response.status_code, 403)
    self.assertTrue(Gallery.objects.filter(pk=self.gallery.pk).exists())

  def test_superuser_can_edit(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.get(reverse("galleries:edit", args=[self.gallery.slug]))
    self.assertEqual(response.status_code, 200)


class GallerySlugResolutionTest(GalleryBaseTestCase):
  """A gallery URL carries the bare slug: it must resolve inside a single tenant."""

  def _login_superuser(self):
    self.client.logout()
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    # what TenantMiddleware leaves for a platform superuser: no tenant active
    set_current_tenant(None)

  def tearDown(self):
    set_current_tenant(Tenant.get_default())
    super().tearDown()

  def test_superuser_lookup_prefers_the_default_tenant(self):
    """Two tenants sharing a slug must not make the detail view raise
    MultipleObjectsReturned: the default tenant's gallery is served."""
    other = Tenant.objects.create(name="Other family", slug="other-gallery-family")
    with tenant_context(other):
      Gallery.objects.create(name="Shared gallery")
    mine = Gallery.objects.create(name="Shared gallery")  # default tenant, active in setUp
    self._login_superuser()
    response = self.client.get(reverse("galleries:detail", args=[mine.slug]))
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["gallery"].pk, mine.pk)

  def test_ambiguous_slug_is_a_404(self):
    """A slug shared by several tenants (and absent from the default one) cannot be
    addressed by a flat URL: 404 with a message, never a 500."""
    for slug in ("amb-a", "amb-b"):
      tenant = Tenant.objects.create(name=slug, slug=slug)
      with tenant_context(tenant):
        Gallery.objects.create(name="Reunion")
    self._login_superuser()
    self.assertEqual(self.client.get(reverse("galleries:detail", args=["reunion"])).status_code, 404)


class GalleryDescriptionSanitizationTest(GalleryBaseTestCase):
  """Rich-text gallery description must be sanitized at render time (stored XSS regression)."""

  def test_gallery_description_scripts_stripped(self):
    gal = Gallery(name=get_gallery_name(), description="<p>ok</p><script>alert(1)</script><img src=x onerror=alert(2)>")
    gal.save()
    for url in (reverse("galleries:detail", args=[gal.slug]), reverse("galleries:galleries")):
      response = self.client.get(url)
      self.assertEqual(response.status_code, 200)
      self.assertContains(response, "<p>ok</p>")
      self.assertNotContains(response, "<script>")
      self.assertNotContains(response, "onerror")
