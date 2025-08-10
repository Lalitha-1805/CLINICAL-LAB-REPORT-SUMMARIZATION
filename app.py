import os
from flask import Flask, render_template, request, redirect, url_for, session, send_file, flash, jsonify
from flask_pymongo import PyMongo
from werkzeug.security import generate_password_hash, check_password_hash
import fitz  # PyMuPDF
from googletrans import Translator
from gtts import gTTS
import tempfile
import uuid
import google.generativeai as genai

app = Flask(__name__)
app.secret_key = "98hg&34iuh234087hfsdk!@#Fskjdfkj23"
app.config['UPLOAD_FOLDER'] = 'uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
app.config['MONGO_URI'] = "mongodb://localhost:27017/labapp"
mongo = PyMongo(app)

GEMINI_API_KEY = "AIzaSyBp-vHY1gnVsXzQ73Jt6r0e8CZ0K1WWgVY"
genai.configure(api_key=GEMINI_API_KEY)

LANGUAGES = {
    "English (UK Accent)": "en",
    "Hindi": "hi",
    "Tamil": "ta",
    "Telugu": "te",
    "Spanish": "es"
}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() == 'pdf'

def extract_text_from_pdf(pdf_file):
    with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf') as temp_file:
        pdf_file.save(temp_file)
        doc = fitz.open(temp_file.name)
        text = ""
        for page in doc:
            text += page.get_text()
    return text.strip()

def get_gemini_response(prompt):
    model = genai.GenerativeModel('gemini-1.5-flash')
    response = model.generate_content(prompt)
    return response.text

def translate_text(text, dest_lang):
    try:
        translator = Translator()
        translated = translator.translate(text, dest=dest_lang)
        return translated.text
    except Exception as e:
        print(f"Translation error: {e}")
        return text

# Cache dict for audio files to speed up repeated plays for same text+lang
_cached_audio_paths = {}

def start_speech(text, lang_code):
    cache_key = f"{lang_code}-{hash(text)}"
    if cache_key in _cached_audio_paths and os.path.exists(_cached_audio_paths[cache_key]):
        return _cached_audio_paths[cache_key]

    tts_lang_map = {
        "en": ("en", "co.uk"),
        "hi": ("hi", "co.in"),
        "ta": ("ta", "co.in"),
        "te": ("te", "co.in"),
        "es": ("es", "com")
    }
    lang, tld = tts_lang_map.get(lang_code, ("en", "co.uk"))
    try:
        if len(text) > 400:
            text = text[:400] + " ..."
        tts = gTTS(text, lang=lang, tld=tld)
        audio_path = os.path.join(tempfile.gettempdir(), f"{uuid.uuid4()}.mp3")
        tts.save(audio_path)
        _cached_audio_paths[cache_key] = audio_path
        return audio_path
    except Exception as e:
        print(f"TTS Error: {e}")
        return None

