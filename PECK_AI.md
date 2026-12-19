# Peck Bot and Airbot

Peck answers a leading mention or a Discord reply to one of its messages in the PECK server.
The War Thunder news channel, webhooks, bots and direct messages are excluded.
A reply works with the Discord reply ping turned off.

## Try it

| Start with a mention | Reply to Peck |
| --- | --- |
| What BR is the F-2 in RB? | The second one → And in SB? |
| What is this week's SQB BR? | When does it change? → What about the next play window? |
| How do I upload a Medal clip? | Which other file formats work? |
| Wie kriege ich den SQB Ping? | Wie schalte ich ihn wieder aus? |

For a comparison, ask “What BR are the BMP-T and the T-80BVM in RB, and are they under the cap for the next SQB play window?”
Use “next weekly bracket” for the next date range on the published season schedule.

## Configure the bot

Set these variables in the bot's local `.env` and restart the bot to pick up changes.
Replace the example host with the private address reachable from the bot.

```dotenv
PECK_AI_BASE_URL=http://airbot.example/v1
PECK_AI_MODEL=qwen4-35b-a3b
```

An empty base URL disables the AI cog. A blank model selects Qwen4. An existing explicit model value overrides this default.
Check the model ID at `GET /v1/models`. Peck logs the requested and returned model IDs on the first completion and on changes.
The Qwen4 configuration sends top-level `reasoning_effort=off`. Other models retain the previous template setting.

Peck uses one inference slot. Direct lookups for vehicle ratings, today's SQB times, squadron rank and member ratings bypass that queue.
War Thunder lookups run inside the bot. The model can request up to four independent lookups at once and six in total.
The command list comes from loaded, allowlisted member commands. The model cannot execute those commands.

## Conversation scope

Peck sends text to the configured model. It does not send attachments or read surrounding channel history.
An explicit reply can include up to three earlier exchanges from the same author and channel along that reply chain.
The in-memory cache holds at most 128 replies. Entries expire after 15 minutes and are pruned on access. Unloading the cog clears it.
For a different author or a cache miss, only the visible parent reply from Peck can accompany the new question.
Start a fresh conversation with a standalone mention.

## Verify changes

Run the offline tests from the project root with the bot's Python environment.

```sh
python -m unittest discover -s tests
```

For the optional live checks, set `PECK_AI_BASE_URL` in the shell. The command below uses the live model with synthetic game data and a local Discord command tree. It never logs in to Discord or sends a message.

```sh
python -m unittest discover -s tests -p live_airbot.py -v
```
