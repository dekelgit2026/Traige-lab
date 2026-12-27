# 7. WhatsApp voice notes (after week 2)

A customer contact sends a WhatsApp text or voice note to your business number;
Twilio forwards it to the service, which checks Twilio's signature, transcribes the
audio through the gateway, and triages it like an email. Only numbers stored as
contacts on a managed account count as known senders.

## Twilio
1. Create a Twilio account. For testing use the **WhatsApp Sandbox** (Messaging > Try it out > Send a WhatsApp message): each tester joins it by sending the join code.
2. For production, register a WhatsApp sender (your business number) through Twilio; Meta approves the display name and business profile. Allow a few days.
3. Webhook for incoming messages: `https://YOUR-PUBLIC-HOST/v1/webhooks/twilio`, method POST. This goes to the service (port 8080), not to n8n. Locally: `cloudflared tunnel --url http://localhost:8080` and use that host.
4. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_WEBHOOK_PUBLIC_URL` (the exact URL Twilio calls: the signature covers it) and restart the service.
5. Add the n8n credential **Twilio account** (Basic Auth: SID / auth token) and set `twilio_account_sid` and `twilio_whatsapp_from` in the Config node of 03 (used for the fixed acknowledgement).

## Rules built in
- Requests without a valid `X-Twilio-Signature` get 403.
- Audio is fetched only from `api.twilio.com`; any other media URL is refused.
- The transcript is redacted before the model sees it; the card says it came from a voice note.
- Unknown numbers always go to a person and never get tier priority.
- Replies outside Meta's 24-hour customer-service window need an approved template; the fixed acknowledgement is sent inside the window, right after the message.

## Cost (Dec 2026 list prices, check Twilio's page)
About $0.005 per message each way for Twilio, plus Meta's fee for template messages outside the 24-hour window; transcription about $0.017 per minute of audio. At 200 voice notes a month of one minute each: under $10.

## Test
Send "Our dashboard has been down for an hour" as a voice note from a number listed on a test account. Expect a request with channel whatsapp, the transcript, and an approval card.
