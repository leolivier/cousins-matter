from allauth.account.views import LoginView


class MemberLoginView(LoginView):
  """allauth login view using the project's login template."""

  template_name = "members/login/login.html"
