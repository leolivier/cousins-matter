import random
import os
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import mail
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _
from core.utils import protected_media_url
from members.tests.tests_member import MemberTestCase
from classified_ads.forms import ClassifiedAdForm, AdPhotoForm
from classified_ads.models import Categories, ClassifiedAd, AdPhoto
from classified_ads.views import CreateAdView, UpdateAdView, AdPhotoAddView


def create_test_image():
  "Creates a dummy image file with minimal binary content and random ending"
  # 1 pixel gif with 1 bit per pixel
  image_content = (
    b"GIF89a\x01\x00\x01\x00\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"  # noqa
  )
  # Adds between 1 and 16 random bytes at the end
  random_padding = os.urandom(random.randint(1, 16))
  return SimpleUploadedFile(
    name="test_image.gif",
    content=image_content + random_padding,
    content_type="image/gif",
  )


class ClassifiedAdBaseTestCase(MemberTestCase):
  model = ClassifiedAd
  template_name = "classified_ads/form.html"
  form_class = ClassifiedAdForm

  def setUp(self):
    super().setUp()
    self.ad = {
      "title": "My car",
      "category": "vehicles",
      "subcategory": "cars",
      "description": "I sell my car",
      "item_status": "good",
      "ad_status": "for_sale",
      "price": "100$",
      "location": "my house",
      "shipping_method": "pickup",
    }

  def tearDown(self):
    super().tearDown()
    ClassifiedAd.objects.all().delete()
    AdPhoto.objects.all().delete()

  def check_ad(self):
    self.assertEqual(ClassifiedAd.objects.count(), 1)
    ad = ClassifiedAd.objects.first()
    self.assertEqual(ad.title, self.ad["title"])
    self.assertEqual(ad.owner, self.member)
    self.assertEqual(ad.category, self.ad["category"])
    self.assertEqual(ad.subcategory, self.ad["subcategory"])
    self.assertEqual(ad.description, self.ad["description"])
    self.assertEqual(ad.item_status, self.ad["item_status"])
    self.assertEqual(ad.ad_status, self.ad["ad_status"])
    self.assertEqual(ad.price, self.ad["price"])
    self.assertEqual(ad.location, self.ad["location"])
    self.assertEqual(ad.shipping_method, self.ad["shipping_method"])
    return ad

  def check_ad_response(self, response):
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, self.ad["title"])
    self.assertContains(response, self.member.full_name)
    self.assertContains(response, _(Categories.display_category(self.ad["category"])))
    self.assertContains(
      response,
      _(Categories.display_subcategory(self.ad["category"], self.ad["subcategory"])),
    )
    self.assertContains(response, self.ad["price"])
    self.assertContains(
      response,
      _(dict(ClassifiedAd.ITEM_STATUS_TYPES).get(self.ad["item_status"])),
    )


class ClassifiedAdCreateTestCase(ClassifiedAdBaseTestCase):
  def test_create_ad(self):
    """Tests creating a classified ad."""
    url = reverse("classified_ads:create")
    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "classified_ads/form.html")
    self.assertIs(response.resolver_match.func.view_class, CreateAdView)

    response = self.client.post(url, self.ad, follow=True)
    self.check_ad_response(response)
    self.check_ad()


class ClassifiedAdUpdateTestCase(ClassifiedAdBaseTestCase):
  def test_update_ad(self):
    """Tests updating a classified ad."""
    response = self.client.get(reverse("classified_ads:update", kwargs={"pk": 9999}))
    self.assertEqual(response.status_code, 404)

    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)
    url = reverse("classified_ads:update", kwargs={"pk": ad.id})

    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "classified_ads/form.html")
    self.assertIs(response.resolver_match.func.view_class, UpdateAdView)

    # change price
    self.ad["price"] = "90$"

    response = self.client.post(url, self.ad, follow=True)
    self.check_ad_response(response)
    self.check_ad()

    # with self.assertRaises(ValidationError):
    #   self.client.post(url, self.ad)
    # self.assertEqual(ClassifiedAd.objects.count(), 1)

  def test_add_photos(self):
    """Tests adding photos to a classified ad."""
    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)
    url = reverse("classified_ads:add_photo", kwargs={"pk": ad.id})

    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "classified_ads/photo-form.html")
    self.assertIs(response.resolver_match.func.view_class, AdPhotoAddView)

    # add photos
    photos = []
    nphotos = 4
    for i in range(nphotos):
      photo = create_test_image()
      photos.append(photo)
      data = {"image": photo}
      form = AdPhotoForm(data=data, files={"image": photo})
      self.assertTrue(form.is_valid())

      response = self.client.post(url, data, format="multipart", follow=True)
      self.assertEqual(response.status_code, 200)

    ad = self.check_ad()
    self.assertEqual(AdPhoto.objects.count(), nphotos)
    for photo in AdPhoto.objects.all():
      self.assertEqual(photo.ad, ad)

    # delete photos
    for photo in AdPhoto.objects.all():
      url = reverse("classified_ads:delete_photo", kwargs={"pk": photo.id})
      response = self.client.post(url, follow=True, **{"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"})
      self.assertEqual(response.status_code, 200)
      self.assertEqual(AdPhoto.objects.count(), nphotos - 1)
      nphotos = nphotos - 1

    self.assertEqual(AdPhoto.objects.count(), 0)


