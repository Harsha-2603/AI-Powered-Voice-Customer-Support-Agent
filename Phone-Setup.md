# Aditya Rice Traders phone pilot

## Run the bridge

On the Windows machine with the installed English speech recognizer, open PowerShell in this project and run:

```powershell
python -m pip install -r requirements-phone.txt
$env:EXOTEL_STREAM_PASSWORD = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -X utf8 exotel_phone.py
```

Save the generated password in your credential manager. Reuse it when restarting the service so it still matches the dashboard configuration.

The bridge listens on `127.0.0.1:8765`. Terminate TLS at a reverse proxy or tunnel and forward the `/exotel` WebSocket upgrade to the bridge. Preserve the `Authorization` header. The bridge verifies it before accepting audio. Run the bridge and proxy on a host that will be awake for the pilot.

## Assign the Exotel test number

1. Get an ExoPhone test number with the Voicebot applet enabled.
2. In App Bazaar, create a test flow with **Voicebot → Connect**. Set Connect to the approved staff number from `Shop-Information.md` and configure its no-answer greeting or voicemail as appropriate. Keep this flow on the test number during verification.
3. Set the Voicebot URL to `wss://exotel:<stream-password>@<public-host>/exotel?sample-rate=16000`. Replace the placeholders in the dashboard. Exotel converts the URL credentials to a Basic authentication header. Use the stream password generated above.
4. Assign the test number to the flow. Dial it and confirm that you hear the greeting. Test that ending the Voicebot stream advances to Connect and rings staff.

[Exotel inbound Voicebot setup](https://developer.exotel.com/docs/getting-started/quickstart-voice-bot) · [WebSocket protocol and authentication](https://developer.exotel.com/docs/agentstream/websocket-protocol) · [Connect applet](https://developer.exotel.com/docs/voice-v1/applets/connect)

## Verify calls

`python -B -m unittest -v test_exotel_phone` runs the local protocol tests using simulated speech.

On the test number, verify these with two phones:

| Scenario | Expected result |
| --- | --- |
| How much is an Eagle bag? | ₹1,590 per bag |
| When do you close on Sunday? | 9:30 PM on a regular Sunday |
| Do you deliver? | Within 5 km, ₹50, one-bag minimum |
| Is Eagle in stock today? | Staff can confirm stock |
| How much is Unicorn rice? | No matching price and a staff referral |
| What about Apple? after asking the Eagle price | ₹1,295 per bag |
| Unclear brand or no speech | A retry. After two consecutive failed attempts the bot requests handoff |
| Press 0 or say “Connect me to a person” | Handoff announcement followed by the staff phone ringing |
| Disconnect the bridge during a test call | Check how the configured Exotel flow routes the caller and verify that it can recover on a new call |

Measure the time between the end of each question and the start of the reply. The local Eagle speech test passed at 16 kHz, but the recognizer misheard the 8 kHz sample. Exotel can send 16 kHz frames even when a phone call's audio starts at 8 kHz, so check recognition over real calls before publishing the number. During this pilot, callers speak after each reply or press 0 to request staff. [Exotel audio format](https://developer.exotel.com/docs/agentstream/websocket-protocol#audio-format)
