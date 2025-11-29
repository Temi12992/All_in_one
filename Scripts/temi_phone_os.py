# temi_phone_os.py
# Temi Phone OS — with Simple Password (style A) + Face + Emoji-home + apps
import os
import json
import threading
import time
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog
import cv2
import face_recognition
import numpy as np
import requests
from bs4 import BeautifulSoup
import pyttsx3
import sounddevice as sd
from email.mime.text import MIMEText
import smtplib
import hashlib
import binascii

# -------------------------
# Config & constants
# -------------------------
DB_FILE = "users.json"
SENDER_EMAIL = "garar9774@gmail.com"
APP_PASSWORD = "rhbw psea vzve jzvt"  # keep secure in real usage
FACE_MATCH_THRESHOLD = 0.45  # lower => stricter face match
PASSWORD_MIN_LEN = 4  # simple password style (A)

# -------------------------
# Utility: password hashing (PBKDF2)
# -------------------------
def create_password_hash(password):
    """
    Return (salt_hex, hash_hex)
    """
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return binascii.hexlify(salt).decode(), binascii.hexlify(dk).decode()

def verify_password(password, salt_hex, hash_hex):
    try:
        salt = binascii.unhexlify(salt_hex.encode())
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
        return binascii.hexlify(dk).decode() == hash_hex
    except Exception:
        return False

# -------------------------
# DB helpers (with migration)
# -------------------------
def load_db():
    if not os.path.exists(DB_FILE):
        return {}
    with open(DB_FILE, "r") as f:
        raw = json.load(f)
    # migrate old format (where value might be a plain encoding list) to new object format
    migrated = False
    db = {}
    for username, v in raw.items():
        if isinstance(v, list):  # old format: encoding only
            db[username] = {
                "password": None,
                "salt": None,
                "face_encoding": v,
                "login_method": "face"
            }
            migrated = True
        elif isinstance(v, dict) and ("face_encoding" in v or "password" in v or "login_method" in v):
            # already new style
            db[username] = v
        else:
            # unknown, skip gracefully
            continue
    if migrated:
        save_db(db)
    return db

def save_db(db):
    with open(DB_FILE, "w") as f:
        json.dump(db, f)

# -------------------------
# Camera + face encoding
# -------------------------
def capture_face_image(prompt="Press SPACE to capture, ESC to cancel"):
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        messagebox.showerror("Camera", "Camera not available.")
        return None

    cv2.namedWindow("Face Capture")
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        display = frame.copy()
        cv2.putText(display, prompt, (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,255,0), 2)
        cv2.imshow("Face Capture", display)
        key = cv2.waitKey(1) & 0xFF
        if key == 32:  # SPACE
            img = frame.copy()
            break
        elif key == 27:  # ESC
            img = None
            break

    cap.release()
    cv2.destroyAllWindows()
    return img

def get_face_encoding(image):
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    encs = face_recognition.face_encodings(rgb)
    if len(encs) == 0:
        return None
    return encs[0]

# -------------------------
# Face duplicate check
# -------------------------
def face_already_registered(new_encoding, db):
    """
    Compare new_encoding against all stored encodings.
    Return (True, username, distance) if a close match is found.
    Otherwise return (False, None, None).
    """
    if not db:
        return False, None, None
    min_user = None
    min_dist = 1.0
    for user, data in db.items():
        stored_list = data.get("face_encoding")
        if not stored_list:
            continue
        try:
            stored = np.array(stored_list)
            d = face_recognition.face_distance([stored], new_encoding)[0]
            if d < min_dist:
                min_dist = d
                min_user = user
        except Exception:
            continue
    if min_dist < FACE_MATCH_THRESHOLD:
        return True, min_user, float(min_dist)
    return False, None, None

