# Channels: what the providers' documents say

Read 2026-12-23. Both channels are **UNVERIFIED**: no account exists, and nothing here has met a real call. "UNKNOWN" means the pages read do not say. The code refuses to start a channel until `VOICE_CHANNELS_CHECKED=yes`, which should be set only after the checklist at the end.

## Phone: Plivo

| Fact | Where | Used in |
|---|---|---|
| Plivo POSTs CallUUID, From, To and Direction to the answer address when a call comes in. The full list is UNKNOWN | [streams API](https://www.plivo.com/docs/voice-agents/audio-streaming/api/audio-streams) | `/phone/answer` |
| `<Stream>` takes bidirectional, audioTrack (inbound only when bidirectional), keepCallAlive and contentType. With keepCallAlive, later XML runs after the stream ends | [XML](https://www.plivo.com/docs/voice/xml/audio-streaming) | the answer |
| The default format differs between pages (16-bit or mu-law), so it is always stated: `audio/x-mulaw;rate=8000` | XML and [guide](https://www.plivo.com/docs/voice-agents/audio-streaming/concepts/audio-streaming-guide) | the answer |
| Messages in: start (callId, streamId), media (base64), dtmf (digit), playedStream, clearedAudio. The stop message has no documented fields | [reference](https://www.plivo.com/docs/voice-agents/audio-streaming/concepts/audio-streaming-reference) | `Serializer` |
| Messages out: playAudio, clearAudio, checkpoint, sendDTMF. At most 64 KB each, about 60 s queued. Pacing is UNKNOWN; we send in real time | same | Pipecat |
| Webhook signature V3: the full URL, then each parameter's name and value in order of name, a dot, the nonce; HMAC-SHA256 with the auth token; Base64. Several signatures may be separated by commas. The page's own example is inconsistent | [signatures](https://www.plivo.com/docs/voice/concepts/signature-validation) | `sign` |
| The audio WebSocket is signed the same way, over its decoded address and sorted query | same | `socket_url` |
| End a call: DELETE `/v1/Account/{id}/Call/{uuid}/`, 204. Without the call's ID it ends **every** call in the account | [calls API](https://www.plivo.com/docs/voice/api/calls) | `hang_up` checks the ID |
| Transfer: POST to the same address with legs and aleg_url | same | not built |
| Indian numbers need an accepted KYC application. An individual gets up to 5 numbers and 5 calls at once | [India numbers](https://www.plivo.com/docs/numbers/rent-india-numbers) | before launch |
| Whether streaming works on Indian numbers | UNKNOWN | before launch |

## WhatsApp: Meta's Business Calling API

| Fact | Where | Used in |
|---|---|---|
| Webhook field `calls`: id, event (connect, terminate), direction USER_INITIATED, timestamp, and an SDP offer. Meta's samples disagree on which of `to` and `from` is the caller | [user-initiated calls](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/user-initiated-calls/) | `_calls`, which relies only on phone_number_id |
| The end can arrive before the start, and webhooks can repeat or be old | same and [FAQ](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/faq/) | `Recent`, `STALE_S` |
| POST `/{phone number ID}/calls` with action pre_accept, accept, reject or terminate. Accept must repeat the same SDP answer. About 30 to 60 s to accept. Send terminate even after the audio stops | same | `tell` |
| Audio may start only after accept succeeds. Meta drops a call after 20 s without our audio | same | `_event` |
| Opus is always on. Meta is ICE-lite, so we take the controlling role | same | aiortc, UNVERIFIED |
| Keys arrive as RFC 4733 events inside the audio, never as a webhook. aiortc cannot read them | same | **No keypad on WhatsApp.** After a failed spoken retry the agent offers a person |
| Signature: `X-Hub-Signature-256`, HMAC-SHA256 of the body with the app secret | [webhooks](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) | `signed` |
| Meta has no call transfer | FAQ | not offered |
| Customers' calls are free. The number needs a messaging limit of 2,000 a day, a payment method and a credit line | [pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/pricing), FAQ | before launch |
| How the access token is sent; the API version to use; whether customers in India can start calls | UNKNOWN | assumed a Bearer header |

## First day with a real account

| Check | How | Cost |
|---|---|---|
| Plivo KYC and an Indian number | The owner applies in Plivo's console, choosing the India region | ₹200 a month in the price list used here; the documents mention ₹5,000 a month for individuals. Confirm |
| Telecom, recording and data-protection rules | Ask a lawyer | - |
| A public HTTPS address with a real certificate | The owner chooses how the server is reached | UNKNOWN |
| Plivo signature | Compare one real webhook with `sign` | one short call |
| Streaming on an Indian number, sound both ways, keys, hang-up | One call each. Look for `kind: billing` in the records and compare with Plivo's own bill | about ₹0.38 a minute |
| Billing pulse, 30 or 60 s | A 35 s call | under ₹1 |
| Speech recognition on a real line | The number test over real calls | a few rupees |
| WhatsApp eligibility and India | Meta's settings page for the number | - |
| WhatsApp token header, audio, and the order of accept and sound | One call | free |
| Reading keys on WhatsApp | Needs RFC 4733 support in the WebRTC library | work, not money |