@app.route('/')
def home():
    if "username" in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        user = mongo.db.users.find_one({"username": username})
        if user and check_password_hash(user['password'], password):
            session["username"] = username
            return redirect(url_for("dashboard"))
        flash("Invalid username or password", "danger")
    return render_template("login.html")

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        if mongo.db.users.find_one({"username": username}):
            flash("Username already exists.", "danger")
            return render_template("signup.html")
        hash_pwd = generate_password_hash(password)
        mongo.db.users.insert_one({"username": username, "password": hash_pwd})
        flash("Signup successful! Please login.", "success")
        return redirect(url_for('login'))
    return render_template("signup.html")

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard', methods=['GET', 'POST'])
def dashboard():
    if "username" not in session:
        return redirect(url_for('login'))
    summary = prediction = ""
    selected_lang = "English (UK Accent)"
    if request.method == "POST":
        lang_key = request.form.get("language", "English (UK Accent)")
        lang_code = LANGUAGES.get(lang_key, "en")
        file = request.files.get("pdf")
        extra_details = request.form.get("info", "")
        if not file or not allowed_file(file.filename):
            flash("Please upload a valid PDF file.", "danger")
            return render_template("dashboard.html", languages=LANGUAGES, summary="", prediction="", selected_lang=selected_lang)
        pdf_text = extract_text_from_pdf(file)
        prompt = f"""
You are a medical expert AI. Given the following lab report, do two things:
1. Summarize the report in layman language.
2. Predict likely disease(s).
Report Text:
{pdf_text}
Additional Info: {extra_details}

Respond format:
Summary:
...
Predicted Disease:
...
"""
        result = get_gemini_response(prompt)
        if "Predicted Disease:" in result:
            summary_part, prediction_part = result.split("Predicted Disease:")
            summary = summary_part.replace("Summary:", "").strip()
            prediction = prediction_part.strip()
        else:
            summary = result
            prediction = "Could not predict."
        translated_summary = summary
        translated_prediction = prediction
        # Always use selected language
        if lang_code != "en":
            translated_summary = translate_text(summary, lang_code)
            translated_prediction = translate_text(prediction, lang_code)
        session['summary'] = translated_summary
        session['prediction'] = translated_prediction
        session['pdf_text'] = pdf_text
        session['original_lang'] = lang_code
        return render_template("dashboard.html", summary=translated_summary, prediction=translated_prediction,
                               languages=LANGUAGES, selected_lang=lang_key)
    summary = session.get('summary', "")
    prediction = session.get('prediction', "")
    selected_lang = next((k for k, v in LANGUAGES.items() if v == session.get('original_lang', 'en')), "English (UK Accent)")
    return render_template("dashboard.html", summary=summary, prediction=prediction, languages=LANGUAGES, selected_lang=selected_lang)

@app.route('/speak', methods=['POST'])
def speak():
    text = request.form.get("text")
    lang_code = session.get("original_lang", "en")
    audio_path = start_speech(text, lang_code)
    if audio_path is None:
        return jsonify({"error": "Text-to-speech failed. Try shorter text."}), 400
    session['audio_file'] = audio_path
    return jsonify({"audio_url": url_for('play_audio')})

@app.route('/play_audio')
def play_audio():
    audio_path = session.get('audio_file')
    if not audio_path or not os.path.exists(audio_path):
        return "Audio file not found", 404
    return send_file(audio_path, mimetype="audio/mp3")

@app.route('/diet', methods=['GET', 'POST'])
def diet():
    if "username" not in session:
        return redirect(url_for('login'))
    diet_plan = ""
    error = ""
    if request.method == "POST":
        try:
            age = request.form.get("age")
            weight = request.form.get("weight")
            gender = request.form.get("gender")
            summary = session.get("summary", "")
            disease = session.get("prediction", "None")
            lang_code = session.get("original_lang", "en")
            # -- Keep everything in user's chosen language only. NO mixing English/Tamil in code or prompt. --
            # Gemini prompt in English for best AI; output translated below if needed.
            prompt = f"""
You are a registered dietitian specializing in Indian patients.
Based on the following patient summary and preliminary diagnosis, write a practical daily diet plan (breakfast, lunch, dinner, snacks) for a {age}-year-old {gender} weighing {weight}kg.
- Focus on liver and kidney health, improved lipid profile, restricted sodium, and region-appropriate real Indian meals.
- Give the response in simple, actionable sentences.
- Do not use English/Tamil mixed language. Output should be in pure English (for English users) or translated to the user's language (Hindi, Tamil, etc) only, as per user choice.
Patient's summary: {summary}
Lab's prediction: {disease}
"""
            # Always generate in English, then translate below if needed for user's language
            diet_en = get_gemini_response(prompt).strip()
            diet_plan = diet_en
            if lang_code != "en":
                diet_plan = translate_text(diet_en, lang_code)
            session["diet_plan"] = diet_plan
        except Exception as e:
            error = f"Error: {e}"
    return render_template("diet.html", diet_plan=session.get("diet_plan", ""), error=error)

@app.route('/download_report')
def download_report():
    report = f"Summary:\n{session.get('summary','')}\n\nPredicted Disease:\n{session.get('prediction','')}\n\nDiet Plan:\n{session.get('diet_plan','')}"
    with tempfile.NamedTemporaryFile(delete=False, suffix='.txt', mode='w', encoding='utf-8') as temp:
        temp.write(report)
        temp.flush()
    return send_file(temp.name, as_attachment=True, download_name="lab_report.txt")

if __name__ == "__main__":
    app.run(debug=True)
