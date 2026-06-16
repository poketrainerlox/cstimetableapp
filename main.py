# pip install customtkinter mysql-connector-python requests fpdf pandas openpyxl pillow
import customtkinter as ctk
import mysql.connector
import sqlite3
from mysql.connector import Error
import requests
import json
import os
from datetime import datetime, date
import csv
import tkinter as tk
from fpdf import FPDF
import pandas as pd
from PIL import Image
import threading
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ========== IMPORTS & CONFIG ==========
CONFIG_FILE = "config.json"
GMAIL_SENDER = "sarveshrithvick@gmail.com"
GMAIL_APP_PASS = "plzq gczi zyik yqyg"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

def send_email_notification(recipient_email, teacher_name, period_no, period_time, class_name, subject):
    """Send an email notification to the substitute teacher via Gmail SMTP.
    Runs silently in the background — no browser needed."""
    global GMAIL_SENDER, GMAIL_APP_PASS
    
    html_body = f"""
    <div style="font-family:Arial;padding:20px;background:#1a1a2e;color:white;border-radius:10px;">
        <h2 style="color:#1abc9c;">📋 Substitution Assignment</h2>
        <p>Dear <b>{teacher_name}</b>,</p>
        <p>You have been assigned a substitution duty:</p>
        <table style="border-collapse:collapse;width:100%;margin:15px 0;">
            <tr style="background:#16213e;"><td style="padding:10px;border:1px solid #333;"><b>Period</b></td><td style="padding:10px;border:1px solid #333;">Period {period_no} ({period_time})</td></tr>
            <tr style="background:#1a1a2e;"><td style="padding:10px;border:1px solid #333;"><b>Class</b></td><td style="padding:10px;border:1px solid #333;">{class_name}</td></tr>
            <tr style="background:#16213e;"><td style="padding:10px;border:1px solid #333;"><b>Subject</b></td><td style="padding:10px;border:1px solid #333;">{subject}</td></tr>
        </table>
        <p>Please report to the class on time.</p>
        <p style="color:#888;margin-top:20px;">— NPS Administration Dashboard</p>
    </div>
    """
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"Substitution Alert: Period {period_no} - {class_name} - {subject}"
        msg["From"] = GMAIL_SENDER
        msg["To"] = recipient_email
        msg.attach(MIMEText(html_body, "html"))
        
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(GMAIL_SENDER, GMAIL_APP_PASS)
            server.sendmail(GMAIL_SENDER, recipient_email, msg.as_string())
        return {"success": True}
    except Exception as e:
        print(f"Email Error: {e}")
        return {"error": str(e)}

# ========== SQLITE WRAPPER ==========
class SQLiteCursorWrapper:
    def __init__(self, cursor, dictionary=False):
        self.cursor = cursor
        self.dictionary = dictionary
        if self.dictionary:
            self.cursor.row_factory = self.dict_factory

    def dict_factory(self, cursor, row):
        fields = [col[0] for col in cursor.description]
        return {k: v for k, v in zip(fields, row)}

    def execute(self, query, params=None):
        query = query.replace('%s', '?')
        # Handle YEARWEEK translation
        query = query.replace('YEARWEEK(date, 1) = YEARWEEK(CURDATE(), 1)', "strftime('%Y%W', date) = strftime('%Y%W', 'now')")
        self.cursor.execute(query, params or ())

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    def close(self):
        self.cursor.close()

    @property
    def lastrowid(self):
        return self.cursor.lastrowid
        
    @property
    def description(self):
        return self.cursor.description

class SQLiteConnWrapper:
    def __init__(self, conn):
        self.conn = conn

    def cursor(self, dictionary=False):
        return SQLiteCursorWrapper(self.conn.cursor(), dictionary)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()

    def is_connected(self):
        return True