# -------------------------
# Enrollment & Auth logic
# -------------------------
def enroll_user_process(username, db, login_choice, password_input=None):
    """
    login_choice: "face", "password", "both"
    password_input: provided password string if needed
    Returns True/False
    """
    # username duplication check
    if username in db:
        messagebox.showwarning("Username exists", f"Username '{username}' already exists. Choose another.")
        return False

    new_face_encoding = None
    if login_choice in ("face", "both"):
        # collect multiple captures for stability
        encs = []
        for i in range(5):
            messagebox.showinfo("Capture", f"Capture image {i+1}/5.\nPress SPACE to capture, ESC to cancel.")
            img = capture_face_image()
            if img is None:
                messagebox.showinfo("Enrollment", "Enrollment canceled.")
                return False
            enc = get_face_encoding(img)
            if enc is None:
                messagebox.showwarning("No face", "No face detected in capture. Try again.")
                continue
            # check if this face already registered
            already, user, dist = face_already_registered(enc, db)
            if already:
                messagebox.showwarning("Face exists", f"This face seems already registered as '{user}' (distance {dist:.3f}). Enrollment canceled.")
                return False
            encs.append(enc.tolist())
        if not encs:
            messagebox.showwarning("Enrollment", "No valid face captures collected.")
            return False
        new_face_encoding = np.mean(np.array(encs), axis=0).tolist()

    new_password_hash = None
    new_salt = None
    if login_choice in ("password", "both"):
        if not password_input or len(password_input) < PASSWORD_MIN_LEN:
            messagebox.showwarning("Password", f"Password must be at least {PASSWORD_MIN_LEN} characters.")
            return False
        salt_hex, hash_hex = create_password_hash(password_input)
        new_salt = salt_hex
        new_password_hash = hash_hex

    db[username] = {
        "password": new_password_hash,
        "salt": new_salt,
        "face_encoding": new_face_encoding,
        "login_method": login_choice
    }
    save_db(db)
    messagebox.showinfo("Enrollment", f"User '{username}' enrolled successfully with method '{login_choice}'.")
    return True

def authenticate_by_face(username, db):
    if username not in db:
        messagebox.showerror("No user", "User not found. Enroll first.")
        return False
    if not db[username].get("face_encoding"):
        messagebox.showerror("No face", "No face data stored for this user.")
        return False
    messagebox.showinfo("Authenticate", "Look at the camera and press SPACE to capture for authentication.")
    img = capture_face_image()
    if img is None:
        messagebox.showinfo("Auth", "Authentication canceled.")
        return False
    enc = get_face_encoding(img)
    if enc is None:
        messagebox.showwarning("No face", "No face detected.")
        return False
    stored = np.array(db[username]["face_encoding"])
    matches = face_recognition.compare_faces([stored], enc)
    dist = face_recognition.face_distance([stored], enc)[0]
    if matches[0] and dist < FACE_MATCH_THRESHOLD:
        messagebox.showinfo("Authenticated", "Face unlock successful.")
        return True
    else:
        messagebox.showerror("Failed", f"Face did not match (distance {dist:.3f}).")
        return False

def authenticate_by_password(username, db, password_attempt):
    if username not in db:
        messagebox.showerror("No user", "User not found. Enroll first.")
        return False
    salt = db[username].get("salt")
    hash_hex = db[username].get("password")
    if not salt or not hash_hex:
        messagebox.showerror("No password", "No password set for this user.")
        return False
    if verify_password(password_attempt, salt, hash_hex):
        messagebox.showinfo("Authenticated", "Password correct. Logged in.")
        return True
    else:
        messagebox.showerror("Failed", "Incorrect password.")
        return False