class DeleteAdTestCase(ClassifiedAdBaseTestCase):
  def test_delete_ad(self):
    """Tests deleting a classified ad."""
    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)
    for i in range(2):
      image = create_test_image()
      AdPhoto.objects.create(ad=ad, image=image)
    self.assertEqual(AdPhoto.objects.count(), 2)
    self.assertEqual(AdPhoto.objects.filter(ad=ad).count(), 2)

    url = reverse("classified_ads:delete", kwargs={"pk": ad.id})

    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "core/common/confirm-delete-modal.html")

    response = self.client.post(url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(ClassifiedAd.objects.count(), 0)
    self.assertEqual(AdPhoto.objects.count(), 0)


class ListAdTestCase(ClassifiedAdBaseTestCase):
  def test_list_ad(self):
    """Tests listing classified ads."""
    self.ad["owner"] = self.member
    ad1 = ClassifiedAd.objects.create(**self.ad)
    self.ad2 = {
      "title": "My house",
      "category": "real_estate",
      "subcategory": "house",
      "description": "I sell my house",
      "item_status": "good",
      "ad_status": "for_sale",
      "price": "400.000$",
      "location": "my house",
      "shipping_method": "pickup",
      "owner": self.member,
    }
    ad2 = ClassifiedAd.objects.create(**self.ad2)

    url = reverse("classified_ads:list")
    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "classified_ads/list.html")
    self.assertEqual(ClassifiedAd.objects.count(), 2)

    for ad in [ad1, ad2]:
      self.assertContains(
        response,
        f"""
<div class="panel-block is-flex">
  <span class="is-flex-grow-1">
    <span class="panel-icon is-large">
      <i class="mdi mdi-24px mdi-file-document" aria-hidden="true"></i>
    </span>
    <span class="mx-1">{ad.display_category()}</span>/
    <span class="mx-1">{ad.display_subcategory()}</span>/
    <span class="mx-1 has-background-primary has-text-white">{ad.display_item_status()}</span>
    <a href="{reverse("classified_ads:detail", kwargs={"pk": ad.id})}">{ad.title}</a> ({ad.price})
  </span>
  <span>
    {
          _("Added by %(owner)s on %(date_created)s")
          % {
            "owner": ad.owner.full_name,  # noqa
            "date_created": formats.date_format(ad.date_created, "SHORT_DATE_FORMAT"),
          }
        }
  </span>
</div>
""",
        html=True,
      )


class DetailAdTestCase(ClassifiedAdBaseTestCase):
  def test_detail_ad(self):
    """
    Test that the detail view of an ad displays the ad's information and photos.
    """
    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)
    # add photos
    for i in range(4):
      image = create_test_image()
      AdPhoto.objects.create(ad=ad, image=image)

    url = reverse("classified_ads:detail", kwargs={"pk": ad.id})

    response = self.client.get(url)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "classified_ads/detail.html")
    localtime = timezone.localtime(ad.date_created)
    self.assertContains(
      response,
      f"""
<div class="panel-heading is-flex">
  <span class="icon is-medium mr-1">
    <i class="mdi mdi-24px mdi-file-document" aria-hidden="true"></i>
  </span>
  <span class="is-flex-grow-1">{ad.title}</span>
  <span>{
        _("Added by %(owner)s on %(date_created)s")
        % {"owner": ad.owner.full_name, "date_created": formats.date_format(localtime, "SHORT_DATETIME_FORMAT")}
      }</span>
</div>
<div class="panel-block is-flex">
  <div class="fixed-grid has-3-cols is-flex-grow-1">
    <div class="grid">
      <div class="cell"><strong>{_("Category")}:</strong>{ad.display_category()}</div>
      <div class="cell"><strong>{_("Subcategory")}:</strong>{ad.display_subcategory()}</div>
      <div class="cell"><strong>{_("State")}:</strong>{_(ad.display_item_status())}</div>
    </div>
  </div>
</div>
<div class="panel-block">
  <div class="content">
    {ad.description}
  </div>
</div>
<div class="panel-block is-flex">
  <div class="fixed-grid has-3-cols is-flex-grow-1">
    <div class="grid">
      <div class="cell"><strong>{_("Price")}:</strong>{ad.price}</div>
      <div class="cell"><strong>{_("Location")}:</strong>{ad.location}</div>
      <div class="cell"><strong>{_("Shipping")}:</strong>{_(ad.display_shipping_method())}</div>
    </div>
  </div>
</div>""",
      html=True,
    )

    for photo in ad.photos.all():
      self.assertContains(
        response,
        f"""
        <div
          class="cell has-text-centered photo-div"
          id="photo-{photo.id}"
        >
          <figure class="image thumbnail gallery-image"
            data-pk="{photo.id}"
            data-fullscreen="{protected_media_url(photo.image.name)}"
            data-swipe-url="{reverse("classified_ads:get_fullscreen_photo", kwargs={"pk": photo.id})}"
          >
            <img src="{protected_media_url(photo.thumbnail.name)}" alt="{_("Photo")}" loading="lazy" decoding="async">
          </figure>
          <button hx-get="{reverse("classified_ads:delete_photo", kwargs={"pk": photo.id})}"
            type="button"
            hx-target="#modal"
            hx-swap="innerHTML"
            class="button delete delete-photo"
            title="{_("Delete")}">
          </button>
        </div>""",
        html=True,
      )

  def test_detail_ad_sanitizes_description(self):
    self.ad["owner"] = self.member
    self.ad["description"] = '<p>note</p><script>alert(1)</script><img src=x onerror="alert(2)">'
    ad = ClassifiedAd.objects.create(**self.ad)
    response = self.client.get(reverse("classified_ads:detail", kwargs={"pk": ad.id}))
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, "<p>note</p>")
    self.assertNotContains(response, "<script>")
    self.assertNotContains(response, "onerror")


