from django import forms
from .models import TROVE_FILE_EXTENSIONS, Trove
from core.widgets import RichTextarea


class TreasureForm(forms.ModelForm):
  class Meta:
    model = Trove
    fields = ["title", "description", "picture", "file", "url", "category"]
    widgets = {
      "description": RichTextarea(),
      "file": forms.FileInput(attrs={"accept": ",".join(f".{ext}" for ext in TROVE_FILE_EXTENSIONS)}),
    }