def init_sqlite_db(conn):
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS teachers (
        teacher_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        phone TEXT,
        email TEXT,
        department TEXT
    );''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS subjects (
        subject_id INTEGER PRIMARY KEY AUTOINCREMENT,
        subject_name TEXT NOT NULL,
        priority_rank INTEGER DEFAULT 5
    );''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS teacher_subject (
        ts_id INTEGER PRIMARY KEY AUTOINCREMENT,
        teacher_id INTEGER,
        subject_id INTEGER,
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id) ON DELETE CASCADE,
        FOREIGN KEY (subject_id) REFERENCES subjects(subject_id) ON DELETE CASCADE
    );''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS classes (
        class_id INTEGER PRIMARY KEY AUTOINCREMENT,
        class_name TEXT NOT NULL,
        section TEXT NOT NULL
    );''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS timetable (
        tt_id INTEGER PRIMARY KEY AUTOINCREMENT,
        class_id INTEGER,
        teacher_id INTEGER,
        subject_id INTEGER,
        day TEXT NOT NULL,
        period_no INTEGER NOT NULL,
        time_start TEXT,
        FOREIGN KEY (class_id) REFERENCES classes(class_id) ON DELETE CASCADE,
        FOREIGN KEY (teacher_id) REFERENCES teachers(teacher_id) ON DELETE SET NULL,
        FOREIGN KEY (subject_id) REFERENCES subjects(subject_id) ON DELETE SET NULL
    );''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS substitutions (
        sub_id INTEGER PRIMARY KEY AUTOINCREMENT,
        date DATE NOT NULL,
        absent_teacher_id INTEGER,
        substitute_teacher_id INTEGER,
        tt_id INTEGER,
        reason TEXT,
        status TEXT DEFAULT 'Pending',
        sms_sent BOOLEAN DEFAULT 0,
        FOREIGN KEY (absent_teacher_id) REFERENCES teachers(teacher_id) ON DELETE CASCADE,
        FOREIGN KEY (substitute_teacher_id) REFERENCES teachers(teacher_id) ON DELETE SET NULL,
        FOREIGN KEY (tt_id) REFERENCES timetable(tt_id) ON DELETE CASCADE
    );''')
    conn.commit()
    cursor.close()

# ========== DATABASE CONNECTION ==========
def get_connection():
    if not os.path.exists(CONFIG_FILE):
        return None
    try:
        with open(CONFIG_FILE, "r") as f:
            config = json.load(f)
            
        if config.get("db_type") == "sqlite":
            conn = sqlite3.connect("school.db")
            init_sqlite_db(conn)
            return SQLiteConnWrapper(conn)
            
        conn = mysql.connector.connect(
            host=config.get("host"),
            user=config.get("user"),
            password=config.get("password"),
            database=config.get("database")
        )
        if conn.is_connected():
            return conn
    except Exception as e:
        print(f"Error connecting to DB: {e}")
    return None

class DBConfigDialog(ctk.CTkToplevel):
    def __init__(self, parent, on_success):
        super().__init__(parent)
        self.title("Database Configuration")
        self.geometry("400x420")
        self.on_success = on_success
        self.grab_set()

        ctk.CTkLabel(self, text="MySQL Connection Setup", font=("Arial", 18, "bold")).pack(pady=10)
        
        self.host = ctk.CTkEntry(self, placeholder_text="Host (e.g. localhost)")
        self.host.pack(pady=5)
        self.host.insert(0, "localhost")

        self.user = ctk.CTkEntry(self, placeholder_text="User (e.g. root)")
        self.user.pack(pady=5)
        self.user.insert(0, "root")

        self.password = ctk.CTkEntry(self, placeholder_text="Password", show="*")
        self.password.pack(pady=5)

        self.database = ctk.CTkEntry(self, placeholder_text="Database Name")
        self.database.pack(pady=5)
        self.database.insert(0, "school")

        self.error_label = ctk.CTkLabel(self, text="", text_color="red")
        self.error_label.pack(pady=5)

        ctk.CTkButton(self, text="Connect & Save", command=self.save_and_connect).pack(pady=5)
        ctk.CTkButton(self, text="Use Local Database (Offline SQLite)", fg_color="#8e44ad", hover_color="#9b59b6", command=self.use_sqlite).pack(pady=15)

    def save_and_connect(self):
        config = {
            "host": self.host.get(),
            "user": self.user.get(),
            "password": self.password.get(),
            "database": self.database.get()
        }
        try:
            conn = mysql.connector.connect(**config)
            if conn.is_connected():
                conn.close()
                with open(CONFIG_FILE, "w") as f:
                    json.dump(config, f)
                self.destroy()
                self.on_success()
        except Error as e:
            self.error_label.configure(text=f"Connection failed: {e}")

    def use_sqlite(self):
        config = {"db_type": "sqlite"}
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)
        
        conn = sqlite3.connect("school.db")
        init_sqlite_db(conn)
        conn.close()
        
        self.destroy()
        self.on_success()

# ========== DATABASE FUNCTIONS ==========
def get_all_teachers(conn):
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM teachers ORDER BY name")
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def get_teacher_schedule(conn, teacher_id, day):
    try:
        cursor = conn.cursor(dictionary=True)
        query = '''
        SELECT t.period_no, s.subject_name, c.class_name, c.section, t.time_start
        FROM timetable t
        JOIN subjects s ON t.subject_id = s.subject_id
        JOIN classes c ON t.class_id = c.class_id
        WHERE t.teacher_id = %s AND t.day = %s
        ORDER BY t.period_no
        '''
        cursor.execute(query, (teacher_id, day))
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def get_teacher_free_periods(conn, teacher_id, day):
    schedule = get_teacher_schedule(conn, teacher_id, day)
    busy_periods = [row['period_no'] for row in schedule]
    return [p for p in range(1, 10) if p not in busy_periods]

def get_subjects_for_teacher(conn, teacher_id):
    try:
        cursor = conn.cursor(dictionary=True)
        query = '''
        SELECT s.subject_id, s.subject_name, s.priority_rank 
        FROM teacher_subject ts
        JOIN subjects s ON ts.subject_id = s.subject_id
        WHERE ts.teacher_id = %s
        '''
        cursor.execute(query, (teacher_id,))
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def get_timetable_for_class(conn, class_id, day):
    try:
        cursor = conn.cursor(dictionary=True)
        query = '''
        SELECT t.period_no, t.time_start, s.subject_name, tr.name as teacher_name, t.teacher_id, t.subject_id
        FROM timetable t
        LEFT JOIN subjects s ON t.subject_id = s.subject_id
        LEFT JOIN teachers tr ON t.teacher_id = tr.teacher_id
        WHERE t.class_id = %s AND t.day = %s
        ORDER BY t.period_no
        '''
        cursor.execute(query, (class_id, day))
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def get_all_subjects(conn):
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM subjects ORDER BY subject_name")
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def add_subject(conn, name, rank):
    try:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO subjects (subject_name, priority_rank) VALUES (%s, %s)", (name, rank))
        conn.commit()
        cursor.close()
        return True
    except: return False

def update_subject(conn, sid, name, rank):
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE subjects SET subject_name=%s, priority_rank=%s WHERE subject_id=%s", (name, rank, sid))
        conn.commit()
        cursor.close()
        return True
    except: return False

def delete_subject(conn, sid):
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM subjects WHERE subject_id=%s", (sid,))
        conn.commit()
        cursor.close()
        return True
    except: return False

def add_teacher(conn, name, phone, email, department, subject_ids):
    try:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO teachers (name, phone, email, department) VALUES (%s, %s, %s, %s)",
                       (name, phone, email, department))
        teacher_id = cursor.lastrowid
        for sid in subject_ids:
            cursor.execute("INSERT INTO teacher_subject (teacher_id, subject_id) VALUES (%s, %s)", (teacher_id, sid))
        conn.commit()
        cursor.close()
        return True
    except Exception as e:
        print(e)
        conn.rollback()
        return False

def update_teacher(conn, teacher_id, name, phone, email, department, subject_ids):
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE teachers SET name=%s, phone=%s, email=%s, department=%s WHERE teacher_id=%s",
                       (name, phone, email, department, teacher_id))
        cursor.execute("DELETE FROM teacher_subject WHERE teacher_id=%s", (teacher_id,))
        for sid in subject_ids:
            cursor.execute("INSERT INTO teacher_subject (teacher_id, subject_id) VALUES (%s, %s)", (teacher_id, sid))
        conn.commit()
        cursor.close()
        return True
    except Exception as e:
        print(e)
        conn.rollback()
        return False

def delete_teacher(conn, teacher_id):
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM teachers WHERE teacher_id = %s", (teacher_id,))
        conn.commit()
        cursor.close()
        return True
    except: return False

def get_all_classes(conn):
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM classes ORDER BY CAST(class_name AS UNSIGNED), section")
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def get_teachers_by_subject(conn, subject_id):
    try:
        cursor = conn.cursor(dictionary=True)
        query = '''
        SELECT t.* FROM teachers t
        JOIN teacher_subject ts ON t.teacher_id = ts.teacher_id
        WHERE ts.subject_id = %s
        '''
        cursor.execute(query, (subject_id,))
        res = cursor.fetchall()
        cursor.close()
        return res
    except: return []

def save_timetable_slot(conn, class_id, teacher_id, subject_id, day, period_no, time_start):
    try:
        cursor = conn.cursor()
        # check if exists
        cursor.execute("SELECT tt_id FROM timetable WHERE class_id=%s AND day=%s AND period_no=%s", (class_id, day, period_no))
        row = cursor.fetchone()
        if row:
            if teacher_id is None or teacher_id == "None":
                cursor.execute("DELETE FROM timetable WHERE tt_id=%s", (row[0],))
            else:
                cursor.execute("UPDATE timetable SET teacher_id=%s, subject_id=%s WHERE tt_id=%s", (teacher_id, subject_id, row[0]))
        elif teacher_id is not None and teacher_id != "None":
            cursor.execute("INSERT INTO timetable (class_id, teacher_id, subject_id, day, period_no, time_start) VALUES (%s, %s, %s, %s, %s, %s)",
                           (class_id, teacher_id, subject_id, day, period_no, time_start))
        conn.commit()
        cursor.close()
    except Exception as e:
        print(e)
        conn.rollback()

def add_substitution(conn, date_val, absent_id, substitute_id, tt_id, reason):
    try:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO substitutions (date, absent_teacher_id, substitute_teacher_id, tt_id, reason)
            VALUES (%s, %s, %s, %s, %s)
        ''', (date_val, absent_id, substitute_id, tt_id, reason))
        conn.commit()
        sub_id = cursor.lastrowid
        cursor.close()
        return sub_id
    except Exception as e:
        print(e)
        conn.rollback()
        return None

def update_substitution_status(conn, sub_id, status):
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE substitutions SET status=%s WHERE sub_id=%s", (status, sub_id))
        conn.commit()
        cursor.close()
    except Exception as e: print(e)

def mark_email_sent(conn, sub_id):
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE substitutions SET sms_sent=TRUE WHERE sub_id=%s", (sub_id,))
        conn.commit()
        cursor.close()
    except: pass

def get_substitutions_by_date(conn, date_val=None, class_id=None, teacher_name=None):
    try:
        cursor = conn.cursor(dictionary=True)
        query = '''
        SELECT s.sub_id, s.date, s.reason, s.status, s.sms_sent,
               t.period_no, c.class_name, c.section, sub.subject_name,
               t1.name as absent_teacher, t2.name as substitute_teacher
        FROM substitutions s
        JOIN timetable t ON s.tt_id = t.tt_id
        JOIN classes c ON t.class_id = c.class_id
        JOIN subjects sub ON t.subject_id = sub.subject_id
        JOIN teachers t1 ON s.absent_teacher_id = t1.teacher_id
        JOIN teachers t2 ON s.substitute_teacher_id = t2.teacher_id
        WHERE 1=1
        '''
        params = []
        if date_val:
            query += " AND s.date = %s"
            params.append(date_val)
        if class_id and class_id != "All":
            query += " AND c.class_id = %s"
            params.append(class_id)
        if teacher_name:
            query += " AND (t1.name LIKE %s OR t2.name LIKE %s)"
            params.extend([f"%{teacher_name}%", f"%{teacher_name}%"])
        
        query += " ORDER BY s.date DESC, t.period_no ASC"
        cursor.execute(query, params)
        res = cursor.fetchall()
        cursor.close()
        return res
    except Exception as e:
        print(e)
        return []

def get_substitution_count_this_week(conn, teacher_id):
    try:
        cursor = conn.cursor()
        query = '''
        SELECT COUNT(*) FROM substitutions 
        WHERE substitute_teacher_id = %s 
        AND YEARWEEK(date, 1) = YEARWEEK(CURDATE(), 1)
        '''
        cursor.execute(query, (teacher_id,))
        count = cursor.fetchone()[0]
        cursor.close()
        return count
    except: return 0

