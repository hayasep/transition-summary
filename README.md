# Transition Forecast Email Generator - Paired Uploads

This version has two upload sections per trailer:

1. Product On Future POG / Not Pre-Tied
2. Transition Pre-Tied Summary

The generated email keeps both sections separate inside the same trailer card, while the trailer's impact level uses the combined carton count.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open:

```text
http://127.0.0.1:5000
```

## Optional OpenAI wording

The math is handled by pandas. The OpenAI API is only used for the intro/footer wording.

```bash
export OPENAI_API_KEY="your_key_here"
```

Windows PowerShell:

```powershell
$env:OPENAI_API_KEY="your_key_here"
```

## Render

Build command:

```bash
pip install -r requirements.txt
```

Start command:

```bash
gunicorn app:app
```


## New visualization sections

This version adds:
- Incoming Freight by Day
- Top Not Pre-Tied Impact Areas
- Top Pre-Tied Impact Areas

The email remains email-safe, using tables and inline styles instead of JavaScript charts.


## Trailer card metric update

Each trailer card now shows:
- Total Cartons
- Not Pre-Tied Cartons
- Pre-Tied Cartons

This matches the overall totals at the top of the email.
