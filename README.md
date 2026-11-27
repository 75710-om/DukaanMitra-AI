# DukaanMitra AI

A voice-first shop assistant for sales, stock, expenses, and customer credit. Use English, हिन्दी, or Hinglish to give commands and look up business totals. Review each proposed transaction before confirming it.

## Run with Docker

With Docker running, execute this command from the project folder.

```powershell
docker compose up --build
```

Open [DukaanMitra AI on port 3000](http://localhost:3000). The demo and built-in interpreter work without a `.env` file or API key. The `shop-data` Docker volume saves shop records between runs. Press Ctrl+C to stop the app.

To enable the optional Gemini fallback in Docker, copy `.env.example` to `.env` and set `GEMINI_API_KEY` there before starting the app.

## Run locally

Requires Python 3.10 or newer. The app uses only the Python standard library, SQLite, and plain HTML, CSS, and JavaScript.

```powershell
python server.py
```

Open [DukaanMitra AI on localhost](http://127.0.0.1:8000). The server creates `data/dukaanmitra.sqlite3` on first launch. Use `python server.py --port 8001` if port 8000 is already in use. Stop the server with Ctrl+C.

The app opens with sample stock and transactions in a separate demo shop. Use **Account → Reset demo** to restore the sample records. Create an account for an empty shop with its own saved records. Signing back in restores that account's data.

## Try the demo

| Ask DukaanMitra | Result |
| --- | --- |
| `Aaj 5 kilo chawal 300 rupaye mein becha.` | Review a ₹300 sale that deducts 5 kg of rice when confirmed |
| `रमेश को 500 रुपये का उधार दिया।` | Review a ₹500 customer credit entry |
| `Ramesh ne 200 rupaye wapas diye.` | Review a ₹200 repayment against Ramesh’s balance |
| `I spent ₹150 on delivery.` | Review a ₹150 operating expense |
| `Add 10 kg rice to stock at ₹40 per kg.` | Review a restock with a cost per kg |
| `Aaj ki total sale kitni hai?` | Hear or read today's cash sales |
| `कौन सा सामान खत्म होने वाला है?` | See items at or below their reorder threshold |

Use the Ledger to edit or undo transactions. Undo is validated against later transactions so stock and customer balances stay consistent. When opening an empty shop, start with a command like `Add 25 kg rice to stock at ₹42 per kg.` Use a consistent spelling for each customer in your shop.

The daily totals follow India Standard Time. Estimated profit is today's recorded cash sales less the estimated cost of items sold and recorded operating expenses. The ledger tracks outstanding credit and repayments separately.

## Voice and optional AI

Select the response language and click the microphone in a browser that supports [Web Speech recognition](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition). Allow microphone access when prompted. Browser speech recognition may use a browser vendor's online service, and spoken replies depend on voices installed on the device. The same input accepts typed commands or text dictated using Wispr Flow.

The built-in interpreter handles the examples without an API key. Set a [Gemini API key](https://aistudio.google.com/app/apikey) in the server's environment to let it try additional phrasings when the built-in interpreter needs help. Run both lines in the same PowerShell session.

```powershell
$env:GEMINI_API_KEY = Read-Host "Gemini API key" -MaskInput
python server.py
```

The server sends the unmatched command and relevant product catalog information to Gemini when the key is set. Use `GEMINI_MODEL` to override the default `gemini-3.5-flash-lite`. The server validates all proposals before presenting them for review.

## Verify

```powershell
python -m unittest -v
```
