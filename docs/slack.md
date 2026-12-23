# Approvals on Slack

Scout can ask for Approvals through a Slack app of its own. It connects out to Slack, so you don't open a port. It passes the same tests as Telegram, and every button, and not answering, worked in a real Slack workspace on 23 December 2026.

1. At <https://api.slack.com/apps>, choose **Create New App**, then **From a manifest**, and paste this:

   ```yaml
   display_information:
     name: Scout
   features:
     app_home:
       messages_tab_enabled: true
       messages_tab_read_only_enabled: true
     bot_user:
       display_name: Scout
   oauth_config:
     scopes:
       bot: [chat:write, im:write]
   settings:
     interactivity:
       is_enabled: true
     socket_mode_enabled: true
   ```

2. Install the app in your workspace. Copy the **Bot User OAuth Token** (`xoxb-...`) to `.env` as `SCOUT_SLACK_BOT_TOKEN=...`.
3. Under **Basic Information**, make an app-level token with the scope `connections:write`. Copy it (`xapp-...`) to `.env` as `SCOUT_SLACK_APP_TOKEN=...`.
4. In Slack, open your profile and choose **Copy member ID**. Put it in `scout.toml`:

   ```toml
   [agents.ada]
   channel = "slack"

   [slack]
   owner = "U012AB3CD"
   ```

Only your own taps count, in your direct messages with the app. Once you answer, Scout takes the URL out of the message, because Slack might visit a link in an edited message. Scout's log still has it.

Use an app that nothing else uses. Slack sends each tap to only one of an app's connections, so a second program could miss it or take it from Scout.
