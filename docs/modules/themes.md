---
type: Module Reference
title: Themes & Customization
description: Per-family branding (name, logo, footer, copyright, dark mode, theme CSS) through tenant settings, plus the deployment-wide THEME_CSS default
tags: ["module", "themes"]
status: draft
stale_after: 2027-06-08
generated: { by: claude-code/glm-5.3-flash, at: 2026-09-05T11:16:06Z }
---

# Themes & Customization

Customization has two layers: per-family *settings* (branding strings,
booleans and a `theme_css` block stored in `TenantSettings.overrides`) and a
deployment-wide *default* (`THEME_CSS`). Family admins edit their theme from
the settings page; the operator sets the default with the env variable.

## Per-family branding

- The editable keys are those of `TENANT_SETTINGS_SPEC`
  (tenants/settings_overrides.py): `site_name`, `site_logo`,
  `site_copyright`, `site_footer`, `pdf_size`, `dark_mode`, `language_code`,
  `time_zone`, `birthday_days`, `allow_members_to_create_members`,
  `allow_members_to_invite_members`, `family_chart_root_person_id`.
- The family settings page (`tenants:settings`,
  tenants/views/views_settings.py) builds its form from that spec, shows the
  *effective* values (override if set, else the global Django setting), and
  stores only the deltas in `TenantSettings.overrides`; it then clears the
  tenant-settings and feature-flag caches.
- Templates read them through the `settings` context processor
  (core/context_processors.py): a curated `EXPOSED_SETTINGS` list exposed as
  `{{ settings.X }}`, with the current tenant's overrides layered on top by
  `tenants.settings_overrides.effective_overrides` — e.g.
  `{{ settings.SITE_FOOTER }}`, `{{ settings.SITE_COPYRIGHT }}`.
- `DARK_MODE` toggles Bulma's dark theme:
  core/templates/core/base.html renders `data-theme="dark"` when
  `{{ settings.DARK_MODE }}` is truthy.

## CSS assets

- The theme is an inline `<style>` in `core/templates/core/base.html`, fed by
  `settings.THEME_CSS`. The `THEME_CSS` environment variable is the
  deployment-wide default; a family admin overrides it from the settings page
  (`theme_css`, up to 64 KB). The form rejects a `</style>` sequence because
  the block is inlined unescaped.
- There is no public stylesheet file: a deployment that used to customize
  `media/public/theme.css` moves that CSS to `THEME_CSS` (or to each family's
  settings).
- Static assets themselves (Bulma, app CSS/JS) are WhiteNoise-served and not
  meant to be edited per deployment
  ([Architecture](/architecture.md#static-and-media)).

Quick decision guide: rename the family or change its footer → tenant
settings page; change colors/fonts → theme CSS in the family settings (or
the deployment `THEME_CSS`); hide a whole feature →
[Feature Flags](/modules/feature-flags.md).

# See also

- [Tenants](/apps/tenants.md#per-tenant-settings-tenantssettings_overridespy)
  — overrides storage and caching.
- [Core](/apps/core.md#feature-flags-and-context-processors) —
  `EXPOSED_SETTINGS` and `settings` in templates.
- [Protected Media](/modules/protected-media.md) — public media serving (e.g.
  family logos).
- [Conventions](/conventions.md#templates-settings-exposure-and-theming).
- User manual: <https://cousinsmatter.com/en/customizing/>
  (Settings, Custom footer, Themes sections).
