# Reporting a security issue

[Report privately on GitHub](https://github.com/brookewhatnall/hermes-quality-router/security/advisories/new). Include the plugin version, Hermes version, affected surface and a minimal example using invented data. If private reporting is unavailable, open an issue asking for a private contact without including the details.

Do not attach a real profile, database, OAuth response, API key, chat export or uncropped Desktop screenshot. If a secret has already been shared, revoke or rotate it at the provider first.

## Where the boundaries are

This is a native Hermes plugin. Review the pinned source before installing it. A model receiving a task can see what the parent delegates to it. Routing does not inspect attachments for sensitive data, sandbox tools or override the provider’s retention policy.

The chat spending switch restricts the preset’s OpenRouter workers or custom roles labelled `metered`. Local and subscription labels are operator declarations, not billing checks. Custom routes use Hermes credentials and provider settings. Set limits at the provider, since custom routes have no plugin spending cap. The switch does not control the cost of the main model, other plugins, tools, fallback settings outside this plugin or a separately scheduled benchmark. If a route behaves unexpectedly, disable the plugin and pause any benchmark job before investigating.