def get_avg_substitution_count_this_week(conn):
    try:
        cursor = conn.cursor()
        query = '''
        SELECT COUNT(*) / (SELECT COUNT(*) FROM teachers) FROM substitutions 
        WHERE YEARWEEK(date, 1) = YEARWEEK(CURDATE(), 1)
        '''
        cursor.execute(query)
        avg = cursor.fetchone()[0]
        cursor.close()
        return float(avg or 0)
    except: return 0

def get_teacher_today_subs(conn, teacher_id, date_val):
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT t.period_no FROM substitutions s JOIN timetable t ON s.tt_id = t.tt_id WHERE s.substitute_teacher_id=%s AND s.date=%s", (teacher_id, date_val))
        res = [row[0] for row in cursor.fetchall()]
        cursor.close()
        return res
    except: return []

# ========== RECOMMENDATION ALGORITHM ==========
def get_recommendations(conn, absent_teacher_id, target_date):
    day_name = target_date.strftime("%A")
    schedule = get_teacher_schedule(conn, absent_teacher_id, day_name)
    if not schedule:
        return {}
    
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM teachers WHERE teacher_id=%s", (absent_teacher_id,))
        absent_teacher = cursor.fetchone()
        cursor.close()
    except: return {}

    avg_subs = get_avg_substitution_count_this_week(conn)
    recommendations = {}
    
    for period in schedule:
        period_no = period['period_no']
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT subject_id FROM subjects WHERE subject_name=%s", (period['subject_name'],))
            sub_res = cursor.fetchone()
            if not sub_res: continue
            subject_id = sub_res['subject_id']
            cursor.close()
        except: continue
        
        potential_teachers = get_teachers_by_subject(conn, subject_id)
        all_teachers = get_all_teachers(conn)
        scored_teachers = []
        for t in all_teachers:
            if t['teacher_id'] == absent_teacher_id: continue
            free_periods = get_teacher_free_periods(conn, t['teacher_id'], day_name)
            if period_no not in free_periods: continue
            
            # Max 6 classes limit check
            regular_classes = 9 - len(free_periods)
            today_subs = get_teacher_today_subs(conn, t['teacher_id'], target_date)
            if period_no in today_subs: continue
            
            if regular_classes + len(today_subs) >= 6:
                continue # Reached daily max limit
            
            score = 0
            reasons = []
            
            teaches_this = any(pt['teacher_id'] == t['teacher_id'] for pt in potential_teachers)
            if teaches_this:
                score += 20
                reasons.append("Subject Match")
                try:
                    cursor = conn.cursor()
                    cursor.execute("SELECT priority_rank FROM subjects WHERE subject_id=%s", (subject_id,))
                    p_rank = cursor.fetchone()[0]
                    cursor.close()
                    if p_rank <= 3:
                        score += 10
                        reasons.append("High Priority Subject")
                except: pass
            else:
                score -= 10
                reasons.append("Different Subject Fallback")
            
            if (period_no - 1) in free_periods:
                score += 8
                reasons.append("Free before")
            if (period_no + 1) in free_periods:
                score += 8
                reasons.append("Free after")
                
            subs_this_week = get_substitution_count_this_week(conn, t['teacher_id'])
            if subs_this_week < avg_subs:
                score += 5
                reasons.append("Few subs this week")
                
            if t['department'] == absent_teacher['department']:
                score += 3
                reasons.append("Same Dept")
                
            if len(today_subs) > 0:
                score -= 3
                reasons.append("Has sub today")
                
            if t['department'] == "Primary":
                score -= 15
                reasons.append("Primary (Low Priority)")
                
            scored_teachers.append({
                "teacher_id": t['teacher_id'],
                "name": t['name'],
                "department": t['department'],
                "phone": t['phone'],
                "score": score,
                "reasons": reasons,
                "free_periods": free_periods
            })
            
        scored_teachers.sort(key=lambda x: x['score'], reverse=True)
        recommendations[period_no] = scored_teachers[:3]
        
    return recommendations


# ========== TIMETABLE GRID WIDGET ==========
class TimetableGrid(ctk.CTkFrame):
    def __init__(self, parent_frame, highlight_mode="none", **kwargs):
        super().__init__(parent_frame, **kwargs)
        self.days = ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday']
        self.times = ['08:20', '09:00', '09:40', '10:30', '11:10', '11:50', '13:00', '13:40', '14:20']
        self.highlight_mode = highlight_mode # "none", "absent", "substitute"
        self.cells = {}
        self.draw_skeleton()

    def draw_skeleton(self):
        for widget in self.winfo_children():
            widget.destroy()
            
        ctk.CTkLabel(self, text="Period", font=("Arial", 12, "bold"), width=80).grid(row=0, column=0, padx=2, pady=2)
        for c, day in enumerate(self.days):
            ctk.CTkLabel(self, text=day, font=("Arial", 12, "bold"), width=120).grid(row=0, column=c+1, padx=2, pady=2)
            
        row_offset = 1
        for r, time_str in enumerate(self.times):
            p_no = r + 1
            if p_no == 4:
                ctk.CTkLabel(self, text="☕ 10 MIN BREAK", fg_color="#34495E", font=("Arial", 12, "bold"), corner_radius=4).grid(row=row_offset, column=0, columnspan=7, sticky="ew", pady=2)
                row_offset += 1
            if p_no == 7:
                ctk.CTkLabel(self, text="🍽️ 30 MIN LUNCH BREAK", fg_color="#34495E", font=("Arial", 12, "bold"), corner_radius=4).grid(row=row_offset, column=0, columnspan=7, sticky="ew", pady=2)
                row_offset += 1
                
            ctk.CTkLabel(self, text=f"P{p_no}\n{time_str}", font=("Arial", 10)).grid(row=row_offset, column=0, padx=2, pady=2)
            for c, day in enumerate(self.days):
                cell = ctk.CTkFrame(self, width=120, height=60, corner_radius=4, fg_color="#2b2b2b")
                cell.grid_propagate(False)
                cell.grid(row=row_offset, column=c+1, padx=2, pady=2)
                lbl = ctk.CTkLabel(cell, text="", font=("Arial", 11), wraplength=110)
                lbl.place(relx=0.5, rely=0.5, anchor="center")
                self.cells[(day, p_no)] = {"frame": cell, "label": lbl}
            row_offset += 1

    def render(self, schedule_data, today_day=None):
        self.draw_skeleton()
        if self.highlight_mode == "substitute":
            for k, v in self.cells.items():
                v["frame"].configure(fg_color="#2ECC71") # Green = Free
                v["label"].configure(text="FREE", text_color="black")
                
        for row in schedule_data:
            day = row['day'] if 'day' in row else today_day
            p_no = row['period_no']
            if not day: continue
            
            cell = self.cells.get((day, p_no))
            if cell:
                c_name = row.get('class_name', '')
                sec = row.get('section', '')
                subj = row.get('subject_name', '')
                teacher = row.get('teacher_name', '')
                
                if self.highlight_mode == "none":
                    text = f"{subj}\n{c_name}{sec}\n{teacher}"
                    cell["frame"].configure(fg_color="#3498db") # Blue
                    cell["label"].configure(text=text, text_color="white")
                elif self.highlight_mode == "absent":
                    text = f"ABSENT\n{c_name}{sec}\n{subj}"
                    cell["frame"].configure(fg_color="#e74c3c") # Red
                    cell["label"].configure(text=text, text_color="white")
                elif self.highlight_mode == "substitute":
                    text = f"BUSY\n{c_name}{sec}\n{subj}"
                    cell["frame"].configure(fg_color="#e67e22") # Orange
                    cell["label"].configure(text=text, text_color="white")