# -------------------------
# GUI App (frame management)
# -------------------------
class TemiOS(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Phone")
        self.geometry("820x540")
        self.resizable(False, False)
        self.db = load_db()
        self.container = tk.Frame(self)
        self.container.pack(fill="both", expand=True)
        self.frames = {}
        for F in (LockScreen, HomeScreen, FileArrangerFrame, WebNarratorFrame, NoiseDetectorFrame, EmailSenderFrame):
            frame = F(parent=self.container, controller=self)
            self.frames[F.__name__] = frame
            frame.grid(row=0, column=0, sticky="nsew")
        self.show_frame("LockScreen")

    def show_frame(self, name):
        frame = self.frames[name]
        frame.tkraise()

# -------------------------
# Lock screen (GUI with choices)
# -------------------------
class LockScreen(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="Face / Password Unlock", font=("Arial", 22)).pack(pady=14)

        entry_frame = tk.Frame(self)
        entry_frame.pack(pady=6)
        tk.Label(entry_frame, text="Input your username:", font=("Arial", 11)).grid(row=0, column=0, sticky="w")
        self.user_entry = tk.Entry(entry_frame, width=28)
        self.user_entry.grid(row=0, column=1, padx=6)

        btn_frame = tk.Frame(self)
        btn_frame.pack(pady=12)
        tk.Button(btn_frame, text="Authenticate (choose)", width=20, command=self.authenticate_choice).grid(row=0, column=0, padx=6)
        tk.Button(btn_frame, text="Enroll new user", width=20, command=self.open_enroll_dialog).grid(row=0, column=1, padx=6)

        tk.Label(self, text="Use SPACE to capture during camera windows. ESC to cancel.", font=("Arial", 9)).pack(pady=4)

    def open_enroll_dialog(self):
        username = self.user_entry.get().strip()
        if not username:
            username = simpledialog.askstring("New user", "Enter username to create:")
            if not username:
                return
        # Ask login method
        method_win = tk.Toplevel(self)
        method_win.title("Choose login method")
        tk.Label(method_win, text=f"Enroll '{username}' — pick method:", font=("Arial", 11)).pack(pady=8)
        choice_var = tk.StringVar(value="face")
        tk.Radiobutton(method_win, text="Face only", variable=choice_var, value="face").pack(anchor="w", padx=12)
        tk.Radiobutton(method_win, text="Password only", variable=choice_var, value="password").pack(anchor="w", padx=12)
        tk.Radiobutton(method_win, text="Both (Face + Password)", variable=choice_var, value="both").pack(anchor="w", padx=12)

        def on_ok():
            choice = choice_var.get()
            pwd = None
            if choice in ("password", "both"):
                pwd = simpledialog.askstring("Password", f"Enter password (min {PASSWORD_MIN_LEN} chars):", show="*")
                if pwd is None:
                    messagebox.showinfo("Canceled", "Enrollment canceled (no password).")
                    method_win.destroy()
                    return
                if len(pwd) < PASSWORD_MIN_LEN:
                    messagebox.showwarning("Password", f"Password must be at least {PASSWORD_MIN_LEN} chars.")
                    return
            success = enroll_user_process(username, self.controller.db, choice, password_input=pwd)
            if success:
                # reload db
                self.controller.db = load_db()
                method_win.destroy()

        tk.Button(method_win, text="OK", command=on_ok).pack(pady=8)

    def authenticate_choice(self):
        username = self.user_entry.get().strip()
        if not username:
            messagebox.showwarning("Missing", "Enter username first.")
            return
        db = self.controller.db
        if username not in db:
            messagebox.showerror("No user", "User not found. Enroll first.")
            return
        methods = []
        if db[username].get("face_encoding"):
            methods.append("Face")
        if db[username].get("password"):
            methods.append("Password")
        if not methods:
            messagebox.showerror("No methods", "User has no login methods configured.")
            return
        if len(methods) == 1:
            if methods[0] == "Face":
                ok = authenticate_by_face(username, db)
                if ok:
                    self.controller.show_frame("HomeScreen")
            else:
                pwd = simpledialog.askstring("Password Login", "Enter password:", show="*")
                if pwd is None:
                    return
                ok = authenticate_by_password(username, db, pwd)
                if ok:
                    self.controller.show_frame("HomeScreen")
        else:
            # both available — ask user which
            pick = messagebox.askquestion("Login method", "User has both Face and Password.\nDo you want to login with Face? (No → Password)")
            if pick == "yes":
                ok = authenticate_by_face(username, db)
                if ok:
                    self.controller.show_frame("HomeScreen")
            else:
                pwd = simpledialog.askstring("Password Login", "Enter password:", show="*")
                if pwd is None:
                    return
                ok = authenticate_by_password(username, db, pwd)
                if ok:
                    self.controller.show_frame("HomeScreen")

# -------------------------
# Emoji-style minimal home
# -------------------------
class HomeScreen(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="TEMI PHONE - Home", font=("Arial", 18)).pack(pady=10)

        grid = tk.Frame(self)
        grid.pack(pady=6)

        # Define apps: emoji, label, target frame
        apps = [
            ("📁", "File Arranger", "FileArrangerFrame"),
            ("🌐", "Web Narrator", "WebNarratorFrame"),
            ("🔊", "Noise Detector", "NoiseDetectorFrame"),
            ("📨", "Email Sender", "EmailSenderFrame"),
        ]

        rows = 2
        cols = 2
        idx = 0
        for r in range(rows):
            for c in range(cols):
                if idx >= len(apps):
                    break
                emoji, label, frame_name = apps[idx]
                box = tk.Frame(grid, width=150, height=120)
                box.grid_propagate(False)
                box.grid(row=r, column=c, padx=18, pady=14)
                icon_lbl = tk.Label(box, text=emoji, font=("Segoe UI Emoji", 44))
                icon_lbl.pack(pady=(6,0))
                name_lbl = tk.Label(box, text=label, font=("Arial", 11))
                name_lbl.pack(pady=(4,0))
                def make_onclick(fn=frame_name, widget=box):
                    def onclick(e=None):
                        original = widget.cget("bg")
                        widget.config(bg="#d9d9d9")
                        widget.after(120, lambda: widget.config(bg=original))
                        controller.show_frame(fn)
                    return onclick
                box.bind("<Button-1>", make_onclick())
                icon_lbl.bind("<Button-1>", make_onclick())
                name_lbl.bind("<Button-1>", make_onclick())
                idx += 1

        tk.Button(self, text="Lock & Return to Face/Password Unlock", command=lambda: controller.show_frame("LockScreen")).pack(pady=10)

# -------------------------
# File Arranger
# -------------------------
class FileArrangerFrame(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="File Arranger", font=("Arial", 16)).pack(pady=8)
        tk.Label(self, text="Select a folder to arrange files into categories.").pack(pady=4)
        tk.Button(self, text="Choose Folder", command=self.choose_folder).pack(pady=6)
        self.log = scrolledtext.ScrolledText(self, width=95, height=16)
        self.log.pack(pady=8)
        tk.Button(self, text="Back Home", command=lambda: controller.show_frame("HomeScreen")).pack()

    def choose_folder(self):
        folder = filedialog.askdirectory()
        if not folder:
            return
        self.log.delete(1.0, tk.END)
        self.log.insert(tk.END, f"Arranging folder: {folder}\n\n")
        threading.Thread(target=self.arrange, args=(folder,), daemon=True).start()

    def arrange(self, base_dir):
        file_types = {
            "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg"],
            "Videos": [".mp4", ".mkv", ".mov", ".avi"],
            "Documents": [".pdf", ".docx", ".doc", ".txt", ".pptx", ".xlsx"],
            "Music": [".mp3", ".wav", ".flac", ".aac"],
            "Archives": [".zip", ".rar", ".tar", ".gz", ".7z", ".iso"],
            "Scripts": [".py", ".js", ".html", ".css", ".cpp", ".java", ".c"],
        }
        moved_any = False
        for filename in os.listdir(base_dir):
            file_path = os.path.join(base_dir, filename)
            if os.path.isdir(file_path):
                continue
            _, ext = os.path.splitext(filename)
            ext = ext.lower()
            moved = False
            for folder, exts in file_types.items():
                if ext in exts:
                    dest = os.path.join(base_dir, folder)
                    os.makedirs(dest, exist_ok=True)
                    try:
                        shutil.move(file_path, os.path.join(dest, filename))
                        self.log.insert(tk.END, f"Moved {filename} → {folder}/\n")
                        moved_any = True
                        moved = True
                        break
                    except Exception as e:
                        self.log.insert(tk.END, f"Failed moving {filename}: {e}\n")
                        moved = True
                        break
            if not moved:
                self.log.insert(tk.END, f"No matching folder for {filename}\n")
        if not moved_any:
            self.log.insert(tk.END, "\nNo files moved (either none matched or already sorted).\n")
        else:
            self.log.insert(tk.END, "\nArrangement complete!\n")

