# Private message relays

[Start a workspace](runner.md) · [Access controls](api.md#channel-credentials) · [Run the relay tests](../tests/channel_smoke.py)

Check a subset of your goals from a private Telegram or Feishu chat. BotArch accepts verified events from a trusted local relay on standard input and writes response bodies to standard output. The relay owns platform authentication, inbound verification, retries and delivery. BotArch never opens a public port or sends a message itself.

## Try one private conversation locally

Use an [authenticated workspace](runner.md) with an existing goal. Replace `12` with its ID. The user and chat IDs below are synthetic. Use Bash and Python 3.11+ from the repository root.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 channels.py create telegram \
  --name local-test --goal 12 --chat 42 --sender 42 --out .botarch/demo.channel.json

echo '{"update_id":7,"message":{"message_id":1,"from":{"id":42,"is_bot":false},"chat":{"id":42,"type":"private"},"text":"/status"}}' \
  | python3 channels.py relay --identity .botarch/demo.channel.json
```

The output is a JSON body addressed to the same private chat. No Telegram API token is needed for this test. You should see only the shared goal ID, status and counts. No title, task text, report, memory, user question or credential is included. Replace `42` in the incoming sender field with `43` and the output becomes `null`.

| Inbound text | Response |
| --- | --- |
| `/status` or `/status 12` | Status and counts for the permitted goal IDs |
| `/inbox` | Shared goals with unresolved notices |
| `/note 12 Check the new local sample` | Queue a request if explicitly enabled |
| `/help` | Supported commands |

Unknown commands, approvals, messages from other senders, group messages and malformed input yield `null`. One input line of at most 65,536 bytes produces one output line. A relay must discard `null` and treat the other outputs as data. For a one-time summary of outstanding notices use `python3 channels.py notify --identity .botarch/demo.channel.json`. The caller decides when to run it and whether to send the result. It does not remember earlier summaries.

## Limit what can be done

- Create the identity in a private directory as the owner. Run the relay with only the resulting file, no admin credential. On POSIX the file must be owner-only. Keep the identity and the platform credentials out of source control and logs.
- Repeat `--goal ID` to share up to 32 open goals. The default lifetime is 86,400 seconds. Choose a different value with `--ttl SECONDS` up to one year.
- Creation defaults to read-only. With `--max-events 3` the entire channel may queue three requests across its goals over its lifetime. The maximum is 100. A request may trigger work with the goal's existing permissions and configured costs. Only coordinated goals accept requests. Never put private conversations or secrets in a note.
- A duplicate platform message ID on the same channel and goal cannot queue the request twice. A newly issued credential is a new channel. A revoked credential leaves previously queued requests intact.
- Use **Controls → Message channels** or `python3 botarch.py channels` in an owner session to inspect scope and usage. Use **Revoke** or `python3 botarch.py disconnect CHANNEL_ID` to disable access immediately. Decisions, budgets and new permissions stay inside the authenticated workspace.

## Connect a trusted transport

A local relay must authenticate the platform event **before** writing it to the pipe. Sender and chat IDs in arbitrary JSON are easy to forge. Never expose this pipe or the BotArch HTTP origin as a public webhook. Do not use an unverified public request body as relay input.

**Telegram** accepts an ordinary private [Bot API Update](https://core.telegram.org/bots/api#update) containing a text message from the configured non-bot user. The private chat ID must match the sender. Edited posts and forwarded messages are ignored. Outputs use the [sendMessage](https://core.telegram.org/bots/api#sendmessage) body format with content protection requested.

**Feishu** accepts [v2 message events](https://open.feishu.cn/document/server-docs/im-v1/message/events/receive) for `im.message.receive_v1`. Require the configured app, tenant, user open ID, private `p2p` chat and text type. Supply the verified, decrypted event. The output is the [create message](https://open.feishu.cn/document/server-docs/im-v1/message/create) body for `receive_id_type=chat_id`. Replace the synthetic identifiers below with the ones from your trusted transport.

```bash
BOTARCH_ADMIN_TOKEN="$(cat .botarch/admin)" python3 channels.py create feishu \
  --name private-checks --goal 12 --sender ou_user --chat oc_direct \
  --app cli_sample --tenant synthetic --max-events 3 --ttl 3600 \
  --out .botarch/private.channel.json

python3 channels.py relay --identity .botarch/private.channel.json
```

The [integration test](../tests/channel_smoke.py) uses synthetic events, actual relay processes and a local PostgreSQL-backed service. No live platform delivery or platform signature validation is claimed.