class SendMessageTestCase(ClassifiedAdBaseTestCase):
  def test_send_message(self):
    """
    Test that when a user sends a message to another user (the owner of an ad),
    the owner receives an email with the message.
    """
    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)
    # create a sender and login
    sender = self.create_member(is_active=True)
    self.client.login(username=sender.email, password=sender.password)
    # send a message
    url = reverse("classified_ads:send_message", kwargs={"pk": ad.id})
    self.client.post(url, {"message": "Hello, how are you?"}, follow=True)
    # check the email to the owner to inform about the new message
    self.assertEqual(len(mail.outbox), 1)
    self.assertSequenceEqual(mail.outbox[0].recipients(), [ad.owner.email])
    subject = _("Message from %(username)s about ad %(title)s") % {
      "username": sender.full_name,
      "title": ad.title,
    }
    message = _("""Hello %(recipient)s,
%(username)s sent you the following message about ad %(title)s:
==========
%(message)s
==========
You can reply to him/her directly at this address: %(email)s.
Best,
The %(site_name)s admin team

%(site_url)s
""") % {
      "recipient": ad.owner.full_name,
      "username": sender.full_name,
      "title": ad.title,
      "message": "Hello, how are you?",
      "site_name": settings.SITE_NAME,
      "site_url": settings.SITE_DOMAIN,
      "email": sender.email,
    }

    self.assertEqual(mail.outbox[0].subject, subject)
    self.assertEqual(mail.outbox[0].body, message)


class ClassifiedAdFullscreenViewTests(ClassifiedAdBaseTestCase):
  def setUp(self):
    super().setUp()
    self.ad["owner"] = self.member
    ad = ClassifiedAd.objects.create(**self.ad)

    # Create 3 photos in order
    for i in range(3):
      image = create_test_image()
      AdPhoto.objects.create(ad=ad, image=image)

    self.photo1 = ad.photos.all()[0]
    self.photo2 = ad.photos.all()[1]
    self.photo3 = ad.photos.all()[2]

  def test_get_fullscreen_photo_none(self):
    """Tests getting a photo in fullscreen with no side parameter."""
    url = reverse("classified_ads:get_fullscreen_photo", args=[self.photo2.id])
    # HTMX request
    response = self.client.get(url, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "image")
    self.assertEqual(response.context["pk"], self.photo2.id)

  def test_get_fullscreen_photo_next(self):
    """Tests getting the next photo in fullscreen."""
    url = reverse("classified_ads:get_fullscreen_photo", args=[self.photo1.id])
    # Request next from photo 1 -> should get photo 2
    response = self.client.get(url, {"side": "next"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo2.id)

  def test_get_fullscreen_photo_prev(self):
    """Tests getting the previous photo in fullscreen."""
    url = reverse("classified_ads:get_fullscreen_photo", args=[self.photo3.id])
    # Request prev from photo 3 -> should get photo 2
    response = self.client.get(url, {"side": "prev"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo2.id)

  def test_get_fullscreen_photo_next_limit(self):
    """Tests getting the next photo from the last one (should stay on last)."""
    url = reverse("classified_ads:get_fullscreen_photo", args=[self.photo3.id])
    # Request next from photo 3 (last) -> should get photo 3
    response = self.client.get(url, {"side": "next"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo3.id)

  def test_get_fullscreen_photo_prev_limit(self):
    """Tests getting the previous photo from the first one (should stay on first)."""
    url = reverse("classified_ads:get_fullscreen_photo", args=[self.photo1.id])
    # Request prev from photo 1 (first) -> should get photo 1
    response = self.client.get(url, {"side": "prev"}, HTTP_HX_REQUEST="true")
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["pk"], self.photo1.id)