# ========== SUBJECT MANAGER TAB ==========
class SubjectManagerTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        # Left Panel: Form
        self.left_panel = ctk.CTkFrame(self, width=300)
        self.left_panel.pack(side="left", fill="y", padx=20, pady=20)
        
        ctk.CTkLabel(self.left_panel, text="Manage Subject", font=("Arial", 16, "bold")).pack(pady=10)
        
        self.sub_id_var = tk.StringVar()
        self.name_entry = ctk.CTkEntry(self.left_panel, placeholder_text="Subject Name (e.g. Mathematics)")
        self.name_entry.pack(pady=10, fill="x", padx=10)
        
        self.rank_entry = ctk.CTkEntry(self.left_panel, placeholder_text="Priority Rank (1-10, lower=higher prio)")
        self.rank_entry.pack(pady=10, fill="x", padx=10)
        
        btn_frame = ctk.CTkFrame(self.left_panel, fg_color="transparent")
        btn_frame.pack(pady=20, fill="x", padx=10)
        
        self.save_btn = ctk.CTkButton(btn_frame, text="Save Subject", command=self.save_subject)
        self.save_btn.pack(side="left", expand=True, padx=2)
        
        self.clear_btn = ctk.CTkButton(btn_frame, text="Clear", command=self.clear_form, fg_color="#7f8c8d")
        self.clear_btn.pack(side="left", expand=True, padx=2)

        # Right Panel: List
        self.right_panel = ctk.CTkFrame(self)
        self.right_panel.pack(side="left", fill="both", expand=True, padx=20, pady=20)
        
        ctk.CTkLabel(self.right_panel, text="All Subjects", font=("Arial", 16, "bold")).pack(pady=10)
        
        self.list_frame = ctk.CTkScrollableFrame(self.right_panel)
        self.list_frame.pack(fill="both", expand=True, padx=10, pady=10)

    def clear_form(self):
        self.sub_id_var.set("")
        self.name_entry.delete(0, 'end')
        self.rank_entry.delete(0, 'end')

    def load_subjects(self):
        for widget in self.list_frame.winfo_children(): widget.destroy()
        if not self.app.conn: return
        subjects = get_all_subjects(self.app.conn)
        
        for sub in subjects:
            row = ctk.CTkFrame(self.list_frame)
            row.pack(fill="x", pady=2, padx=5)
            ctk.CTkLabel(row, text=f"{sub['subject_name']} (Priority: {sub['priority_rank']})").pack(side="left", padx=10)
            ctk.CTkButton(row, text="Delete", width=60, fg_color="#e74c3c", command=lambda s=sub: self.delete_sub(s['subject_id'])).pack(side="right", padx=5)
            ctk.CTkButton(row, text="Edit", width=60, fg_color="#f39c12", command=lambda s=sub: self.edit_sub(s)).pack(side="right", padx=5)

    def save_subject(self):
        if not self.app.conn: return
        name = self.name_entry.get()
        rank = self.rank_entry.get()
        if not name or not rank:
            tk.messagebox.showwarning("Warning", "All fields are required!")
            return
            
        sid = self.sub_id_var.get()
        if sid:
            update_subject(self.app.conn, sid, name, rank)
        else:
            add_subject(self.app.conn, name, rank)
            
        self.clear_form()
        self.load_subjects()

    def edit_sub(self, sub):
        self.clear_form()
        self.sub_id_var.set(sub['subject_id'])
        self.name_entry.insert(0, sub['subject_name'])
        self.rank_entry.insert(0, str(sub['priority_rank']))

    def delete_sub(self, sid):
        if tk.messagebox.askyesno("Confirm", "Delete this subject?"):
            delete_subject(self.app.conn, sid)
            self.load_subjects()

# ========== TEACHER MANAGER TAB ==========
class TeacherManagerTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        # Left Panel: Form
        self.left_panel = ctk.CTkFrame(self, width=300)
        self.left_panel.pack(side="left", fill="y", padx=20, pady=20)
        
        ctk.CTkLabel(self.left_panel, text="Manage Teacher", font=("Arial", 16, "bold")).pack(pady=10)
        
        self.t_id_var = tk.StringVar()
        self.name_entry = ctk.CTkEntry(self.left_panel, placeholder_text="Full Name (e.g. John Doe)")
        self.name_entry.pack(pady=10, fill="x", padx=10)
        
        self.email_entry = ctk.CTkEntry(self.left_panel, placeholder_text="Email Address (e.g. teacher@nps.edu)")
        self.email_entry.pack(pady=10, fill="x", padx=10)
        
        self.dept_entry = ctk.CTkEntry(self.left_panel, placeholder_text="Department (e.g. Science)")
        self.dept_entry.pack(pady=10, fill="x", padx=10)
        
        ctk.CTkLabel(self.left_panel, text="Assign Subjects:").pack(pady=5)
        self.subjects_frame = ctk.CTkScrollableFrame(self.left_panel, height=120)
        self.subjects_frame.pack(fill="x", padx=10, pady=5)
        self.subject_vars = {}

        btn_frame = ctk.CTkFrame(self.left_panel, fg_color="transparent")
        btn_frame.pack(pady=10, fill="x", padx=10)
        
        self.save_btn = ctk.CTkButton(btn_frame, text="Save", command=self.save_teacher)
        self.save_btn.pack(side="left", expand=True, padx=2)
        
        self.clear_btn = ctk.CTkButton(btn_frame, text="Clear", command=self.clear_form, fg_color="#7f8c8d")
        self.clear_btn.pack(side="left", expand=True, padx=2)

        # Right Panel: List
        self.right_panel = ctk.CTkFrame(self)
        self.right_panel.pack(side="left", fill="both", expand=True, padx=20, pady=20)
        
        ctk.CTkLabel(self.right_panel, text="All Teachers", font=("Arial", 16, "bold")).pack(pady=10)
        
        self.list_frame = ctk.CTkScrollableFrame(self.right_panel)
        self.list_frame.pack(fill="both", expand=True, padx=10, pady=10)

    def load_subjects(self):
        for widget in self.subjects_frame.winfo_children(): widget.destroy()
        if not self.app.conn: return
        subjects = get_all_subjects(self.app.conn)
        self.subject_vars = {}
        for sub in subjects:
            var = ctk.StringVar(value="")
            cb = ctk.CTkCheckBox(self.subjects_frame, text=sub['subject_name'], variable=var, onvalue=str(sub['subject_id']), offvalue="")
            cb.pack(anchor="w", pady=2)
            self.subject_vars[sub['subject_id']] = var

    def load_teachers(self):
        for widget in self.list_frame.winfo_children(): widget.destroy()
        if not self.app.conn: return
        teachers = get_all_teachers(self.app.conn)
        
        for t in teachers:
            row = ctk.CTkFrame(self.list_frame)
            row.pack(fill="x", pady=2, padx=5)
            ctk.CTkLabel(row, text=f"{t['name']} ({t['department']}) - {t['email']}").pack(side="left", padx=10)
            ctk.CTkButton(row, text="Delete", width=60, fg_color="#e74c3c", command=lambda tid=t['teacher_id']: self.delete_t(tid)).pack(side="right", padx=5)
            ctk.CTkButton(row, text="Edit", width=60, fg_color="#f39c12", command=lambda teacher=t: self.edit_t(teacher)).pack(side="right", padx=5)

    def clear_form(self):
        self.t_id_var.set("")
        self.name_entry.delete(0, 'end')
        self.email_entry.delete(0, 'end')
        self.dept_entry.delete(0, 'end')
        for var in self.subject_vars.values():
            var.set("")

    def save_teacher(self):
        if not self.app.conn: return
        name = self.name_entry.get()
        email = self.email_entry.get()
        dept = self.dept_entry.get()
        selected_subs = [int(var.get()) for var in self.subject_vars.values() if var.get()]
        
        if not name:
            tk.messagebox.showwarning("Warning", "Name is required!")
            return
            
        tid = self.t_id_var.get()
        if tid:
            update_teacher(self.app.conn, tid, name, "", email, dept, selected_subs)
        else:
            add_teacher(self.app.conn, name, "", email, dept, selected_subs)
            
        self.clear_form()
        self.load_teachers()

    def edit_t(self, teacher):
        self.clear_form()
        self.t_id_var.set(teacher['teacher_id'])
        self.name_entry.insert(0, teacher['name'])
        self.email_entry.insert(0, teacher['email'] or "")
        self.dept_entry.insert(0, teacher['department'])
        
        ts = get_subjects_for_teacher(self.app.conn, teacher['teacher_id'])
        assigned = [s['subject_id'] for s in ts]
        for sid, var in self.subject_vars.items():
            if sid in assigned:
                var.set(str(sid))

    def delete_t(self, tid):
        if tk.messagebox.askyesno("Confirm", "Delete this teacher and all their timetable slots?"):
            delete_teacher(self.app.conn, tid)
            self.load_teachers()


