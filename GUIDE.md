# Quality Router setup guide

[Quick start](README.md#install) · [Custom models](#use-your-own-models) · [Preset roles](#which-model-does-what) · [OpenRouter](#optional-openrouter-workers-in-the-built-in-preset)

## Installation options

The [quick start](README.md#install) installs the current branch. To pin a [release](https://github.com/JediPieHut/hermes-quality-router/releases), add `--ref` followed by the full 40-character commit SHA to the install command.

The setup helper checks the active profile and refuses to replace another custom delegation backend. It doesn't change your main model, sign you in, enable spending or schedule a job.

If `/quality` is missing after a restart, check `hermes plugins info quality-router` and `hermes config get delegation.backend` in the same profile. The backend should be `quality`.

<details>
<summary>Install from a release ZIP or a local checkout</summary>

Extract the [release](https://github.com/JediPieHut/hermes-quality-router/releases/latest) and open a terminal in the folder containing `plugin.yaml`. For a fresh install only:

```sh
home="${HERMES_HOME:-$HOME/.hermes}"
mkdir -p "$home/plugins" && mkdir "$home/plugins/quality-router" && cp -R . "$home/plugins/quality-router/"
```

```sh
hermes plugins enable quality-router
```

Run the [backend helper](README.md#install) from the quick start. Use a clean source tree, since this copies the whole folder. Don't use both installation methods.

</details>

## Use your own models

Run `hermes config path` to find the active profile's `config.yaml`. Merge one example into it, keeping existing `delegation`, `backends` and `providers` entries. Don't paste a second copy of a top-level key. Restart Hermes and open a fresh chat after editing.

| Setup | Start here | What you need |
| --- | --- | --- |
| OpenRouter only | [openrouter.yaml](examples/openrouter.yaml) | An OpenRouter key in Hermes and access to the selected models |
| Local worker and API specialists | [mixed.yaml](examples/mixed.yaml) | A local server and the providers you choose to keep |
| Local workers only | [local.yaml](examples/local.yaml) | An OpenAI-compatible server with a tool-capable model |
| Codex and Claude preset | Omit the `quality` settings block | A Codex sign-in for the default worker and Claude access for Claude roles |

<img src="docs/custom.png" width="352" alt="The custom Desktop panel lists assigned models and a switch to skip metered routes">

*Desktop with the mixed example and sample events. Switch on Skip metered routes to keep local and subscription workers available without using roles you marked as metered.*

### One key, different jobs

This example uses one OpenRouter account for implementation and review. Replace the model IDs with ones available to you.

```yaml
delegation:
  backend: quality
  backends:
    quality:
      allow_metered: false
      routes:
        reason: {provider: openrouter, model: "openai/gpt-4.1-mini", billing: metered}
        review: {provider: openrouter, model: "anthropic/claude-sonnet-5.5", billing: metered}
```

Custom routes have no plugin spending cap. Workers receive delegated context and tool results. Set limits with your provider, then set `allow_metered: true` and enter `/quality metered` in each chat that needs paid workers. If every worker is metered, Hermes can chat but cannot delegate until you opt in. Use `/quality subscriptions` to switch paid workers off.

### Mix providers or run locally

Try `Use the review role to check this patch.` Each role needs a Hermes provider ID, an exact model ID and a billing label. Check that the model supports the task, such as image input for screenshots. Some providers need a separate Hermes plugin. Selecting a model does not confirm access or tool support.

- `reason` is the required default. Map any of `visual`, `creative`, `quick`, `review`, `finish`, `lead`, `bulk` and `extract` to other models. Unassigned roles use `reason` when allowed. Custom maps replace the preset, so you don't need nine accounts or a Codex fallback.
- Optionally set `reasoning_effort` on a role, for example `medium`, if that model supports it.
- Label each route `local`, `subscription` or `metered`. Only the last needs `allow_metered: true` and chat permission. OpenRouter requires `metered`. For other providers, the router trusts your labels. A mislabelled worker can still incur charges. Treat an uncertain route as metered.
- For a local server or private gateway, define a named provider under `providers` as in [mixed.yaml](examples/mixed.yaml). Point `base_url` at the trusted endpoint. For authentication, use Hermes's `key_env` setting on that provider. Put neither a key nor a URL in a role. `127.0.0.1` means the machine running Hermes, which may be different from your Desktop client.
- To combine a subscription with an API, replace `reason` in the OpenRouter example with `{provider: openai-codex, model: gpt-6.2-sol, billing: subscription}`. Use the actual model ID from your account. Your subscription can handle the default work while paid reviews remain optional.

Use literal provider and model IDs. The router rejects `${...}` references in the `quality` block.

Switching from the preset to custom routes requires fresh permission for paid workers. Editing an existing custom setup keeps the chat's permission. Run `/quality subscriptions` before changing providers if you want to review access again.

Hermes looks up each custom provider and its credentials. Custom routes bypass the preset's quota checks, $25 OpenRouter allowance, marker file and weekly model selection. Set spending limits at your providers. A separately scheduled benchmark keeps its own settings.

To restore the preset, remove the custom `quality` block under `delegation.backends` and restart Hermes.

## Chat controls and Desktop

<img src="docs/panel.png" width="352" alt="Desktop routing panel showing Auto choosing Professional, subscriptions only, reset times and two completed runs">

*Built-in preset in Hermes Desktop with sample data. The label shows both your selection and the mode Auto chose for this message.*

With `delegation.backend` set to `quality`, run `/quality` to see the current mode. Use `/quality professional` to set it or `/quality auto` to let Hermes choose again. A change applies from the next message and stays with that chat.

For one request, try `Keep this cheap` (Everyday with metered workers off) or `Get a second opinion` (the review role, Opus in the preset).

In Hermes Desktop, open the routing chip beside the composer to change modes and see recent events. The built-in preset shows **Subscriptions only**, usage and reset times. Custom setups show configured roles and, where enabled, Skip metered routes. The chip supports existing chats in the default profile. `/quality metered` allows paid workers in the current chat, and `/quality subscriptions` turns them off again.

If your Desktop client doesn't show the chip, use the helper on a machine with both Hermes and Desktop installed:

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --copy-desktop
```

For a remote gateway, the Python plugin belongs on the server. If Desktop needs the local extension, put `desktop/plugin.js` from the same release at `~/.hermes/desktop-plugins/quality-router/plugin.js` on the client. Reload Desktop. The chip needs the plugin API on the connected server. Don't install a second copy if you already see it.

## Which model does what?

These are the built-in assignments. The preset uses `openai-codex` and the experimental `claude-subscription-directsdk-experimental` provider. Use only providers and models your account supports and permits. The two metered workers are off by default.

| Option | Model | Job |
| --- | --- | --- |
| `reason` | GPT-6.2 Sol via Codex | Default worker and policy fallback. Plans, analyses, debugs and changes code. |
| `visual` | GPT-6.1 Terra via Codex | Checks screenshots, interfaces and layouts. |
| `creative` | Claude Sonnet 5.5 | Writes drafts and copy, suggests names and explores ideas. |
| `quick` | Claude Haiku 5.5 | Handles small lookups and trivial edits. |
| `review` | Claude Opus 5.5 | Gives a second opinion on finished work. |
| `finish` | Claude Fable 5.2 | Produces exceptional concepts and final prose from a short brief. |
| `lead` | GPT-6.3 Astra via Codex | Gives independent technical judgement when Sol is insufficient. |
| `bulk` | DeepSeek Flash via OpenRouter by default | Processes high volumes of public text, such as batches of notices. |
| `extract` | Gemini Neon via OpenRouter by default | Pulls exact fields from bounded, more complex public documents. |

When GPT usage is high and Claude has room, the policy can send default Everyday work to Haiku or Professional work to Sonnet. Missing readings can block automatic Opus or Fable use. Naming a specialist can override some preferences, but it can't restore an exhausted usage window or enable a paid route.

## How the preset handles usage limits

Auto uses local English rules to classify a message. The `pre_llm_call` hook skips child chats and cron turns. A mode guides the main model, which decides whether to delegate and which `option` to request.

The `quality` backend checks GPT and Claude weekly usage, Claude's session window and Fable's weekly window. It caches complete readings for five minutes and partial readings for one minute.

The preset adjusts routing at 65%, 80% and 90% usage. It can ease a restriction as a reset approaches. For example, if GPT is at 82% with days to go and both Claude windows are below 65%, Sonnet can take a Professional reasoning task. An explicit request for Sol keeps it on Sol.

To save Fable's allowance for the final draft, try `Go all out. Use Fable to write the launch announcement from the verified release notes.` If Fable is out of quota, the preset can try Opus and then Sol.

Open **Model activity** to see recorded subagent runs. Open **Model choices** inside it to see which models the router picked. A provider can fail after selection. If both subscriptions run out, the task can fail rather than switch to a paid API.

See the [routing rules](policy.py), [model IDs and fallbacks](./__init__.py), [chat state](store.py) and [usage reader](meters.py). Edit custom routes in the Hermes config. Desktop shows assignments but does not edit model IDs.

## Optional OpenRouter workers in the built-in preset

Skip this section when using your own models or subscriptions alone. The Subscriptions only setting controls this plugin's delegated workers. It doesn't cover your main model, other tools, outside fallback settings or a separately scheduled benchmark.

<details>
<summary>Enable metered work for public text</summary>

Use a dedicated key with a provider-side spending limit. Configure `OPENROUTER_API_KEY` through Hermes. The optional key setting in `hermes plugins config quality-router` uses the shared Hermes variable, so changing it can affect other work. Keep the key and your Hermes OpenRouter provider on the same account and key for accurate readings.

To allow metered routing in this profile, first confirm `hermes config path` points to the home you intend to change. Then create this local marker:

```sh
(umask 077; set -C; printf 'enabled\n' > "${HERMES_HOME:-$HOME/.hermes}/quality-router.allow-metered")
```

New chats still start on subscriptions only. Enter `/quality metered` in the chat that needs it. Use `/quality subscriptions` to switch back. Remove the marker to disable metered access across the profile. Previously opted-in chats can resume metered use if you restore the marker.

The router compares reported monthly key usage with a US$25 allowance or less if the key has less room. It keeps a $1 dispatch reserve. The `llm_execution` middleware also checks current key usage, limits request size and output (4,096 tokens), and reserves the estimated cost of each request.

The router keeps each estimate for 15 minutes after the request ends to allow for billing delays. During that time, a charge may count twice. A crash can leave a reservation in place. Longer delays and other callers can push actual spending above the allowance. **Set a hard limit with your provider.**

The backend marks its metered worker requests. The middleware removes that marker before inference and leaves unrelated requests alone, even when they use the same model.

OpenRouter and its selected provider receive the worker’s full model request, including any delegated context, attachments and tool results in that request. The router does not scan or redact it. Use these roles only in chats where all of that material can be shared.

</details>

<details>
<summary>Compare OpenRouter models weekly</summary>

This is a separate paid job. It needs the marker and key above, even if all chats are subscriptions only. The setup helper only copies the script:

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --copy-weekly
```

With the Hermes scheduler running and a script interpreter that can import Hermes and `requests`, schedule it once:

```sh
hermes cron create "0 9 * * 1" --name "Quality Router benchmark" --script weekly_openrouter.py --no-agent --deliver local
```

The job checks the OpenRouter catalogue for new, changed and removed models. It tests a shortlist with synthetic notices and document revisions, never your conversations. It reserves up to $0.50 per week for probes, subject to key balance checks. No model gets tools during these tests.

A new model has to pass all four cases for its role, meet endpoint health and latency requirements and win two weeks running. If the current model got every case right, the new one must also cost at least 20% less on the test workload. Those small tests measure these two tasks only.

Only route data changes. The job saves the previous snapshot and never downloads code. A malformed or expired snapshot (15 days) sends unpriced roles back to Sol. Without a snapshot, the bundled routes apply. See [the decision code](weekly.py) and [test cases](or_probes.py).

</details>

## Data and permissions

- Hermes sends worker requests, including relevant context and tool results, to the providers you choose. Local workers do not make a cloud-based main chat local. Its account usage helpers can contact OpenAI and Anthropic. With local opt-in, the plugin also contacts OpenRouter for key usage and, if scheduled, catalogue, endpoint and benchmark requests.
- The tool execution middleware uses the chat ID supplied by Hermes for the duration of a delegation call. If Hermes cannot pass the session identity through to the backend (for example with some isolated plugin hosts), metered roles remain unavailable.
- The Desktop extension calls this plugin's dashboard API. The API reads session IDs and subagent run metadata from the default profile's `state.db` in read-only mode. It writes chat preferences through the router's own store.
- `plugin-data/quality-router/` holds chat IDs, settings, route decisions, timestamps, cached usage, reservations and optional benchmark data. The router doesn't save copies of prompts, API keys or subscription tokens there. Normal Hermes history and provider retention policies still apply.
- The setup helper invokes the local `hermes` CLI and can copy the Desktop component or weekly script. No telemetry, automatic code updates or background jobs start on installation.

## Remove it

Pause or remove the optional benchmark in `hermes cron list` using its job ID. Restore your previous delegation backend before disabling the plugin. For a standard installation:

```sh
hermes config set delegation.backend default
hermes plugins disable quality-router
```

Restart Hermes. Remove any manually copied Desktop file, weekly script and spend marker if you no longer want them. Local routing data remains in the profile until you remove it.