# -------------------------
# Web Narrator
# -------------------------
class WebNarratorFrame(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="Web Narrator", font=("Arial", 16)).pack(pady=8)
        entry_frame = tk.Frame(self)
        entry_frame.pack(pady=6)
        tk.Label(entry_frame, text="Website URL:").grid(row=0, column=0, sticky="w")
        self.url_entry = tk.Entry(entry_frame, width=70)
        self.url_entry.grid(row=0, column=1, padx=6)
        tk.Button(self, text="Fetch & Narrate", command=self.start_narration).pack(pady=6)
        self.output = scrolledtext.ScrolledText(self, width=95, height=16)
        self.output.pack(pady=8)
        tk.Button(self, text="Back Home", command=lambda: controller.show_frame("HomeScreen")).pack()

    def get_web_text(self, url):
        try:
            r = requests.get(url, timeout=10)
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style"]):
                tag.extract()
            return soup.get_text(separator=" ", strip=True)
        except Exception:
            return None

    def start_narration(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("Missing", "Enter a URL.")
            return
        self.output.delete(1.0, tk.END)
        self.output.insert(tk.END, "Fetching...\n")
        def worker():
            text = self.get_web_text(url)
            if not text:
                self.output.insert(tk.END, "Failed to fetch page.\n")
                return
            snippet = text[:5000]
            self.output.delete(1.0, tk.END)
            self.output.insert(tk.END, snippet)
            engine = pyttsx3.init()
            engine.setProperty("rate", 160)
            engine.say(snippet)
            engine.runAndWait()
        threading.Thread(target=worker, daemon=True).start()

# -------------------------
# Noise Detector
# -------------------------
class NoiseDetectorFrame(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="Noise Detector", font=("Arial", 16)).pack(pady=8)
        tk.Label(self, text="Detects sustained loud noises and speaks a warning.").pack(pady=4)
        control_frame = tk.Frame(self)
        control_frame.pack(pady=6)
        self.start_btn = tk.Button(control_frame, text="Start Listening", command=self.start_listening)
        self.stop_btn = tk.Button(control_frame, text="Stop Listening", command=self.stop_listening, state="disabled")
        self.start_btn.grid(row=0, column=0, padx=6)
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.log = scrolledtext.ScrolledText(self, width=95, height=14)
        self.log.pack(pady=8)
        tk.Button(self, text="Back Home", command=lambda: controller.show_frame("HomeScreen")).pack()
        self.listening = False
        self.thread = None

    def start_listening(self):
        if self.listening:
            return
        self.listening = True
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.log.insert(tk.END, "Starting microphone monitor...\n")
        self.thread = threading.Thread(target=self._listen_worker, daemon=True)
        self.thread.start()

    def stop_listening(self):
        if not self.listening:
            return
        self.listening = False
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.log.insert(tk.END, "Stopping microphone monitor...\n")

    def _listen_worker(self):
        engine = pyttsx3.init()
        engine.setProperty("rate", 160)
        THRESHOLD = 1.2
        DURATION = 0.7
        COOLDOWN = 10
        last_warning = 0
        loud_start = None

        def callback(indata, frames, time_info, status):
            nonlocal last_warning, loud_start
            vol = np.linalg.norm(indata)
            now = time.time()
            if vol > THRESHOLD:
                if loud_start is None:
                    loud_start = now
                elif (now - loud_start) >= DURATION and (now - last_warning) >= COOLDOWN:
                    try:
                        engine.say("Stop making noise please.")
                        engine.runAndWait()
                    except Exception:
                        pass
                    last_warning = now
                    loud_start = None
                    self.log.insert(tk.END, f"Loud sound detected at {time.strftime('%H:%M:%S')}\n")
                    self.log.see(tk.END)
            else:
                loud_start = None

        try:
            with sd.InputStream(callback=callback):
                while self.listening:
                    time.sleep(0.1)
        except Exception as e:
            self.log.insert(tk.END, f"Microphone error: {e}\n")
            self.listening = False
            self.start_btn.config(state="normal")
            self.stop_btn.config(state="disabled")

# -------------------------
# Email Sender
# -------------------------
class EmailSenderFrame(tk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent)
        self.controller = controller
        tk.Label(self, text="Email Sender", font=("Arial", 16)).pack(pady=8)
        form = tk.Frame(self)
        form.pack(pady=6)
        tk.Label(form, text="Receiver Email:").grid(row=0, column=0, sticky="w")
        self.rec_entry = tk.Entry(form, width=60)
        self.rec_entry.grid(row=0, column=1, padx=6, pady=3)
        tk.Label(form, text="Subject:").grid(row=1, column=0, sticky="w")
        self.sub_entry = tk.Entry(form, width=60)
        self.sub_entry.grid(row=1, column=1, padx=6, pady=3)
        tk.Label(self, text="Message:").pack(pady=(8,0))
        self.body = scrolledtext.ScrolledText(self, width=95, height=12)
        self.body.pack(padx=15,pady=6)
        tk.Button(self, text="Send Email", command=self.send_email).pack(pady=6)
        tk.Button(self, text="Back Home", command=lambda: controller.show_frame("HomeScreen")).pack(pady=6)

    def send_email(self):
        receiver = self.rec_entry.get().strip()
        subject = self.sub_entry.get().strip()
        body = self.body.get("1.0", tk.END).strip()
        if not receiver or not subject or not body:
            messagebox.showerror("Error", "Please fill all fields.")
            return
        def worker():
            try:
                msg = MIMEText(body)
                msg["Subject"] = subject
                msg["From"] = SENDER_EMAIL
                msg["To"] = receiver
                with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                    server.login(SENDER_EMAIL, APP_PASSWORD)
                    server.send_message(msg)
                messagebox.showinfo("Success", "Email sent successfully!")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to send email:\n{e}")
        threading.Thread(target=worker, daemon=True).start()

# -------------------------
# Launch
# -------------------------
if __name__ == "__main__":
    app = TemiOS()
    app.mainloop()
