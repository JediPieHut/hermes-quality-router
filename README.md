![Hermes Quality Router: one chat, different models for the work they do best](docs/banner.png)

# Hermes Quality Router

**Keep your favourite model in the chat. Give the work to specialists.**

Ask Hermes to fix a broken export, review the patch and write the release notes. Sol can fix the code, Opus can look for missed cases and Sonnet can explain what changed. You stay in one conversation, with the same model responsible for the answer.

Quality Router is a community plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent). It chooses workers by task, the quality you want and how much of your ChatGPT and Claude subscriptions is left. Price comes into play for two optional OpenRouter jobs. Both start **off**.

[Install](#install) · [See the controls](#pick-a-mode-for-this-chat) · [Meet the specialists](#which-model-does-what) · [Contribute](CONTRIBUTING.md) · [MIT licence](LICENSE)

## Install

Use Hermes Agent 1.0.2 or later on Linux or macOS with Git, Python 3 and the `delegate_task` tool enabled. Start with a working `openai-codex` sign-in for Sol, the default worker. Claude roles use Hermes's experimental `claude-subscription-directsdk-experimental` provider. Use only providers and models your account supports and permits. A subscription doesn't guarantee access to every model in the table.

For the default profile, review the [source](https://github.com/brookewhatnall/hermes-quality-router/releases) first. This is native code that runs with your Hermes permissions. The commands below install the current repository version. To pin a reviewed commit, add `--ref` followed by its full 40-character SHA to the install command.

```sh
hermes plugins install brookewhatnall/hermes-quality-router --enable
```

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --enable-backend
```

The helper checks the active profile and refuses to replace another custom delegation backend. It doesn't change your main model, sign you in, enable spending or schedule a job.

Restart your Hermes client and any gateway serving it when idle. Open a new chat, send a message, then enter `/quality`. Expect `auto` and `subscriptions only`. Try `/quality professional`, send a task, then use `/quality auto` to switch back. If the command is missing, check `hermes plugins info quality-router` and `hermes config get delegation.backend` in the same profile. The backend should be `quality`.

<details>
<summary>Install from a release ZIP or a local checkout</summary>

Extract the [release](https://github.com/brookewhatnall/hermes-quality-router/releases/latest) and open a terminal in the folder containing `plugin.yaml`. For a fresh install only:

```sh
home="${HERMES_HOME:-$HOME/.hermes}"
mkdir -p "$home/plugins" && mkdir "$home/plugins/quality-router" && cp -R . "$home/plugins/quality-router/"
```

```sh
hermes plugins enable quality-router
```

Run the backend helper above. Use a clean source tree, since this copies the whole folder. Don't use both installation methods.

</details>

## Try it on one project

In an Auto chat, ask `What does CSV stand for?` and Hermes gets an Everyday hint to answer directly. Next, ask `Fix the CSV export bug and add a unit test. Get a second opinion on the patch.` Auto can recognise that as Professional work. Hermes can send the fix to Sol and the finished patch to Opus for review.

For the launch itself, try `Go all out. Use Fable to write the launch announcement from the verified release notes.` That requests Exceptional for this turn. Hermes is prompted to give Fable a short brief for the final copy, leaving research and preparation to other workers or the main chat. If Fable's usage is exhausted, the router can try Opus and then Sol. Look at **Recent model events** to see the route decision separately from the recorded subagent run. These prompts illustrate the workflow, not a fixed sequence of model calls.

## Pick a mode for this chat

<img src="docs/panel.png" width="352" alt="Desktop routing panel showing Auto choosing Professional, subscriptions only, reset times and two completed runs">

*Hermes Desktop panel with sample data. The label shows both your selection and the mode Auto chose for this message.*

| Mode | What changes |
| --- | --- |
| Auto | Classifies each new message. A quick question, a bug fix and a flagship brief can get different treatment in the same chat. |
| Everyday | Keeps routine work light. Simple requests can stay with the main agent, and automatic Opus and Fable routes are held back. |
| Professional | Prompts Hermes to delegate implementation, test the result and ask for an independent review when it matters. |
| Exceptional | Prompts Hermes to use a short evidence brief for an original final pass with Fable when available. Use it for work where the final wording or concept matters. |

## Which model does what?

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

When GPT usage is under pressure and Claude has capacity, the policy can send default Everyday work to Haiku or Professional work to Sonnet. Missing readings can block automatic Opus or Fable use. Naming a specialist can override some preferences, but it can't restore an exhausted usage window or enable a paid route.

## Chat controls and Desktop

With `delegation.backend` set to `quality`, run `/quality` for the current setting or `/quality professional` to change it. `/quality auto` restores per-message classification. Changes apply from the next message and stay with that chat. For a one-turn instruction, try `Keep this cheap` (Everyday and subscriptions only) or `Get a second opinion` (requests Opus).

In Hermes Desktop, open the routing chip beside the composer to change modes, toggle **Subscriptions only**, and check usage, reset times and recent events. The chip supports existing chats in the default profile. `/quality metered` allows paid workers in the current chat, and `/quality subscriptions` turns them off again.

If your Desktop client doesn't show the chip, use the helper on a machine with both Hermes and Desktop installed:

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --copy-desktop
```

For a remote gateway, the Python plugin belongs on the server. If Desktop needs the local extension, put `desktop/plugin.js` from the same release at `~/.hermes/desktop-plugins/quality-router/plugin.js` on the client. Reload Desktop. The chip needs the plugin API on the connected server. Don't install a second copy if you already see it.

## How the router spends your subscriptions

A good reason to save Fable's allowance is to have it available when the brief is ready. Let another model gather evidence, then send the writer the verified facts and the audience. A second reason to split work is independence: a reviewer can question a patch without having just written it.

1. **Read the request.** A `pre_llm_call` hook adds a short hint to the main conversation. Auto uses local English text rules. It skips child chats and cron turns. Pin a mode if a short request is hard to classify.
2. **Choose the work.** The main agent decides whether to delegate and which `option` to request for each task. A mode guides it. It doesn't force a fixed number of calls, guarantee a review or grade the result.
3. **Check capacity.** The `quality` delegation backend compares the requested role with the chat setting, GPT and Claude weekly usage, Claude's session window and Fable's own weekly window. Complete readings are cached for five minutes, partial readings for one minute.
4. **Adjust for resets.** The policy uses 65%, 80% and 90% usage bands. A nearby reset can ease the restriction. For example, when GPT is at 82% with days to go and both Claude windows are below 65%, an ordinary Professional reasoning task can go to Sonnet. An explicit request for Sol keeps it on Sol.
5. **See what happened.** The backend records a decision. Hermes then tries to run the task and can fall back if a provider fails. The Desktop panel pairs recent decisions with subagent records where available. A decision alone doesn't prove the model ran. If both subscriptions run out, work can fail rather than switch to a paid API.

See the [routing rules](policy.py), [model IDs and fallbacks](./__init__.py), [chat state](store.py) and [usage reader](meters.py). The role map ships in the source. There is no model editor in this release.

## Optional OpenRouter workers

Leave this section alone for subscription routing. **Subscriptions only** controls this plugin's delegated workers. It doesn't cover your main model, other tools, outside fallback settings or a separately scheduled benchmark.

<details>
<summary>Enable metered work for public text</summary>

Use a dedicated key with a provider-side spending limit. Configure `OPENROUTER_API_KEY` through Hermes. The optional key setting in `hermes plugins config quality-router` uses the shared Hermes variable, so changing it can affect other work. Keep the key and your Hermes OpenRouter provider on the same account and key for accurate readings.

To allow metered routing in this profile, first confirm `hermes config path` points to the home you intend to change. Then create this local marker:

```sh
(umask 077; set -C; printf 'enabled\n' > "${HERMES_HOME:-$HOME/.hermes}/quality-router.allow-metered")
```

New chats still start on subscriptions only. Enter `/quality metered` in the chat that needs it. Use `/quality subscriptions` to switch back. Remove the marker to disable metered access across the profile. Previously opted-in chats can resume metered use if you restore the marker.

The router compares reported monthly key usage with a US$25 allowance or less if the key has less room. It keeps a $1 dispatch reserve. The `llm_execution` middleware also checks current key usage, limits request size and output (4,096 tokens), and reserves estimated cost for concurrent requests. Delayed reporting and other callers can affect actual spend. **This is not an account-wide cap.**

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

A challenger has to pass all four cases for its role, meet endpoint health and latency requirements and win two weeks running. Against a perfect incumbent it must also be at least 20% cheaper on the test workload. Those small tests measure these two tasks only.

Only route data changes. The job saves the previous snapshot and never downloads code. A malformed or expired snapshot (15 days) sends unpriced roles back to Sol. Without a snapshot, the bundled routes apply. See [the decision code](weekly.py) and [test cases](or_probes.py).

</details>

## Data and permissions

- Hermes sends delegated task content to the selected providers. Its account usage helpers can contact OpenAI and Anthropic. With local opt-in, the plugin also contacts OpenRouter for key usage and, if scheduled, catalogue, endpoint and benchmark requests.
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

## Help improve the next decision

Did Auto send a five-minute edit to the wrong specialist? [Open an issue](https://github.com/brookewhatnall/hermes-quality-router/issues/new/choose) with a made-up request, the mode and the route you expected. A good counterexample can become a regression test.

[Contributing](CONTRIBUTING.md) covers local tests, new languages, model roles and benchmark cases. [Report security issues privately](SECURITY.md). Released under the [MIT licence](LICENSE).