# ========== TIMETABLE MANAGER TAB ==========
class TimetableManagerTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        top_frame = ctk.CTkFrame(self)
        top_frame.pack(fill="x", padx=20, pady=10)
        
        ctk.CTkLabel(top_frame, text="Select Class:").pack(side="left", padx=5)
        self.class_var = tk.StringVar()
        self.class_dropdown = ctk.CTkOptionMenu(top_frame, variable=self.class_var, command=self.on_class_change)
        self.class_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(top_frame, text="Day:").pack(side="left", padx=5)
        self.day_var = tk.StringVar(value="Monday")
        self.day_dropdown = ctk.CTkOptionMenu(top_frame, variable=self.day_var, values=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'], command=self.on_day_change)
        self.day_dropdown.pack(side="left", padx=5)
        
        # Edit Section
        edit_frame = ctk.CTkFrame(self)
        edit_frame.pack(fill="x", padx=20, pady=10)
        
        ctk.CTkLabel(edit_frame, text="Assign Period:").pack(side="left", padx=5)
        self.period_var = tk.StringVar(value="1")
        self.period_dropdown = ctk.CTkOptionMenu(edit_frame, variable=self.period_var, values=[str(i) for i in range(1, 10)])
        self.period_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(edit_frame, text="Subject:").pack(side="left", padx=5)
        self.subject_var = tk.StringVar()
        self.subject_dropdown = ctk.CTkOptionMenu(edit_frame, variable=self.subject_var, command=self.on_subject_change)
        self.subject_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(edit_frame, text="Teacher:").pack(side="left", padx=5)
        self.teacher_var = tk.StringVar()
        self.teacher_dropdown = ctk.CTkOptionMenu(edit_frame, variable=self.teacher_var)
        self.teacher_dropdown.pack(side="left", padx=5)
        
        ctk.CTkButton(edit_frame, text="Save / Overwrite Slot", command=self.save_slot, fg_color="#e67e22").pack(side="left", padx=15)
        ctk.CTkButton(edit_frame, text="Clear Slot", command=self.clear_slot, fg_color="#e74c3c").pack(side="left", padx=5)

        self.tt_view = TimetableGrid(self, highlight_mode="none")
        self.tt_view.pack(fill="both", expand=True, padx=20, pady=10)
        
        self.class_map = {}
        self.subject_map = {}
        self.teacher_map = {}

    def load_data(self):
        if not self.app.conn: return
        classes = get_all_classes(self.app.conn)
        self.class_map = {f"{c['class_name']}{c['section']}": c['class_id'] for c in classes}
        if self.class_map:
            self.class_dropdown.configure(values=list(self.class_map.keys()))
            if not self.class_var.get() or self.class_var.get() not in self.class_map:
                self.class_var.set(list(self.class_map.keys())[0])
                
        subjects = get_all_subjects(self.app.conn)
        self.subject_map = {s['subject_name']: s['subject_id'] for s in subjects}
        if self.subject_map:
            self.subject_dropdown.configure(values=list(self.subject_map.keys()))
            if not self.subject_var.get() or self.subject_var.get() not in self.subject_map:
                self.subject_var.set(list(self.subject_map.keys())[0])
            self.on_subject_change(self.subject_var.get())
        
        self.refresh_grid()

    def on_subject_change(self, choice):
        if not self.app.conn: return
        sid = self.subject_map.get(choice)
        teachers = get_teachers_by_subject(self.app.conn, sid)
        self.teacher_map = {t['name']: t['teacher_id'] for t in teachers}
        if self.teacher_map:
            self.teacher_dropdown.configure(values=list(self.teacher_map.keys()))
            self.teacher_var.set(list(self.teacher_map.keys())[0])
        else:
            self.teacher_dropdown.configure(values=["None"])
            self.teacher_var.set("None")

    def on_class_change(self, choice):
        self.refresh_grid()

    def on_day_change(self, choice):
        self.refresh_grid()

    def refresh_grid(self):
        if not self.app.conn: return
        cid = self.class_map.get(self.class_var.get())
        day = self.day_var.get()
        if cid and day:
            data = get_timetable_for_class(self.app.conn, cid, day)
            self.tt_view.render(data, day)

    def get_time_for_period(self, p):
        return self.tt_view.times[int(p)-1]

    def save_slot(self):
        cid = self.class_map.get(self.class_var.get())
        sid = self.subject_map.get(self.subject_var.get())
        tid = self.teacher_map.get(self.teacher_var.get())
        day = self.day_var.get()
        p = self.period_var.get()
        
        if tid is None and self.teacher_var.get() != "None":
             tk.messagebox.showwarning("Warning", "Invalid teacher selected.")
             return
             
        save_timetable_slot(self.app.conn, cid, tid, sid, day, p, self.get_time_for_period(p))
        self.refresh_grid()

    def clear_slot(self):
        cid = self.class_map.get(self.class_var.get())
        day = self.day_var.get()
        p = self.period_var.get()
        save_timetable_slot(self.app.conn, cid, "None", None, day, p, self.get_time_for_period(p))
        self.refresh_grid()


# ========== ADD SUBSTITUTION TAB ==========
class AddSubstitutionTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        top_frame = ctk.CTkFrame(self)
        top_frame.pack(fill="x", padx=20, pady=10)
        
        ctk.CTkLabel(top_frame, text="Date:").pack(side="left", padx=5)
        self.date_var = tk.StringVar(value=str(date.today()))
        self.date_entry = ctk.CTkEntry(top_frame, textvariable=self.date_var, width=100)
        self.date_entry.pack(side="left", padx=5)
        
        ctk.CTkLabel(top_frame, text="Absent Teacher:").pack(side="left", padx=5)
        self.teacher_var = tk.StringVar()
        self.teacher_dropdown = ctk.CTkOptionMenu(top_frame, variable=self.teacher_var, command=self.on_teacher_select)
        self.teacher_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(top_frame, text="Reason:").pack(side="left", padx=5)
        self.reason_var = tk.StringVar(value="Absent")
        self.reason_entry = ctk.CTkEntry(top_frame, textvariable=self.reason_var, width=120)
        self.reason_entry.pack(side="left", padx=5)
        
        ctk.CTkButton(top_frame, text="Find Substitutes", command=self.find_subs).pack(side="left", padx=15)
        
        self.teacher_map = {}
        self.current_schedule = []
        self.recommendations = {}

        # Grids
        grid_frame = ctk.CTkFrame(self, fg_color="transparent")
        grid_frame.pack(fill="both", expand=True, padx=20, pady=5)
        
        left_grid = ctk.CTkFrame(grid_frame)
        left_grid.pack(side="left", fill="both", expand=True, padx=5)
        ctk.CTkLabel(left_grid, text="Absent Teacher's Schedule", font=("Arial", 14, "bold")).pack(pady=5)
        self.absent_tt = TimetableGrid(left_grid, highlight_mode="absent")
        self.absent_tt.pack(fill="both", expand=True)
        
        right_grid = ctk.CTkFrame(grid_frame)
        right_grid.pack(side="right", fill="both", expand=True, padx=5)
        ctk.CTkLabel(right_grid, text="Selected Substitute's Schedule", font=("Arial", 14, "bold")).pack(pady=5)
        self.sub_tt = TimetableGrid(right_grid, highlight_mode="substitute")
        self.sub_tt.pack(fill="both", expand=True)

        # Action Panel
        action_frame = ctk.CTkFrame(self)
        action_frame.pack(fill="x", padx=20, pady=10)
        
        ctk.CTkLabel(action_frame, text="Period:").pack(side="left", padx=5)
        self.period_var = tk.StringVar()
        self.period_dropdown = ctk.CTkOptionMenu(action_frame, variable=self.period_var, command=self.on_period_select)
        self.period_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(action_frame, text="Recommendation:").pack(side="left", padx=5)
        self.rec_var = tk.StringVar()
        self.rec_dropdown = ctk.CTkOptionMenu(action_frame, variable=self.rec_var, width=250)
        self.rec_dropdown.pack(side="left", padx=5)
        
        ctk.CTkButton(action_frame, text="Preview Schedule", command=self.preview_sub).pack(side="left", padx=5)
        self.send_email_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(action_frame, text="📧 Email Teacher", variable=self.send_email_var).pack(side="left", padx=10)
        ctk.CTkButton(action_frame, text="✅ Assign", fg_color="#27ae60", command=self.assign_sub).pack(side="left", padx=15)

    def load_teachers(self):
        if not self.app.conn: return
        teachers = get_all_teachers(self.app.conn)
        self.teacher_map = {t['name']: t['teacher_id'] for t in teachers}
        if self.teacher_map:
            self.teacher_dropdown.configure(values=list(self.teacher_map.keys()))
            self.teacher_var.set(list(self.teacher_map.keys())[0])

    def on_teacher_select(self, choice):
        self.absent_tt.draw_skeleton()
        self.sub_tt.draw_skeleton()
        self.period_dropdown.configure(values=[""])
        self.period_var.set("")
        self.rec_dropdown.configure(values=[""])
        self.rec_var.set("")

    def find_subs(self):
        if not self.app.conn: return
        tid = self.teacher_map.get(self.teacher_var.get())
        try:
            d = datetime.strptime(self.date_var.get(), "%Y-%m-%d").date()
        except:
            tk.messagebox.showerror("Error", "Invalid Date. Use YYYY-MM-DD")
            return
            
        day_name = d.strftime("%A")
        self.current_schedule = get_teacher_schedule(self.app.conn, tid, day_name)
        
        # fix keys to match grid expectations
        formatted_sched = []
        for row in self.current_schedule:
            formatted_sched.append({
                "day": day_name,
                "period_no": row['period_no'],
                "subject_name": row['subject_name'],
                "class_name": row['class_name'],
                "section": row['section'],
                "teacher_name": self.teacher_var.get()
            })
            
        self.absent_tt.render(formatted_sched, day_name)
        self.recommendations = get_recommendations(self.app.conn, tid, d)
        
        if self.current_schedule:
            periods = [str(r['period_no']) for r in self.current_schedule]
            self.period_dropdown.configure(values=periods)
            self.period_var.set(periods[0])
            self.on_period_select(periods[0])
        else:
            tk.messagebox.showinfo("Info", "Teacher has no classes on this day.")

    def on_period_select(self, choice):
        if not choice: return
        p_no = int(choice)
        recs = self.recommendations.get(p_no, [])
        if recs:
            options = [f"{r['name']} (Score: {r['score']}) - {', '.join(r['reasons'])}" for r in recs]
            self.rec_dropdown.configure(values=options)
            self.rec_var.set(options[0])
        else:
            self.rec_dropdown.configure(values=["No suitable substitutes found"])
            self.rec_var.set("No suitable substitutes found")

    def preview_sub(self):
        sel = self.rec_var.get()
        if "Score:" not in sel: return
        sub_name = sel.split(" (Score")[0]
        sub_id = self.teacher_map.get(sub_name)
        
        try: d = datetime.strptime(self.date_var.get(), "%Y-%m-%d").date()
        except: return
        
        sched = get_teacher_schedule(self.app.conn, sub_id, d.strftime("%A"))
        formatted_sched = []
        for row in sched:
            formatted_sched.append({
                "day": d.strftime("%A"),
                "period_no": row['period_no'],
                "subject_name": row['subject_name'],
                "class_name": row['class_name'],
                "section": row['section'],
                "teacher_name": sub_name
            })
        self.sub_tt.render(formatted_sched, d.strftime("%A"))

    def assign_sub(self):
        sel = self.rec_var.get()
        if "Score:" not in sel: return
        sub_name = sel.split(" (Score")[0]
        sub_id = self.teacher_map.get(sub_name)
        absent_id = self.teacher_map.get(self.teacher_var.get())
        p_no = int(self.period_var.get())
        d_str = self.date_var.get()
        try: d = datetime.strptime(d_str, "%Y-%m-%d").date()
        except: return
        
        # Get tt_id
        cursor = self.app.conn.cursor()
        cursor.execute("SELECT t.tt_id, t.time_start, c.class_name, c.section, s.subject_name FROM timetable t JOIN classes c ON t.class_id=c.class_id JOIN subjects s ON t.subject_id=s.subject_id WHERE t.teacher_id=%s AND t.day=%s AND t.period_no=%s", (absent_id, d.strftime("%A"), p_no))
        row = cursor.fetchone()
        cursor.close()
        if not row: return
        
        tt_id, time_start, c_name, c_sec, subj = row[0], row[1], row[2], row[3], row[4]
        
        reason_val = self.reason_var.get()
        if not reason_val: reason_val = "Absent"
        sub_rec_id = add_substitution(self.app.conn, d_str, absent_id, sub_id, tt_id, reason_val)
        if sub_rec_id:
            tk.messagebox.showinfo("Success", f"Assigned {sub_name} to Period {p_no}")
            
            # get email
            cursor = self.app.conn.cursor()
            cursor.execute("SELECT email FROM teachers WHERE teacher_id=%s", (sub_id,))
            email = cursor.fetchone()[0]
            cursor.close()
            
            if self.send_email_var.get():
                global GMAIL_SENDER, GMAIL_APP_PASS
                if not email or email.strip() == "":
                    ans = tk.messagebox.askyesno("Missing Email", f"{sub_name} has no email address.\nDo you want to assign one now?")
                    if ans:
                        dialog = ctk.CTkInputDialog(text=f"Enter email for {sub_name}:", title="Assign Email")
                        new_email = dialog.get_input()
                        if new_email and new_email.strip():
                            email = new_email.strip()
                            cursor = self.app.conn.cursor()
                            cursor.execute("UPDATE teachers SET email=%s WHERE teacher_id=%s", (email, sub_id))
                            self.app.conn.commit()
                            cursor.close()
                        else:
                            tk.messagebox.showinfo("Cancelled", "Email notification cancelled.")
                            self.find_subs()
                            return
                    else:
                        tk.messagebox.showinfo("Cancelled", "Email notification cancelled.")
                        self.find_subs()
                        return
                
                # Check Gmail credentials
                if not GMAIL_SENDER or not GMAIL_APP_PASS:
                    dialog = ctk.CTkInputDialog(text="Enter your Gmail address:", title="Gmail Setup")
                    sender = dialog.get_input()
                    if not sender:
                        tk.messagebox.showinfo("Cancelled", "Email notification cancelled.")
                        self.find_subs()
                        return
                    dialog2 = ctk.CTkInputDialog(text="Enter your Gmail App Password\n(Google Account → Security → App Passwords):", title="Gmail App Password")
                    app_pass = dialog2.get_input()
                    if not app_pass:
                        tk.messagebox.showinfo("Cancelled", "Email notification cancelled.")
                        self.find_subs()
                        return
                    GMAIL_SENDER = sender.strip()
                    GMAIL_APP_PASS = app_pass.strip()
                
                ans = tk.messagebox.askyesno("Confirm Email", f"Send email notification to {sub_name} at {email}?")
                if not ans:
                    tk.messagebox.showinfo("Cancelled", "Email notification cancelled.")
                    self.find_subs()
                    return

                # Send email in background thread
                def _send():
                    res = send_email_notification(email, sub_name, p_no, time_start, f"{c_name}{c_sec}", subj)
                    if res.get("success"):
                        mark_email_sent(self.app.conn, sub_rec_id)
                        self.after(0, lambda: tk.messagebox.showinfo("Email Sent ✅", f"Email notification sent successfully to {sub_name} at {email}!"))
                    else:
                        self.after(0, lambda: tk.messagebox.showerror("Email Error", f"Failed to send email: {res.get('error', 'Unknown Error')}"))
                
                threading.Thread(target=_send, daemon=True).start()
            
            self.find_subs()
        else:
            tk.messagebox.showerror("Error", "Failed to assign.")


# ========== CURRENT SUBSTITUTIONS TAB ==========
class CurrentSubstitutionsTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        filter_frame = ctk.CTkFrame(self)
        filter_frame.pack(fill="x", padx=20, pady=10)
        
        ctk.CTkLabel(filter_frame, text="Date:").pack(side="left", padx=5)
        self.date_var = tk.StringVar()
        ctk.CTkEntry(filter_frame, textvariable=self.date_var, width=100, placeholder_text="YYYY-MM-DD").pack(side="left", padx=5)
        
        ctk.CTkLabel(filter_frame, text="Class:").pack(side="left", padx=5)
        self.class_var = tk.StringVar(value="All")
        self.class_dropdown = ctk.CTkOptionMenu(filter_frame, variable=self.class_var)
        self.class_dropdown.pack(side="left", padx=5)
        
        ctk.CTkLabel(filter_frame, text="Teacher Name:").pack(side="left", padx=5)
        self.search_var = tk.StringVar()
        ctk.CTkEntry(filter_frame, textvariable=self.search_var, width=150, placeholder_text="Search...").pack(side="left", padx=5)
        
        ctk.CTkButton(filter_frame, text="Filter", command=self.load_data).pack(side="left", padx=10)
        
        self.table_frame = ctk.CTkScrollableFrame(self)
        self.table_frame.pack(fill="both", expand=True, padx=20, pady=10)
        
        self.class_map = {}

    def load_classes(self):
        if not self.app.conn: return
        classes = get_all_classes(self.app.conn)
        self.class_map = {f"{c['class_name']}{c['section']}": c['class_id'] for c in classes}
        vals = ["All"] + list(self.class_map.keys())
        self.class_dropdown.configure(values=vals)

    def load_data(self):
        for w in self.table_frame.winfo_children(): w.destroy()
        if not self.app.conn: return
        
        d_val = self.date_var.get() if self.date_var.get() else None
        c_val = self.class_map.get(self.class_var.get()) if self.class_var.get() != "All" else None
        t_val = self.search_var.get() if self.search_var.get() else None
        
        data = get_substitutions_by_date(self.app.conn, d_val, c_val, t_val)
        
        headers = ["Date", "Period", "Class", "Subject", "Absent", "Substitute", "Status", "Email", "Actions"]
        for c, h in enumerate(headers):
            ctk.CTkLabel(self.table_frame, text=h, font=("Arial", 12, "bold"), width=100).grid(row=0, column=c, padx=5, pady=5)
            
        for r, row in enumerate(data):
            ctk.CTkLabel(self.table_frame, text=str(row['date']), width=100).grid(row=r+1, column=0, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=f"P{row['period_no']}", width=100).grid(row=r+1, column=1, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=f"{row['class_name']}{row['section']}", width=100).grid(row=r+1, column=2, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['subject_name'], width=100).grid(row=r+1, column=3, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['absent_teacher'], width=100).grid(row=r+1, column=4, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['substitute_teacher'], width=100).grid(row=r+1, column=5, padx=5, pady=2)
            
            status_color = "white"
            if row['status'] == "Completed": status_color = "#2ecc71"
            elif row['status'] == "Confirmed": status_color = "#f1c40f"
            
            ctk.CTkLabel(self.table_frame, text=row['status'], text_color=status_color, width=100).grid(row=r+1, column=6, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text="✅" if row['sms_sent'] else "❌", width=100).grid(row=r+1, column=7, padx=5, pady=2)
            
            action_frame = ctk.CTkFrame(self.table_frame, fg_color="transparent")
            action_frame.grid(row=r+1, column=8, padx=5, pady=2)
            
            ctk.CTkButton(action_frame, text="Confirm", width=60, fg_color="#f39c12", command=lambda id=row['sub_id']: self.change_status(id, "Confirmed")).pack(side="left", padx=2)
            ctk.CTkButton(action_frame, text="Complete", width=60, fg_color="#27ae60", command=lambda id=row['sub_id']: self.change_status(id, "Completed")).pack(side="left", padx=2)

    def change_status(self, sub_id, new_status):
        update_substitution_status(self.app.conn, sub_id, new_status)
        self.load_data()


# ========== LOGS & EXPORT TAB ==========
class LogsTab(ctk.CTkFrame):
    def __init__(self, parent, app_core):
        super().__init__(parent)
        self.app = app_core
        
        ctk.CTkLabel(self, text="Substitution Logs & Exports", font=("Arial", 18, "bold")).pack(pady=15)
        
        btn_frame = ctk.CTkFrame(self)
        btn_frame.pack(pady=20)
        
        ctk.CTkButton(btn_frame, text="Download as PDF", font=("Arial", 14), width=150, height=40, command=self.export_pdf).pack(side="left", padx=10)
        ctk.CTkButton(btn_frame, text="Download as Excel", font=("Arial", 14), width=150, height=40, command=self.export_excel).pack(side="left", padx=10)

        self.table_frame = ctk.CTkScrollableFrame(self)
        self.table_frame.pack(fill="both", expand=True, padx=20, pady=10)
        self.current_data = []

    def load_data(self):
        for w in self.table_frame.winfo_children(): w.destroy()
        if not self.app.conn: return
        
        self.current_data = get_substitutions_by_date(self.app.conn, None, None, None)
        
        headers = ["Date", "Period", "Class", "Subject", "Absent", "Substitute", "Reason", "Status"]
        for c, h in enumerate(headers):
            ctk.CTkLabel(self.table_frame, text=h, font=("Arial", 12, "bold"), width=100).grid(row=0, column=c, padx=5, pady=5)
            
        for r, row in enumerate(self.current_data):
            ctk.CTkLabel(self.table_frame, text=str(row['date']), width=100).grid(row=r+1, column=0, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=f"P{row['period_no']}", width=100).grid(row=r+1, column=1, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=f"{row['class_name']}{row['section']}", width=100).grid(row=r+1, column=2, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['subject_name'], width=100).grid(row=r+1, column=3, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['absent_teacher'], width=100).grid(row=r+1, column=4, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['substitute_teacher'], width=100).grid(row=r+1, column=5, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['reason'], width=100).grid(row=r+1, column=6, padx=5, pady=2)
            ctk.CTkLabel(self.table_frame, text=row['status'], width=100).grid(row=r+1, column=7, padx=5, pady=2)

    def export_pdf(self):
        if not self.current_data:
            tk.messagebox.showwarning("Warning", "No logs to export.")
            return
        try:
            pdf = FPDF(orientation='L', unit='mm', format='A4')
            pdf.add_page()
            pdf.set_font("Arial", 'B', 16)
            pdf.cell(0, 10, "Teacher Substitution Logs", ln=1, align="C")
            pdf.ln(5)
            
            pdf.set_font("Arial", 'B', 10)
            col_widths = [30, 20, 20, 45, 50, 50, 30, 30]
            headers = ["Date", "Period", "Class", "Subject", "Absent", "Substitute", "Reason", "Status"]
            
            for i in range(len(headers)):
                pdf.cell(col_widths[i], 10, headers[i], border=1)
            pdf.ln()
            
            pdf.set_font("Arial", '', 9)
            for row in self.current_data:
                pdf.cell(col_widths[0], 10, str(row['date']), border=1)
                pdf.cell(col_widths[1], 10, f"P{row['period_no']}", border=1)
                pdf.cell(col_widths[2], 10, f"{row['class_name']}{row['section']}", border=1)
                pdf.cell(col_widths[3], 10, str(row['subject_name']), border=1)
                pdf.cell(col_widths[4], 10, str(row['absent_teacher']), border=1)
                pdf.cell(col_widths[5], 10, str(row['substitute_teacher']), border=1)
                pdf.cell(col_widths[6], 10, str(row['reason']), border=1)
                pdf.cell(col_widths[7], 10, str(row['status']), border=1)
                pdf.ln()
                
            pdf.output("substitution_logs.pdf")
            tk.messagebox.showinfo("Success", "Logs exported successfully to substitution_logs.pdf")
        except Exception as e:
            print(e)
            tk.messagebox.showerror("Error", f"Failed to export PDF: {e}")

    def export_excel(self):
        if not self.current_data:
            tk.messagebox.showwarning("Warning", "No logs to export.")
            return
        try:
            data = []
            for row in self.current_data:
                data.append({
                    "Date": str(row['date']),
                    "Period": f"P{row['period_no']}",
                    "Class": f"{row['class_name']}{row['section']}",
                    "Subject": row['subject_name'],
                    "Absent Teacher": row['absent_teacher'],
                    "Substitute": row['substitute_teacher'],
                    "Reason": row['reason'],
                    "Status": row['status'],
                    "Email Sent": "Yes" if row['sms_sent'] else "No"
                })
            df = pd.DataFrame(data)
            df.to_excel("substitution_logs.xlsx", index=False)
            tk.messagebox.showinfo("Success", "Logs exported successfully to substitution_logs.xlsx")
        except Exception as e:
            print(e)
            tk.messagebox.showerror("Error", f"Failed to export Excel: {e}")


# ========== HELP TAB ==========
class HelpTab(ctk.CTkFrame):
    def __init__(self, parent):
        super().__init__(parent)
        
        scroll = ctk.CTkScrollableFrame(self)
        scroll.pack(fill="both", expand=True, padx=20, pady=20)
        
        title = ctk.CTkLabel(scroll, text="Help & Instructions", font=("Arial", 24, "bold"))
        title.pack(pady=10)
        
        instructions = """Welcome to the Teacher Substitution Dashboard!

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📚 1. SUBJECT MANAGER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
View, add, edit, or delete subjects taught at the school.
• Subject Name: The official name (e.g. Mathematics, Physics).
• Priority Rank: Determines how strongly a substitute who teaches this subject is preferred.
  - 1 = Highest Priority (Core subjects like Maths, Science, English)
  - 2 = Medium Priority (Languages like Hindi, French)
  - 5 = Low Priority (Art, Library, PE)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
👨‍🏫 2. TEACHER MANAGER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Add, edit, or remove teachers from the system.
• Full Name, Email Address, and Department.
• Email is used to send substitution notifications via Gmail.
• Assign one or more subjects to each teacher using checkboxes.
• "Primary" department teachers are given lowest priority for senior-class substitutions.
• Click "Edit" to modify details, "Delete" to remove.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📅 3. TIMETABLE MANAGER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
View and edit the weekly timetable for any class (LKG to 12).
• 9 Periods per day: 08:20 AM to 03:00 PM.
• 10-minute break after Period 3, 30-minute lunch after Period 6.
• Select a class, day, subject, teacher, and period number.
• Click "Save / Overwrite Slot" to assign or change a slot.
• Click "Clear Slot" to remove a teacher from a period.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔄 4. ADD SUBSTITUTION (Core Engine)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
When a teacher is absent:
1. Select the date and the absent teacher's name.
2. Enter the reason for absence (e.g., Medical Leave, OD).
3. Click "Find Substitutes" to run the recommendation algorithm.
4. The system scores every available teacher for each period:
   • +20 points: Teaches the same subject (Subject Match)
   • +10 points: High priority subject (rank ≤ 3)
   • +8 points: Free in the period before or after
   • +5 points: Fewer substitutions this week than average
   • +3 points: Same department as absent teacher
   • -3 points: Already has a substitution today
   • -10 points: Different subject (fallback only)
   • -15 points: Primary department teacher
5. Teachers with 6+ classes that day are automatically excluded.
6. Select a period, pick a recommended substitute, preview their schedule.
7. Check "📧 Email Teacher" to send them a real email notification!
   • The system uses Gmail SMTP to send a beautifully formatted HTML email silently in the background.
   • On first use, you'll be prompted for your Gmail address and App Password.
   • If the teacher has no email, you'll be prompted to enter one.
   • Emails are sent instantly with zero browser popups.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📊 5. CURRENT SUBSTITUTIONS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
View today's active substitutions with full details.
Mark substitutions as "Completed" once the period is over.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📁 6. LOGS & EXPORT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
View the complete historical log of all substitutions.
Filter by date, class, or teacher name.
Export to Excel (.xlsx) for record-keeping.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚡ IMPORTANT NOTES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• All changes are saved automatically to the database.
• The dashboard operates in real-time — changes to subjects, teachers, or timetable slots instantly reflect across all tabs.
• Email notifications use Gmail SMTP (requires a Gmail App Password — see Google Account → Security → App Passwords).
• Emails are sent silently in the background with no browser interaction.
• The system supports both MySQL (online) and SQLite (offline) databases."""
        
        text_box = ctk.CTkTextbox(scroll, font=("Arial", 14), wrap="word")
        text_box.pack(fill="both", expand=True, pady=10)
        text_box.insert("1.0", instructions)
        text_box.configure(state="disabled")


# ========== MAIN APP ==========
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("NPS Teacher Substitution Dashboard")
        self.geometry("1300x800")
        
        self.conn = get_connection()
        if not self.conn:
            self.withdraw()
            dialog = DBConfigDialog(self, self.on_db_configured)
            self.wait_window(dialog)
        else:
            self.build_ui()

    def on_db_configured(self):
        self.deiconify()
        self.conn = get_connection()
        self.build_ui()

    def build_ui(self):
        # Header with Logo
        self.header = ctk.CTkFrame(self, height=80, fg_color="#1abc9c")
        self.header.pack(fill="x", side="top")
        
        # Check if user uploaded nps_logo.png
        if os.path.exists("nps_logo.png"):
            try:
                img = ctk.CTkImage(light_image=Image.open("nps_logo.png"), size=(350, 75))
                ctk.CTkLabel(self.header, image=img, text="").pack(side="left", padx=20, pady=5)
            except: pass

        ctk.CTkLabel(self.header, text="Teacher Substitution Dashboard", font=("Arial", 16), text_color="white").pack(side="right", padx=20, pady=10)

        self.tabview = ctk.CTkTabview(self)
        self.tabview.pack(fill="both", expand=True, padx=10, pady=10)
        
        self.tab0 = self.tabview.add("Subject Manager")
        self.tab1 = self.tabview.add("Teacher Manager")
        self.tab2 = self.tabview.add("Timetable Manager")
        self.tab3 = self.tabview.add("Add Substitution")
        self.tab4 = self.tabview.add("Current Substitutions")
        self.tab5 = self.tabview.add("Logs & Export")
        self.tab6 = self.tabview.add("Help & Instructions")
        
        self.status_bar = ctk.CTkFrame(self, height=30)
        self.status_bar.pack(fill="x", side="bottom", padx=10, pady=5)
        self.status_label = ctk.CTkLabel(self.status_bar, text="Status: Connected")
        self.status_label.pack(side="left", padx=10)
        
        self.subject_tab = SubjectManagerTab(self.tab0, self)
        self.subject_tab.pack(fill="both", expand=True)

        self.teacher_tab = TeacherManagerTab(self.tab1, self)
        self.teacher_tab.pack(fill="both", expand=True)
        
        self.timetable_tab = TimetableManagerTab(self.tab2, self)
        self.timetable_tab.pack(fill="both", expand=True)
        
        self.sub_tab = AddSubstitutionTab(self.tab3, self)
        self.sub_tab.pack(fill="both", expand=True)
        
        self.current_sub_tab = CurrentSubstitutionsTab(self.tab4, self)
        self.current_sub_tab.pack(fill="both", expand=True)
        
        self.logs_tab = LogsTab(self.tab5, self)
        self.logs_tab.pack(fill="both", expand=True)
        
        self.help_tab = HelpTab(self.tab6)
        self.help_tab.pack(fill="both", expand=True)
        
        # Load initial data
        self.subject_tab.load_subjects()
        self.teacher_tab.load_subjects()
        self.teacher_tab.load_teachers()
        self.timetable_tab.load_data()
        self.sub_tab.load_teachers()
        self.current_sub_tab.load_classes()
        self.current_sub_tab.load_data()
        self.logs_tab.load_data()
        
        # bind tab change to refresh
        self.tabview.configure(command=self.on_tab_change)
        
    def on_tab_change(self):
        curr = self.tabview.get()
        if curr == "Subject Manager":
            self.subject_tab.load_subjects()
        elif curr == "Teacher Manager":
            self.teacher_tab.load_subjects()
            self.teacher_tab.load_teachers()
        elif curr == "Timetable Manager":
            self.timetable_tab.load_data()
        elif curr == "Add Substitution":
            self.sub_tab.load_teachers()
        elif curr == "Current Substitutions":
            self.current_sub_tab.load_classes()
            self.current_sub_tab.load_data()
        elif curr == "Logs & Export":
            self.logs_tab.load_data()
        self.refresh_status()

    def refresh_status(self):
        if self.conn and self.conn.is_connected():
            self.status_label.configure(text="Status: Connected", text_color="#2ecc71")
        else:
            self.status_label.configure(text="Status: Disconnected", text_color="#e74c3c")

if __name__ == "__main__":
    app = App()
    app.mainloop()
