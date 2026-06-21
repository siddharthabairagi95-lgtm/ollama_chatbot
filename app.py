from flask import Flask, render_template, request, jsonify, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import requests

app = Flask(__name__)
app.secret_key = "change_this_secret_key"

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL_NAME = "llama3.2"


def db():
    conn = sqlite3.connect("users.db")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fullname TEXT,
        email TEXT UNIQUE,
        username TEXT UNIQUE,
        password TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        title TEXT DEFAULT 'New Chat'
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        sender TEXT,
        message TEXT
    )
    """)

    conn.commit()
    conn.close()


init_db()


@app.route("/")
def home():
    if "user_id" in session:
        return redirect("/chat")
    return render_template("auth.html")


@app.route("/signup", methods=["POST"])
def signup():
    data = request.json

    fullname = data.get("fullname")
    email = data.get("email")
    username = data.get("username")
    password = data.get("password")

    if not fullname or not email or not username or not password:
        return jsonify({"success": False, "message": "Please fill all fields"})

    hashed_password = generate_password_hash(password)

    try:
        conn = db()
        conn.execute(
            "INSERT INTO users(fullname,email,username,password) VALUES(?,?,?,?)",
            (fullname, email, username, hashed_password)
        )
        conn.commit()
        conn.close()

        return jsonify({"success": True})

    except sqlite3.IntegrityError:
        return jsonify({
            "success": False,
            "message": "Username or email already exists"
        })


@app.route("/login", methods=["POST"])
def login():
    data = request.json

    username = data.get("username")
    password = data.get("password")

    conn = db()
    user = conn.execute(
        "SELECT * FROM users WHERE username=?",
        (username,)
    ).fetchone()
    conn.close()

    if user and check_password_hash(user["password"], password):
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        return jsonify({"success": True})

    return jsonify({
        "success": False,
        "message": "Invalid username or password"
    })


@app.route("/forgot-password", methods=["POST"])
def forgot_password():
    data = request.json

    email = data.get("email")
    new_password = data.get("new_password")

    if not email or not new_password:
        return jsonify({"success": False, "message": "Please fill all fields"})

    conn = db()
    user = conn.execute(
        "SELECT * FROM users WHERE email=?",
        (email,)
    ).fetchone()

    if not user:
        conn.close()
        return jsonify({"success": False, "message": "Email not found"})

    hashed_password = generate_password_hash(new_password)

    conn.execute(
        "UPDATE users SET password=? WHERE email=?",
        (hashed_password, email)
    )
    conn.commit()
    conn.close()

    return jsonify({"success": True})


@app.route("/chat")
def chat_page():
    if "user_id" not in session:
        return redirect("/")
    return render_template("chat.html", username=session["username"])


@app.route("/new-chat", methods=["POST"])
def new_chat():
    if "user_id" not in session:
        return jsonify({
            "success": False,
            "message": "Not logged in"
        })

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "INSERT INTO chats(user_id,title) VALUES(?,?)",
        (session["user_id"], "New Chat")
    )

    conn.commit()
    chat_id = cur.lastrowid
    conn.close()

    return jsonify({
        "success": True,
        "chat_id": chat_id
    })


@app.route("/chats")
def chats():
    if "user_id" not in session:
        return jsonify([])

    conn = db()
    rows = conn.execute(
        "SELECT * FROM chats WHERE user_id=? ORDER BY id DESC",
        (session["user_id"],)
    ).fetchall()
    conn.close()

    return jsonify([dict(row) for row in rows])


@app.route("/messages/<int:chat_id>")
def get_messages(chat_id):
    if "user_id" not in session:
        return jsonify([])

    conn = db()

    chat = conn.execute(
        "SELECT * FROM chats WHERE id=? AND user_id=?",
        (chat_id, session["user_id"])
    ).fetchone()

    if not chat:
        conn.close()
        return jsonify([])

    rows = conn.execute(
        "SELECT * FROM messages WHERE chat_id=?",
        (chat_id,)
    ).fetchall()

    conn.close()

    return jsonify([dict(row) for row in rows])


def generate_chat_title(user_message):
    try:
        title_prompt = f"""
Create a short chat title for the message below.

Rules:
- Maximum 5 words
- No quotation marks
- No full stop
- Make it clear and useful
- Return only the title

Message:
{user_message}
"""

        title_payload = {
            "model": MODEL_NAME,
            "prompt": title_prompt,
            "stream": False
        }

        title_response = requests.post(OLLAMA_URL, json=title_payload)
        title = title_response.json().get("response", "New Chat").strip()

        title = title.replace('"', "").replace("'", "")
        title = title.split("\n")[0].strip()

        if not title:
            title = "New Chat"

        if len(title) > 35:
            title = title[:35]

        return title

    except Exception:
        return user_message[:35]


@app.route("/send", methods=["POST"])
def send():
    if "user_id" not in session:
        return jsonify({"reply": "Please login first."})

    data = request.json
    chat_id = data.get("chat_id")
    user_message = data.get("message")

    if not chat_id or not user_message:
        return jsonify({"reply": "Message cannot be empty."})

    conn = db()

    chat = conn.execute(
        "SELECT * FROM chats WHERE id=? AND user_id=?",
        (chat_id, session["user_id"])
    ).fetchone()

    if not chat:
        conn.close()
        return jsonify({"reply": "Chat not found."})

    conn.execute(
        "INSERT INTO messages(chat_id,sender,message) VALUES(?,?,?)",
        (chat_id, "user", user_message)
    )

    message_count = conn.execute(
        "SELECT COUNT(*) as count FROM messages WHERE chat_id=?",
        (chat_id,)
    ).fetchone()["count"]

    if message_count == 1:
        title = generate_chat_title(user_message)

        conn.execute(
            "UPDATE chats SET title=? WHERE id=?",
            (title, chat_id)
        )

    try:
        payload = {
            "model": MODEL_NAME,
            "prompt": user_message,
            "stream": False
        }

        response = requests.post(OLLAMA_URL, json=payload)
        bot_reply = response.json().get(
            "response",
            "No response generated."
        )

    except Exception:
        bot_reply = "Ollama is not running. Please start Ollama first."

    conn.execute(
        "INSERT INTO messages(chat_id,sender,message) VALUES(?,?,?)",
        (chat_id, "bot", bot_reply)
    )

    conn.commit()
    conn.close()

    return jsonify({"reply": bot_reply})


@app.route("/delete-chat/<int:chat_id>", methods=["DELETE"])
def delete_chat(chat_id):
    if "user_id" not in session:
        return jsonify({
            "success": False,
            "message": "Not logged in"
        })

    conn = db()

    chat = conn.execute(
        "SELECT * FROM chats WHERE id=? AND user_id=?",
        (chat_id, session["user_id"])
    ).fetchone()

    if not chat:
        conn.close()
        return jsonify({
            "success": False,
            "message": "Chat not found"
        })

    conn.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
    conn.execute("DELETE FROM chats WHERE id=?", (chat_id,))

    conn.commit()
    conn.close()

    return jsonify({"success": True})


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


if __name__ == "__main__":
    app.run(debug=True)