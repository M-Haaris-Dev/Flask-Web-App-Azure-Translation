import sqlite3, requests, os, uuid, json
from dotenv import load_dotenv
from flask import Flask, render_template, request, jsonify, g
from langdetect import detect, DetectorFactory

load_dotenv()

# Make langdetect deterministic (optional, for consistent results)
DetectorFactory.seed = 0

app = Flask(__name__)

# ── Database helper ───────────────────────────────────────────────────
def _get_db():
    """Open (or create) the SQLite DB for this request context."""
    if "db" not in g:
        g.db = sqlite3.connect("translations.db")
        g.db.execute(
            "CREATE TABLE IF NOT EXISTS history ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "original_text TEXT, "
            "translated_text TEXT, "
            "source_lang TEXT, "
            "target_lang TEXT, "
            "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        g.db.commit()
    return g.db

@app.teardown_appcontext
def _close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def _save_to_history(db, original_text, translated_text, source_lang, target_lang):
    """Persist a translation into the history table."""
    try:
        db.execute(
            "INSERT INTO history (original_text, translated_text, source_lang, target_lang) "
            "VALUES (?, ?, ?, ?)",
            (original_text, translated_text, source_lang, target_lang),
        )
        db.commit()
    except Exception as e:
        app.logger.warning(f"Failed to save history: {e}")

# ── Language auto-detection ───────────────────────────────────────────
def _auto_detect_lang(text: str) -> str:
    """Return ISO-639-1 code or 'en' on failure."""
    try:
        return detect(text)
    except Exception:
        return "en"

# ── Routes ─────────────────────────────────────────────────────────────
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        original_text = request.form.get("text", "").strip()
        target_language = request.form.get("language", "en").strip()

        # --- If user didn't select a language, auto-detect source language ---
        if not target_language:
            target_language = "en"
        else:
            # If target_language looks like a source code, we auto-detect instead
            source_lang = _auto_detect_lang(original_text) if original_text else "en"
        # ---------------------------------------------------------------

        if not original_text:
            return render_template(
                "index.html",
                error="Please enter some text to translate.",
            )

        # --- Use Azure Translator (original behaviour) --------------------
        # Load .env values
        try:
            key = os.environ["KEY"]
            endpoint = os.environ["ENDPOINT"]
            location = os.environ["LOCATION"]
        except KeyError as e:
            return render_template(
                "index.html",
                error=f"Missing environment variable: {e}. Add it to .env.",
            )

        path = "/translate?api-version=3.0"
        target_param = f"&to={target_language}"
        constructed_url = endpoint + path + target_param

        headers = {
            "Ocp-Apim-Subscription-Key": key,
            "Ocp-Apim-Subscription-Region": location,
            "Content-Type": "application/json",
            "X-ClientTraceId": str(uuid.uuid4()),
        }
        body = [{"text": original_text}]

        resp = requests.post(constructed_url, headers=headers, json=body, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        translated_text = data[0]["translations"][0]["text"]
        # ---------------------------------------------------------------

        # Save to history (source_lang detected or "auto")
        source_lang = request.form.get("source_lang", "auto")
        db = _get_db()
        _save_to_history(db, original_text, translated_text, source_lang, target_language)

        return render_template(
            "results.html",
            translated_text=translated_text,
            original_text=original_text,
            target_language=target_language,
            source_lang=source_lang,
        )

    # GET → just show the form
    return render_template("index.html", error=None)


@app.route("/history")
def history():
    """Show past translations."""
    db = _get_db()
    rows = db.execute(
        "SELECT original_text, translated_text, source_lang, target_lang, created_at "
        "FROM history ORDER BY created_at DESC LIMIT 50"
    ).fetchall()
    # Format for display
    history = [
        {
            "original": r[0][:50] + ("..." if len(r[0]) > 50 else ""),
            "translated": r[1][:50] + ("..." if len(r[1]) > 50 else ""),
            "source": r[2] or "auto",
            "target": r[3] or "?",
            "date": r[4],
        }
        for r in rows
    ]
    return render_template("history.html", history=history)


# ── Health check (useful for Docker) ────────────────────────────────────
@app.route("/health")
def health():
    return "OK", 200
