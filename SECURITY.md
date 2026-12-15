# Reporting a security issue

[Report privately on GitHub](https://github.com/JediPieHut/hermes-quality-router/security/advisories/new). Include the plugin version, Hermes version, where you saw the problem and a minimal example using invented data. If private reporting is unavailable, open an issue asking for a private contact without including the details.

Do not attach a real profile, database, OAuth response, API key, chat export or uncropped Desktop screenshot. If a secret has already been shared, revoke or rotate it at the provider first.

## What providers can see

This is a native Hermes plugin. Review the pinned source before installing it. A worker receives the context and tool results that Hermes sends with its task. Routing does not inspect attachments for sensitive data, sandbox tools or override the provider’s retention policy.

## What the spending switch covers

The switch blocks the preset’s OpenRouter workers or custom roles labelled `metered`. OpenRouter requires `metered`. The router trusts the labels you set for other providers. It cannot verify that a provider treats a model as local or included in a subscription.

Set limits with your provider. Custom routes have no plugin spending cap. The switch does not cover the main model, other plugins, tools, external fallbacks or a separately scheduled benchmark.

If a route behaves unexpectedly, disable the plugin and pause any benchmark job before investigating.
