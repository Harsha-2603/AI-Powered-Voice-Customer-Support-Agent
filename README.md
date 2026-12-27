#AI-Powered Voice Customer Support Agent 

A local voice and text assistant for rice prices, shop hours, and home delivery. The assistant reads [Shop-Information.md](Shop-Information.md) and uses its catalog and policies to answer customer questions. It sends live stock questions to staff.

## Run the browser preview

You need **Windows**, **Python 3.12 or newer**, and **Chrome or Edge**. Recording and playback use the installed Windows English (United States) speech recognizer and a Windows text-to-speech voice.

1. Clone the repo using the URL from its GitHub **Code** menu, or download and extract the ZIP.
2. Open PowerShell in the folder that contains `web_preview.py`.
3. Check that Python is available and start the preview.

   ```powershell
   python --version
   python -X utf8 web_preview.py
   ```

   The preview uses Python's standard library. It needs no API key, Exotel account, or package installation.

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000/) while the PowerShell window is running. Type a question, or click **Start recording**, allow the microphone, then click **Stop and send**.
5. Press **Ctrl+C** in PowerShell to stop the server.

If port 8000 is in use, run `python -X utf8 web_preview.py --port 8001` and open [http://127.0.0.1:8001](http://127.0.0.1:8001/). If recording or playback is unavailable, check microphone permissions and the Windows English speech components. Typed replies also work when Windows speech is unavailable.

## Try the assistant

| Question | Expected reply |
| --- | --- |
| How much is an Eagle bag? | ₹1,590 per bag |
| What about Apple? | ₹1,295 per bag after the Eagle question |
| When do you close on Sunday? | 9:30 PM on a regular Sunday |
| Do you deliver? | Within 5 km, ₹50 per delivery, one-bag minimum |
| Is Eagle in stock today? | Staff can confirm current stock |
| How much is Unicorn rice? | No matching price and a staff referral |

## Other ways to run it

```powershell
python -X utf8 customer_reply.py "How much is an Eagle bag?" --json
python -X utf8 voice_assistant.py
```

The first command prints a reply with source lines. The second opens the Windows desktop push-to-talk app.

The Exotel phone pilot is optional. See [Phone-Setup.md](Phone-Setup.md) for requirements, environment configuration, and the live-call checklist. To run its local tests:

```powershell
python -m pip install -r requirements-phone.txt
python -B -m unittest -v test_exotel_phone
```

## Shop data and private files

The shop document contains the customer-facing catalog, prices, delivery rules, and staff contact number. Use `python -X utf8 web_preview.py --document "C:\path\to\your-shop-info.md"` to test a separate copy.

The ignore rules list the files intended for GitHub. Local documents, recordings, credentials, debug logs, and browser test outputs can stay in the project folder. Keep secrets in environment variables or a password manager. Use `git status --short --ignored` to review the file list before staging.
