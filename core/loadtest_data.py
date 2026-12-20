"""Realistic load-test content generator for a dedicated tenant.

Runs inside the production image (Django + Pillow only) so it can be invoked
with ``docker compose exec`` on a staging deployment. Everything is derived
from a seeded ``random.Random`` so two runs with the same options produce the
same shape of data.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image, ImageDraw

from chat.models import ChatMessage, ChatRoom, PrivateChatRoom
from classified_ads.categories import CATEGORIES
from classified_ads.models import AdPhoto, ClassifiedAd
from core.models import NotificationEvent
from forum.models import Comment, Message, Post
from galleries.models import Gallery, Photo
from members.models import Address, Family, LoginTrace, Member
from polls.models import (
  ChoiceAnswer,
  DateTimeAnswer,
  MultiChoiceAnswer,
  Poll,
  PollAnswer,
  Question,
  TextAnswer,
  YesNoAnswer,
)
from tenants.scoping import tenant_context
from troves.models import Trove

FIRST_NAMES = [
  "Camille", "Louis", "Emma", "Gabriel", "Léa", "Hugo", "Chloé", "Nathan", "Manon", "Lucas",
  "Juliette", "Théo", "Sarah", "Antoine", "Clara", "Maxime", "Inès", "Paul", "Léonie", "Arthur",
  "Zoé", "Raphaël", "Alice", "Tom", "Élise", "Victor", "Margaux", "Simon", "Lucie", "Mathis",
  "Jeanne", "Baptiste", "Nina", "Clément", "Eva", "Julien", "Océane", "Étienne", "Maëlle", "Thomas",
  "Céline", "Nicolas", "Aurélie", "Sébastien", "Sophie", "Laurent", "Marie", "Pierre", "Julie", "Alexandre",
]  # fmt: skip

LAST_NAMES = [
  "Martin", "Bernard", "Dubois", "Thomas", "Robert", "Richard", "Petit", "Durand", "Leroy", "Moreau",
  "Simon", "Laurent", "Lefebvre", "Michel", "Garcia", "David", "Bertrand", "Roux", "Vincent", "Fournier",
  "Morel", "Girard", "André", "Lefèvre", "Mercier", "Dupont", "Lambert", "Bonnet", "François", "Martinez",
  "Legrand", "Garnier", "Faure", "Rousseau", "Blanc", "Guérin", "Muller", "Henry", "Roussel", "Nicolas",
  "Perrin", "Morin", "Mathieu", "Clément", "Gauthier", "Dumont", "Lopez", "Fontaine", "Chevalier", "Robin",
]  # fmt: skip

CITIES = [
  ("Paris", "75011"), ("Lyon", "69003"), ("Marseille", "13006"), ("Nantes", "44000"),
  ("Bordeaux", "33000"), ("Toulouse", "31000"), ("Lille", "59000"), ("Rennes", "35000"),
  ("Strasbourg", "67000"), ("Montpellier", "34000"), ("Grenoble", "38000"), ("Dijon", "21000"),
  ("Angers", "49000"), ("Reims", "51100"), ("Brest", "29200"), ("Tours", "37000"),
  ("Poitiers", "86000"), ("Annecy", "74000"), ("Clermont-Ferrand", "63000"), ("Rouen", "76000"),
]  # fmt: skip

STREETS = [
  "Rue des Lilas", "Avenue Victor Hugo", "Boulevard de la République", "Rue du Moulin",
  "Place du Marché", "Chemin des Pins", "Rue de la Gare", "Avenue des Tilleuls",
  "Impasse du Verger", "Rue Nationale", "Quai des Pêcheurs", "Allée des Rosiers",
]  # fmt: skip

GALLERY_NAMES = [
  "Vacances en Bretagne", "Noël en famille", "Mariage de Julie et Thomas", "Anniversaire de mamie",
  "Randonnée dans les Alpes", "Été 2024", "Vieux albums", "La maison de campagne",
  "Baptême de Léo", "Cousinade de Pâques", "Voyage au Portugal", "Petits-enfants",
  "Fête des 80 ans", "Marché de Noël", "Le potager", "Souvenirs de l'école",
]  # fmt: skip

GALLERY_DESCRIPTIONS = [
  "Quelques souvenirs partagés avec la famille.",
  "Photos prises pendant les retrouvailles.",
  "Album souvenir à compléter ensemble.",
  "Instants choisis de cette journée.",
  "Une sélection des meilleurs moments.",
]

FORUM_TITLES = [
  "Idées de menu pour la cousinade", "Qui vient cet été ?", "Recette de la tarte aux pommes",
  "Photos de la maison", "Anniversaire de Papy", "Préparation du mariage", "Bonnes adresses de vacances",
  "Comment retrouver un acte ancien ?", "Projet de voyage en Espagne", "Conseils pour le potager",
  "Livre à recommander", "Question sur le GEDCOM", "Réunion de famille en septembre", "Rénovation du grenier",
]  # fmt: skip

FORUM_MESSAGES = [
  "Bonjour à tous, je pense qu'on pourrait organiser cela début juillet, qu'en pensez-vous ?",
  "De mon côté je suis disponible le week-end du 12, mais pas la semaine suivante.",
  "J'ai retrouvé de vieilles photos dans le grenier, je vais les scanner et les partager.",
  "Merci pour l'information, je transmets à mes parents qui seront ravis.",
  "On peut prévoir un repas partagé, chacun amène une spécialité de sa région.",
  "Je m'occupe de réserver la salle communale si vous êtes partants.",
  "Quelqu'un a-t-il les coordonnées du photographe de l'époque ?",
  "Très bonne idée ! Je peux m'occuper des boissons et de la vaisselle.",
  "Je serai un peu en retard, le train arrive vers 11 h.",
  "Est-ce que quelqu'un peut passer prendre mamie en voiture ?",
  "J'ai ajouté un album avec les clichés de l'année dernière.",
  "Pour info, la date limite d'inscription est fixée au 15 juin.",
]  # fmt: skip

COMMENTS = [
  "Bien vu !", "Merci pour l'info.", "Je confirme.", "Très bonne idée.", "Compte sur moi.",
  "Je regarde et je te tiens au courant.", "Parfait, merci !", "Qui s'occupe de la réservation ?",
]  # fmt: skip

CHAT_ROOM_NAMES = [
  "Café du matin", "Cousinade 2026", "Cuisine et recettes", "Les vacances", "Généalogie",
  "Photos et souvenirs", "Les nouveaux", "Coin des parents", "Sorties du week-end", "Bons plans",
]  # fmt: skip

CHAT_MESSAGES = [
  "Coucou tout le monde !", "Qui est disponible samedi pour un café ?", "Je viens de partager de nouvelles photos.",
  "Super, merci !", "On se retrouve à quelle heure ?", "N'oubliez pas le repas de dimanche.",
  "Quelqu'un a la recette du gâteau au chocolat ?", "Bonne journée à tous !", "J'adore cette photo !",
  "Je mets à jour la liste des participants.", "On a bien avancé sur les préparatifs.", "À ce soir !",
]  # fmt: skip

POLL_TITLES = [
  "Où organiser la cousinade ?", "Quel mois pour la réunion ?", "Menu du grand repas", "Activités du week-end",
  "Choix de la destination de vacances", "Date du prochain anniversaire", "Idées de cadeaux",
]  # fmt: skip

POLL_OPTIONS = ["Oui, tout à fait", "Plutôt oui", "Plutôt non", "Pas du tout"]
POLL_TEXT_ANSWERS = ["Très bonne idée.", "Je suis partant.", "À voir selon la météo.", "Peu importe pour moi."]

AD_TITLES = [
  "Table en chêne massif", "Vélo de ville enfant", "Canapé en tissu gris", "Appareil photo argentique",
  "Lot de livres anciens", "Tondeuse électrique", "Lit bébé en bois", "Machine à café",
  "Fauteuil de jardin", "Lot de vaisselle", "Ordinateur portable", "Trottinette",
]  # fmt: skip

AD_DESCRIPTIONS = [
  "Très bon état, peu servi, vendu pour cause de déménagement.",
  "À retirer sur place, me contacter par message privé.",
  "Quelques traces d'usure mais fonctionne parfaitement.",
  "Prix négociable dans la limite du raisonnable.",
  "Idéal pour équiper un jeune ménage ou une résidence secondaire.",
]

TROVE_TITLES = [
  "Recette de la grand-mère",
  "Lettre de 1947",
  "Photo de la ferme familiale",
  "Chanson des cousins",
  "Arbre généalogique de la branche maternelle",
  "Carnet de voyage en Italie",
  "Recettes de Noël",
  "Histoire du village",
  "Affiche de la première cousinade",
  "Poème de tonton Paul",
]

USER_AGENTS = [
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
]

PHOTO_WIDTH = 1280
PHOTO_HEIGHT = 960
AD_PHOTO_WIDTH = 800
AD_PHOTO_HEIGHT = 600
AVATAR_SIZE = 256
TROVE_WIDTH = 800
TROVE_HEIGHT = 600


def make_jpeg(rng: random.Random, width: int, height: int, label: str, quality: int = 82) -> bytes:
  """Generate a colorful, photo-sized JPEG so storage/thumbnails behave like real uploads."""
  base = (rng.randint(20, 120), rng.randint(20, 120), rng.randint(20, 120))
  img = Image.new("RGB", (width, height), base)
  draw = ImageDraw.Draw(img)
  bands = 18
  band_h = max(1, height // bands)
  for y in range(0, height, band_h):
    shade = rng.randint(0, 90)
    color = tuple(min(255, c + shade) for c in base)
    draw.rectangle([0, y, width, y + band_h], fill=color)
  for _ in range(14):
    x1, y1 = rng.randint(0, width - 1), rng.randint(0, height - 1)
    x2, y2 = min(width, x1 + rng.randint(width // 8, width // 2)), min(height, y1 + rng.randint(height // 8, height // 2))
    color = (rng.randint(40, 235), rng.randint(40, 235), rng.randint(40, 235))
    if rng.random() < 0.5:
      draw.ellipse([x1, y1, x2, y2], fill=color)
    else:
      draw.rectangle([x1, y1, x2, y2], fill=color)
  draw.text((16, 16), label, fill=(255, 255, 255))
  buffer = BytesIO()
  img.save(buffer, format="JPEG", quality=quality)
  return buffer.getvalue()


def upgrade_tenant_plan(tenant):
  """Put a SaaS tenant on its highest plan when the optional ``saas`` app is installed.

  Upstream has no billing/plan models; on the SaaS deployment the quota signals
  would block a large load-test tenant at the free-plan member limit, so lift it
  before creating anything.
  """
  if not apps.is_installed("saas"):
    return None
  from saas.models import Plan, TenantSubscription

  plan = Plan.objects.order_by("-level").first()
  if plan is None:
    return None
  TenantSubscription.objects.update_or_create(tenant=tenant, defaults={"plan": plan})
  return plan


def _seed_members(tenant, rng: random.Random, count: int, password: str) -> list[Member]:
  if count <= 0:
    return []
  families = [
    Family.objects.create(name=f"Famille {rng.choice(LAST_NAMES)} {i + 1}") for i in range(max(1, (count + 9) // 10))
  ]
  addresses = [
    Address.objects.create(
      number_and_street=f"{rng.randint(1, 180)} {rng.choice(STREETS)}",
      zip_code=zip_code,
      city=city,
      country="France",
    )
    for city, zip_code in (rng.choice(CITIES) for _ in range(max(1, (count + 19) // 20)))
  ]
  members: list[Member] = []
  for i in range(count):
    first_name = rng.choice(FIRST_NAMES)
    last_name = rng.choice(LAST_NAMES)
    extra = {
      "tenant": tenant,
      "is_active": True,
      "privacy_consent": True,
      "birthdate": date(1940, 1, 1) + timedelta(days=rng.randint(0, 65 * 365)),
      "phone": f"06 {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}",
      "family": rng.choice(families),
      "address": rng.choice(addresses),
      "description": rng.choice(GALLERY_DESCRIPTIONS),
      "hobbies": rng.choice(["Lecture, jardinage", "Cuisine, voyages", "Photo, randonnée", "Musique, bricolage"]),
      "role": Member.Role.ADMIN if i == 0 else Member.Role.MEMBER,
      "email_batch_frequency": rng.choice(["immediate", "daily", "weekly"]),
    }
    if i % 7 == 0:
      extra["avatar"] = ContentFile(make_jpeg(rng, AVATAR_SIZE, AVATAR_SIZE, f"Avatar {i + 1}"), name=f"avatar-{i + 1}.jpg")
    member = Member.objects.create_member(
      username=f"{first_name.lower()}.{last_name.lower()}.{tenant.slug}.{i + 1}",
      email=f"lt-{tenant.slug}-{i + 1:04d}@example.com",
      password=password,
      first_name=first_name,
      last_name=last_name,
      **extra,
    )
    members.append(member)
  for member in members:
    others = [other for other in members if other.pk != member.pk]
    if others:
      member.followers.add(*rng.sample(others, min(len(others), rng.randint(3, 8))))
  return members


def _seed_galleries(tenant, rng: random.Random, members: list[Member], count: int, photos_per_gallery: int) -> list[Gallery]:
  if count <= 0 or not members:
    return []
  children_count = count // 3
  roots_count = count - children_count
  galleries: list[Gallery] = []
  for i in range(roots_count):
    galleries.append(
      Gallery.objects.create(
        name=f"{rng.choice(GALLERY_NAMES)} {i + 1}",
        description=rng.choice(GALLERY_DESCRIPTIONS),
        owner=rng.choice(members),
      )
    )
  roots = list(galleries)
  for i in range(children_count):
    galleries.append(
      Gallery.objects.create(
        name=f"{rng.choice(GALLERY_NAMES)} {roots_count + i + 1}",
        description=rng.choice(GALLERY_DESCRIPTIONS),
        owner=rng.choice(members),
        parent=rng.choice(roots),
      )
    )
  photo_index = 0
  for gallery in galleries:
    photos_here: list[Photo] = []
    for j in range(max(0, photos_per_gallery)):
      photo_index += 1
      photo = Photo.objects.create(
        gallery=gallery,
        name=f"Photo {j + 1}",
        description=rng.choice(GALLERY_DESCRIPTIONS),
        date=date.today() - timedelta(days=rng.randint(0, 3650)),
        uploaded_by=gallery.owner,
        image=ContentFile(
          make_jpeg(rng, PHOTO_WIDTH, PHOTO_HEIGHT, f"Photo {photo_index}"),
          name=f"photo-{photo_index}.jpg",
        ),
      )
      photos_here.append(photo)
    if photos_here:
      Gallery.unscoped.filter(pk=gallery.pk).update(cover=photos_here[0])
  return galleries


def _seed_forum(tenant, rng: random.Random, members: list[Member], threads: int) -> list[Post]:
  if threads <= 0 or not members:
    return []
  posts: list[Post] = []
  for i in range(threads):
    author = rng.choice(members)
    first = Message.objects.create(
      author=author,
      content=f"{rng.choice(FORUM_TITLES)} — {rng.choice(FORUM_MESSAGES)}",
    )
    post = Post.objects.create(title=f"{rng.choice(FORUM_TITLES)} ({i + 1})", first_message=first)
    first.post = post
    first.save(update_fields=["post"])
    post.followers.add(*rng.sample(members, min(len(members), rng.randint(2, 6))))
    posts.append(post)
    for _ in range(rng.randint(4, 9)):
      reply = Message.objects.create(
        author=rng.choice(members),
        post=post,
        content=" ".join(rng.choice(FORUM_MESSAGES) for _ in range(rng.randint(1, 2))),
      )
      for _ in range(rng.randint(0, 2)):
        Comment.objects.create(
          author=rng.choice(members),
          message=reply,
          content=rng.choice(COMMENTS),
        )
  return posts


def _seed_chat(tenant, rng: random.Random, members: list[Member], public_rooms: int, messages_per_room: int) -> None:
  if not members or public_rooms <= 0:
    return
  rooms: list[ChatRoom] = []
  for i in range(public_rooms):
    room = ChatRoom.objects.create(name=f"{rng.choice(CHAT_ROOM_NAMES)} {i + 1}")
    room.followers.add(*rng.sample(members, min(len(members), rng.randint(8, min(40, len(members) + 8)))))
    rooms.append(room)
  private_count = max(1, public_rooms // 2)
  for i in range(private_count):
    room = PrivateChatRoom.objects.create(name=f"Groupe privé {i + 1}")
    room.admins.add(*rng.sample(members, min(len(members), rng.randint(1, 2))))
    room.followers.add(*rng.sample(members, min(len(members), rng.randint(3, 10))))
    rooms.append(room)
  for room in rooms:
    last_messages: list[ChatMessage] = []
    for _ in range(max(0, messages_per_room)):
      message = ChatMessage.objects.create(member=rng.choice(members), room=room, content=rng.choice(CHAT_MESSAGES))
      last_messages.append(message)
    for message in last_messages[-5:]:
      readers = rng.sample(members, min(len(members), rng.randint(2, 8)))
      message.read_by.add(*readers)


def _create_poll_answer(poll_answer: PollAnswer, question: Question, rng: random.Random) -> None:
  if question.question_type == Question.YESNO_QUESTION:
    YesNoAnswer.objects.create(poll_answer=poll_answer, question=question, answer=rng.choice([True, False]))
  elif question.question_type == Question.SINGLECHOICE_QUESTION:
    ChoiceAnswer.objects.create(
      poll_answer=poll_answer,
      question=question,
      answer=rng.choice(question.possible_choices or ["Option A"]),
    )
  elif question.question_type == Question.MULTICHOICES_QUESTION:
    choices = question.possible_choices or ["Option A"]
    MultiChoiceAnswer.objects.create(
      poll_answer=poll_answer,
      question=question,
      answer=rng.sample(choices, rng.randint(1, len(choices))),
    )
  elif question.question_type == Question.OPENTEXT_QUESTION:
    TextAnswer.objects.create(poll_answer=poll_answer, question=question, answer=rng.choice(POLL_TEXT_ANSWERS))
  elif question.question_type == Question.DATE_QUESTION:
    DateTimeAnswer.objects.create(
      poll_answer=poll_answer,
      question=question,
      answer=timezone.now() + timedelta(days=rng.randint(1, 60)),
    )


def _seed_polls(tenant, rng: random.Random, members: list[Member], count: int) -> None:
  if count <= 0 or not members:
    return
  question_types = [
    Question.YESNO_QUESTION,
    Question.SINGLECHOICE_QUESTION,
    Question.MULTICHOICES_QUESTION,
    Question.OPENTEXT_QUESTION,
    Question.DATE_QUESTION,
  ]
  for i in range(count):
    poll = Poll.objects.create(
      title=f"{rng.choice(POLL_TITLES)} ({i + 1})",
      description=rng.choice(GALLERY_DESCRIPTIONS),
      owner=rng.choice(members),
    )
    questions: list[Question] = []
    for qtype in rng.sample(question_types, rng.randint(2, 4)):
      choices: list[str] = []
      if qtype in Question.CHOICE_TYPES:
        choices = rng.sample(POLL_OPTIONS, rng.randint(2, len(POLL_OPTIONS)))
      questions.append(
        Question.objects.create(
          poll=poll,
          question_text=rng.choice([
            "Êtes-vous d'accord avec cette proposition ?",
            "Quelle option préférez-vous ?",
            "Quelles dates vous conviennent ?",
            "Avez-vous des remarques ?",
          ]),
          question_type=qtype,
          possible_choices=choices,
        )
      )
    voters = rng.sample(members, rng.randint(1, min(30, len(members))))
    for member in voters:
      poll_answer = PollAnswer.objects.create(poll=poll, member=member)
      for question in questions:
        _create_poll_answer(poll_answer, question, rng)


def _seed_ads(tenant, rng: random.Random, members: list[Member], count: int) -> None:
  if count <= 0 or not members:
    return
  categories = list(CATEGORIES.keys())
  for i in range(count):
    category = rng.choice(categories)
    subcategory = rng.choice(list(CATEGORIES[category]["subcategories"].keys()))
    ad = ClassifiedAd.objects.create(
      title=f"{rng.choice(AD_TITLES)} ({i + 1})",
      category=category,
      subcategory=subcategory,
      description=rng.choice(AD_DESCRIPTIONS),
      price=f"{rng.randint(5, 900)} €",
      location=rng.choice(CITIES)[0],
      shipping_method=rng.choice(["pickup", "shipping", "both"]),
      item_status=rng.choice(["new", "like_new", "very_good", "good", "fair"]),
      ad_status="for_sale",
      owner=rng.choice(members),
    )
    for j in range(2):
      AdPhoto.objects.create(
        ad=ad,
        image=ContentFile(
          make_jpeg(rng, AD_PHOTO_WIDTH, AD_PHOTO_HEIGHT, f"Ad {i + 1} photo {j + 1}"),
          name=f"ad-{i + 1}-{j + 1}.jpg",
        ),
      )


def _seed_troves(tenant, rng: random.Random, members: list[Member], count: int) -> None:
  if count <= 0 or not members:
    return
  categories = [key for key, _ in Trove.CATEGORY_CHOICES]
  for i in range(count):
    Trove.objects.create(
      title=f"{rng.choice(TROVE_TITLES)} ({i + 1})",
      description=rng.choice(AD_DESCRIPTIONS),
      category=rng.choice(categories),
      owner=rng.choice(members),
      picture=ContentFile(
        make_jpeg(rng, TROVE_WIDTH, TROVE_HEIGHT, f"Trove {i + 1}"),
        name=f"trove-{i + 1}.jpg",
      ),
    )


def _seed_history(
  tenant,
  rng: random.Random,
  members: list[Member],
  posts: list[Post],
  logins: int,
  notifications: int,
) -> None:
  if not members:
    return
  for _ in range(max(0, logins)):
    city, zip_code = rng.choice(CITIES)
    country_code = "FR"
    LoginTrace.objects.create(
      user=rng.choice(members),
      ip=f"203.0.113.{rng.randint(1, 254)}",
      country_code=country_code,
      ip_info={"country_code": country_code, "city": city, "postal": zip_code},
      user_agent=rng.choice(USER_AGENTS),
    )
  if posts and notifications > 0:
    post_type = ContentType.objects.get_for_model(Post)
    message_type = ContentType.objects.get_for_model(Message)
    messages = list(Message.objects.filter(post__in=posts))
    for _ in range(notifications):
      post = rng.choice(posts)
      message = rng.choice(messages) if messages else post.first_message
      NotificationEvent.objects.create(
        member=rng.choice(members),
        author=message.author,
        followed_content_type=post_type,
        followed_object_id=post.pk,
        new_content_type=message_type,
        new_object_id=message.pk,
        followed_object_url=f"/posts/{post.pk}/",
      )


def seed_loadtest_data(
  *,
  tenant,
  members: int,
  galleries: int,
  photos_per_gallery: int,
  threads: int,
  chat_rooms: int,
  messages_per_room: int,
  polls: int,
  ads: int,
  troves: int,
  logins: int,
  notifications: int,
  seed: int,
  password: str,
  users_file: str | None = None,
) -> dict[str, int]:
  """Fill ``tenant`` with realistic content and return the created counts."""
  rng = random.Random(seed)  # nosec B311 - deterministic test data, not security-sensitive
  with tenant_context(tenant):
    created_members = _seed_members(tenant, rng, members, password)
    created_galleries = _seed_galleries(tenant, rng, created_members, galleries, photos_per_gallery)
    created_posts = _seed_forum(tenant, rng, created_members, threads)
    _seed_chat(tenant, rng, created_members, chat_rooms, messages_per_room)
    _seed_polls(tenant, rng, created_members, polls)
    _seed_ads(tenant, rng, created_members, ads)
    _seed_troves(tenant, rng, created_members, troves)
    _seed_history(tenant, rng, created_members, created_posts, logins, notifications)
  if users_file and created_members:
    path = Path(users_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = ["email,password"] + [f"{member.email},{password}" for member in created_members]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
  return {
    "members": len(created_members),
    "galleries": len(created_galleries),
    "photos": len(created_galleries) * max(0, photos_per_gallery),
    "threads": len(created_posts),
    "chat_rooms": chat_rooms + max(1, chat_rooms // 2) if chat_rooms > 0 and created_members else 0,
    "polls": max(0, polls) if created_members else 0,
    "ads": max(0, ads) if created_members else 0,
    "troves": max(0, troves) if created_members else 0,
  }
