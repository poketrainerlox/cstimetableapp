from flask import Flask, jsonify, request, render_template, send_from_directory, send_file, Response, stream_with_context
import tempfile
import os
import sqlite3
import threading
import webbrowser
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import openpyxl
from fpdf import FPDF
from datetime import datetime as dt_parse

# Import the advanced OR-Tools solver
import scheduler_ortools as scheduler_v2

import urllib.request
import urllib.error
import json

import shutil
import platform

app = Flask(__name__)

import sys

base_dir = os.path.dirname(sys.executable) if hasattr(sys, 'frozen') else os.path.dirname(os.path.abspath(__file__))

def get_persistent_db_path():
    return os.path.join(base_dir, 'school.db')

DB_PATH = get_persistent_db_path()

GMAIL_SENDER = "YOUR_EMAIL@gmail.com"
GMAIL_APP_PASS = "YOUR_APP_PASSWORD"

DEEPSEEK_API_KEY = "YOUR_DEEPSEEK_API_KEY"
AI_ENABLED = True

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def auto_seed_constraints():
    """Auto-seed standard NPS constraints directly using sqlite3 (no Flask context needed)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    count = c.execute("SELECT COUNT(*) FROM constraints WHERE rule_type='max_consecutive'").fetchone()[0]
    if count > 0:
        conn.close()
        return
    
    def t(code):
        r = c.execute("SELECT teacher_id FROM teachers WHERE code=?", (code,)).fetchone()
        return r[0] if r else None
    
    rules = [
        ("max_consecutive", None, None, None, None, None, None, "3", "Max 3 consecutive periods for any teacher"),
        ("subject_stream", None, None, None, None, None, None, "3to8:DIGISTEM|SCILAB", "Grades 3-8: DigiSTEM & Science Lab together"),
        ("subject_stream", None, None, None, None, None, None, "9to10:GVC|AI", "Grades 9-10: GVC/AI stream"),
        ("subject_stream", None, None, None, None, None, None, "11to12:BIO|CS|ECO", "Grades 11-12: BIO/CS/ECO stream"),
        ("subject_stream", None, None, None, None, None, None, "11to12:MATH|ACC|PSY", "Grades 11-12: MATH/ACC/PSY stream"),
        ("subject_stream", None, None, None, None, None, None, "11to12:BS|HIS", "Grades 11-12: BS/HIS stream"),
        ("subject_stream", None, None, None, None, None, None, "11to12:MATH|APPMATH|ENTRE", "Grades 11-12: MATH/APP.MATH/ENTRE stream"),
        ("period_range", None, None, None, None, None, None, "1-6", "Yoga/Kungfu only FN sessions (Periods 1-6)"),
        ("must_have_on_day", None, None, None, None, None, None, "9to12:PT:8,9", "PT for Grades 9-12 must be in periods 8,9"),
        ("must_have_on_day", None, None, None, None, "Friday", None, "9to12:PT", "Compulsory PT Friday for Grades 9-12"),
        ("must_have_on_day", None, None, None, None, None, None, "1to8:PT|YOGA|KUNGFU", "Grades 1-8 PT/YOGA/KUNGFU daily except Friday"),
        ("subject_gap", None, None, None, None, None, None, "SCI_LAB:1", "Between 2 science labs: at least 1 free period gap"),
        ("not_simultaneous", None, None, None, None, None, None, "DIGISTEM|AI", "DigiSTEM + AI cannot run simultaneously (Grades 9-10)"),
        ("not_simultaneous", None, None, None, None, None, None, "LIBRARY|RP", "Library + RP cannot run simultaneously"),
        ("max_classes_per_period", None, None, None, None, None, None, "PT:3", "PT max 3 classes simultaneously"),
    ]
    
    for rule_type, teacher_id, teacher2_id, class_id, subject_id, day, period, value, label in rules:
        c.execute("""
            INSERT INTO constraints (rule_type, teacher_id, teacher2_id, class_id, subject_id, day, period, value, label, enabled)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, (rule_type, teacher_id, teacher2_id, class_id, subject_id, day, period, value, label))
    
    for pt_code in ["T68", "T69", "T70", "T71"]:
        tid = t(pt_code)
        if tid:
            c.execute("INSERT INTO constraints (rule_type, teacher_id, day, period, label, enabled) VALUES ('unavailable', ?, 'Monday', 1, ?, 1)", (tid, f"{pt_code} unavailable Monday P1"))
            c.execute("INSERT INTO constraints (rule_type, teacher_id, day, period, label, enabled) VALUES ('unavailable', ?, 'Tuesday', 1, ?, 1)", (tid, f"{pt_code} unavailable Tuesday P1"))

    conn.commit()
    conn.close()

# Run auto seed on startup (no Flask context needed)
try:
    auto_seed_constraints()
except Exception:
    pass

@app.route('/')
def index():
    return render_template('index.html')

# ==========================================
# DASHBOARD & GENERATOR
# ==========================================
solver_running = False
solver_status = "Ready"
solver_thinking_log = []

@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        conn = get_db()
        c = conn.cursor()
        slots = c.execute("SELECT COUNT(*) FROM timetable").fetchone()[0]
        teachers = c.execute("SELECT COUNT(*) FROM teachers").fetchone()[0]
        classes = c.execute("SELECT COUNT(*) FROM classes").fetchone()[0]
        return jsonify({"success": True, "slots": slots, "teachers": teachers, "classes": classes})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

def auto_export_timetable(conn):
    try:
        rows = conn.execute('''
            SELECT (c.class_name || c.section) as class_name, t.day, t.period_no, s.subject_name, p.code as teacher_code
            FROM timetable t
            JOIN classes c ON t.class_id = c.class_id
            JOIN subjects s ON t.subject_id = s.subject_id
            JOIN teachers p ON t.teacher_id = p.teacher_id
            ORDER BY c.class_name, c.section, t.period_no, t.day
        ''').fetchall()
        if not rows: return
        
        tt_dict = {}
        for r in rows:
            c_name = r['class_name']
            if c_name not in tt_dict:
                tt_dict[c_name] = {p: {d: "FREE" for d in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]} for p in range(1, 10)}
            tt_dict[c_name][r['period_no']][r['day']] = f"{r['subject_name']} ({r['teacher_code']})"

        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for c_name, periods in tt_dict.items():
            ws = wb.create_sheet(title=c_name)
            ws.append(["Period"] + days)
            for p in range(1, 10):
                row = [f"Period {p}"] + [periods[p][d] for d in days]
                ws.append(row)
        
        out_path = os.path.join(base_dir, "Timetable_Latest.xlsx")
            
        if os.path.exists(out_path):
            try: os.remove(out_path)
            except: pass
        wb.save(out_path)
        
        # Create history copy with timestamp
        history_dir = os.path.join(base_dir, "Timetables")
        if not os.path.exists(history_dir):
            os.makedirs(history_dir)
        import datetime
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        history_path = os.path.join(history_dir, f"Timetable_{timestamp}.xlsx")
        import shutil
        shutil.copy(out_path, history_path)
        
        # Auto-open the file if requested
        if os.name == 'nt':
            os.startfile(out_path)
    except Exception as e:
        print("Auto export failed:", e)

@app.route('/api/generate', methods=['POST'])
def generate():
    global solver_running, solver_status
    if solver_running:
        return jsonify({"success": False, "error": "Solver is already running"})
        
    solver_running = True
    solver_status = "Running Advanced Constraints Solver..."
    
    def run_solver():
        global solver_running, solver_status
        try:
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            
            c.execute("SELECT * FROM teachers")
            all_teachers = [dict(r) for r in c.fetchall()]
            
            c.execute("SELECT * FROM classes")
            all_classes = [dict(r) for r in c.fetchall()]
            
            c.execute("SELECT * FROM subjects")
            all_subjects = [dict(r) for r in c.fetchall()]
            
            c.execute("SELECT * FROM class_allotments")
            allotments = [dict(r) for r in c.fetchall()]
            
            solver = scheduler_v2.TimetableSolverV2(
                all_teachers, all_classes, all_subjects, allotments, periods_per_day=9
            )
            
            # Load Constraints
            c.execute("SELECT * FROM constraints WHERE enabled=1")
            enabled_rules = c.fetchall()
            added = 0
            for rule in enabled_rules:
                # Ensure values handle numeric constraints correctly
                val = str(rule["value"]) if rule["value"] is not None else None
                cr = scheduler_v2.ConstraintRule(
                    rule_type=rule["rule_type"],
                    teacher_id=rule["teacher_id"],
                    teacher2_id=rule["teacher2_id"],
                    class_id=rule["class_id"],
                    subject_id=rule["subject_id"],
                    day=rule["day"],
                    period=rule["period"],
                    value=val
                )
                solver.add_constraint(cr)
                added += 1

            def update_status(msg):
                global solver_status, solver_thinking_log
                solver_status = msg
                solver_thinking_log.append(msg)

            # Take snapshot before running
            try:
                c2 = conn.cursor()
                c2.execute("DROP TABLE IF EXISTS timetable_snapshot")
                c2.execute("CREATE TABLE timetable_snapshot AS SELECT * FROM timetable")
                conn.commit()
            except Exception as e:
                print("Failed to snapshot:", e)

            c.execute("SELECT class_id, day, period_no, teacher_id, subject_id FROM timetable")
            existing_rows = c.fetchall()
            # Always perform a fresh solve instead of repair to avoid keeping stale data (e.g., deleted allotments)
            result = solver.solve(status_callback=update_status)
                
            if result is None:
                solver_status = "Error: No feasible timetable found with these constraints."
            else:
                c2 = conn.cursor()
                c2.execute("DELETE FROM timetable")
                count = 0
                for (class_id, day, period), items in result.items():
                    for (teacher_id, subject_id) in items:
                        c2.execute("""
                            INSERT INTO timetable (class_id, teacher_id, subject_id, day, period_no)
                            VALUES (?, ?, ?, ?, ?)
                        """, (class_id, teacher_id, subject_id, day, period))
                        count += 1
                conn.commit()
                auto_export_timetable(conn)
                violations = solver.get_violations(result)
                warns = f" ({len(violations)} warnings)" if violations else " (Perfect Match)"
                solver_status = f"Success: {count} slots generated!{warns}"
        except Exception as e:
            solver_status = f"Error: {str(e)}"
        finally:
            solver_running = False

    t = threading.Thread(target=run_solver)
    t.start()
    return jsonify({"success": True, "msg": "Started"})

@app.route('/api/generate_status', methods=['GET'])
def generate_status():
    global solver_running, solver_status
    return jsonify({"running": solver_running, "status": solver_status})


# ==========================================
# SUBJECTS API
# ==========================================
@app.route('/api/subjects', methods=['GET'])
def get_subjects():
    try:
        conn = get_db()
        rows = conn.execute("SELECT * FROM subjects ORDER BY subject_name").fetchall()
        return jsonify({"success": True, "data": [dict(r) for r in rows]})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/subjects', methods=['POST'])
def add_subject():
    data = request.json
    try:
        conn = get_db()
        conn.execute("INSERT INTO subjects (subject_name, priority_rank) VALUES (?, ?)", (data['name'], data['rank']))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/subjects/<int:sid>', methods=['DELETE'])
def delete_subject(sid):
    try:
        conn = get_db()
        conn.execute("DELETE FROM subjects WHERE subject_id=?", (sid,))
        conn.execute("DELETE FROM class_allotments WHERE subject_id=?", (sid,))
        conn.execute("DELETE FROM teacher_subject WHERE subject_id=?", (sid,))
        conn.execute("DELETE FROM constraints WHERE subject_id=?", (sid,))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/subjects/<int:sid>', methods=['PUT'])
def edit_subject(sid):
    data = request.json
    name = data.get('subject_name')
    rank = data.get('priority_rank')
    try:
        conn = get_db()
        conn.execute("UPDATE subjects SET subject_name=?, priority_rank=? WHERE subject_id=?", (name, rank, sid))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

# ==========================================
# TEACHERS API
# ==========================================
@app.route('/api/teachers', methods=['GET'])
def get_teachers():
    try:
        conn = get_db()
        rows = conn.execute("SELECT * FROM teachers ORDER BY code").fetchall()
        return jsonify({"success": True, "data": [dict(r) for r in rows]})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/teachers', methods=['POST'])
def add_teacher():
    data = request.json
    try:
        conn = get_db()
        conn.execute("INSERT INTO teachers (code, name, department, email) VALUES (?, ?, ?, ?)", 
                     (data.get('code',''), data['name'], data.get('department',''), data.get('email','')))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/teachers/<int:tid>', methods=['DELETE'])
def delete_teacher(tid):
    try:
        conn = get_db()
        conn.execute("DELETE FROM teachers WHERE teacher_id=?", (tid,))
        conn.execute("DELETE FROM class_allotments WHERE teacher_id=?", (tid,))
        conn.execute("DELETE FROM teacher_subject WHERE teacher_id=?", (tid,))
        conn.execute("DELETE FROM constraints WHERE teacher_id=? OR teacher2_id=?", (tid, tid))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e: return jsonify({"success": False, "error": str(e)})


# ==========================================
# TIMETABLE API
# ==========================================
@app.route('/api/timetable/snapshot', methods=['POST'])
def snapshot_timetable():
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("DROP TABLE IF EXISTS timetable_snapshot")
    c.execute("CREATE TABLE timetable_snapshot AS SELECT * FROM timetable")
    conn.commit()
    conn.close()
    return jsonify({"success": True})

@app.route('/api/timetable/revert', methods=['POST'])
def revert_timetable():
    conn = get_db_connection()
    c = conn.cursor()
    
    # Check if snapshot exists
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='timetable_snapshot'")
    if not c.fetchone():
        conn.close()
        return jsonify({"success": False, "error": "No snapshot exists"})
        
    c.execute("DELETE FROM timetable")
    c.execute("INSERT INTO timetable SELECT * FROM timetable_snapshot")
    conn.commit()
    conn.close()
    return jsonify({"success": True})

@app.route('/api/timetable', methods=['GET'])
def get_timetable():
    try:
        conn = get_db()
        c = conn.cursor()
        query = '''
            SELECT t.class_id, t.teacher_id, t.subject_id,
                   t.day, t.period_no, t.time_start,
                   s.subject_name, tr.code as teacher_code,
                   c.class_name, c.section
            FROM timetable t
            LEFT JOIN subjects s ON t.subject_id = s.subject_id
            LEFT JOIN teachers tr ON t.teacher_id = tr.teacher_id
            LEFT JOIN classes c ON t.class_id = c.class_id
            ORDER BY t.day, t.period_no
        '''
        rows = c.execute(query).fetchall()
        result = {}
        for row in rows:
            cls = f"{row['class_name']}{row['section']}"
            if cls not in result: result[cls] = []
            result[cls].append(dict(row))
        return jsonify({"success": True, "data": result})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/timetable/slot', methods=['PUT'])
def update_timetable_slot():
    """Edit a single timetable slot (teacher and/or subject)."""
    try:
        data = request.json
        class_id = data['class_id']
        day = data['day']
        period_no = data['period_no']
        new_teacher_id = data.get('teacher_id')
        new_subject_id = data.get('subject_id')
        
        conn = get_db()
        c = conn.cursor()
        
        # Check that the row exists
        existing = c.execute(
            "SELECT * FROM timetable WHERE class_id=? AND day=? AND period_no=?",
            (class_id, day, period_no)
        ).fetchone()
        
        if not existing:
            return jsonify({"success": False, "error": "Slot not found."})
        
        updates = []
        params = []
        if new_teacher_id is not None:
            updates.append("teacher_id=?")
            params.append(new_teacher_id)
        if new_subject_id is not None:
            updates.append("subject_id=?")
            params.append(new_subject_id)
        
        if not updates:
            return jsonify({"success": False, "error": "Nothing to update."})
        
        params.extend([class_id, day, period_no])
        c.execute(
            f"UPDATE timetable SET {', '.join(updates)} WHERE class_id=? AND day=? AND period_no=?",
            params
        )
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


# ==========================================
# CLASHES API
# ==========================================
@app.route('/api/clashes', methods=['GET'])
def get_clashes():
    try:
        conn = get_db()
        c = conn.cursor()
        errors = []
        c.execute('''
            SELECT tr.code, t1.day, t1.period_no, COUNT(*) as c 
            FROM timetable t1 
            JOIN teachers tr ON t1.teacher_id = tr.teacher_id 
            WHERE tr.code NOT IN ('T_DUMMY', 'T_PLACEHOLDER')
            GROUP BY t1.teacher_id, t1.day, t1.period_no 
            HAVING c > 1
        ''')
        for r in c.fetchall():
            errors.append({"type": "Teacher Double Booking", "msg": f"Teacher {r[0]} is assigned {r[3]} times on {r[1]} P{r[2]}"})
            
        c.execute('''
            SELECT cl.class_name, cl.section, t1.day, t1.period_no, COUNT(*) as c 
            FROM timetable t1 
            JOIN classes cl ON t1.class_id = cl.class_id 
            WHERE cl.class_name NOT IN ('11', '12')
            GROUP BY t1.class_id, t1.day, t1.period_no 
            HAVING c > 1
        ''')
        for r in c.fetchall():
            errors.append({"type": "Class Double Booking", "msg": f"Class {r[0]}{r[1]} has {r[4]} subjects running on {r[2]} P{r[3]}"})
            
        c.execute('''
            SELECT cl.class_name, cl.section, COUNT(*) as c 
            FROM timetable t1 
            JOIN classes cl ON t1.class_id = cl.class_id 
            GROUP BY t1.class_id 
            HAVING c < 45
        ''')
        for r in c.fetchall():
            errors.append({"type": "Missing Periods", "msg": f"Class {r[0]}{r[1]} only has {r[2]} periods scheduled (needs 45)"})
            
        return jsonify({"success": True, "errors": errors})
    except Exception as e: return jsonify({"success": False, "error": str(e)})


# ==========================================
# CONSTRAINTS API
# ==========================================
@app.route('/api/constraints', methods=['GET'])
def get_constraints():
    try:
        conn = get_db()
        rows = conn.execute("SELECT * FROM constraints ORDER BY constraint_id").fetchall()
        return jsonify({"success": True, "data": [dict(r) for r in rows]})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/constraints/<int:cid>', methods=['PUT'])
def toggle_constraint(cid):
    try:
        data = request.json
        enabled = 1 if data.get('enabled') else 0
        conn = get_db()
        conn.execute("UPDATE constraints SET enabled=? WHERE constraint_id=?", (enabled, cid))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})




# ==========================================
# DEEPSEEK AI API
# ==========================================

@app.route('/api/load_excel', methods=['POST'])
def load_excel():
    try:
        import tkinter as tk
        from tkinter import filedialog
        
        # Hide main tkinter window
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        
        file_path = filedialog.askopenfilename(
            title="Select Timetable Excel File",
            initialdir=os.path.join(base_dir, "Timetables"),
            filetypes=[("Excel files", "*.xlsx")]
        )
        root.destroy()
        
        if not file_path:
            return jsonify({"success": False, "error": "No file selected."})
            
        # Parse the Excel file and update DB
        import openpyxl
        wb = openpyxl.load_workbook(file_path, data_only=True)
        conn = get_db()
        c = conn.cursor()
        
        # Get mapping of classes
        c.execute("SELECT class_id, class_name, section FROM classes")
        class_map = {f"{r['class_name']}{r['section']}": r['class_id'] for r in c.fetchall()}
        
        # Get mapping of teachers by code
        c.execute("SELECT teacher_id, code FROM teachers")
        teacher_map = {r['code']: r['teacher_id'] for r in c.fetchall()}
        
        # Get mapping of subjects by name
        c.execute("SELECT subject_id, subject_name FROM subjects")
        subject_map = {r['subject_name'].upper(): r['subject_id'] for r in c.fetchall()}
        
        def get_or_create_subj(name):
            uname = name.upper()
            if uname in subject_map: return subject_map[uname]
            c.execute("INSERT INTO subjects (subject_name) VALUES (?)", (name,))
            sid = c.lastrowid
            subject_map[uname] = sid
            return sid
            
        c.execute("DELETE FROM timetable")
        
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        
        for sheet_name in wb.sheetnames:
            if sheet_name not in class_map: continue
            cid = class_map[sheet_name]
            ws = wb[sheet_name]
            
            # Read rows
            # row 1 is headers: ["Period", "Monday", ...]
            for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                if r_idx == 0: continue # Skip header
                if not row or not row[0] or "Period" not in str(row[0]): continue
                
                # Parse period number
                import re
                m = re.search(r'\d+', str(row[0]))
                if not m: continue
                period_no = int(m.group())
                
                for c_idx, day in enumerate(days):
                    cell_val = row[c_idx + 1] if len(row) > c_idx + 1 else None
                    if not cell_val or cell_val == "FREE": continue
                    
                    # Parse "Subject (T_CODE)"
                    # e.g., "English (T6_1)"
                    m2 = re.match(r'(.+?)\s*\((.+?)\)', str(cell_val))
                    if m2:
                        subj_name = m2.group(1).strip()
                        t_code = m2.group(2).strip()
                        sid = get_or_create_subj(subj_name)
                        tid = teacher_map.get(t_code)
                        if tid:
                            c.execute("INSERT INTO timetable (class_id, teacher_id, subject_id, day, period_no) VALUES (?, ?, ?, ?, ?)",
                                      (cid, tid, sid, day, period_no))
        
        conn.commit()
        return jsonify({"success": True, "message": f"Successfully loaded {os.path.basename(file_path)}!"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})



def call_deepseek(system_prompt, user_prompt):
    if not DEEPSEEK_API_KEY:
        raise Exception("DEEPSEEK_API_KEY is missing.")
    url = "https://api.deepseek.com/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}"
    }
    data = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": 0.1
    }
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(req) as response:
            resp_data = json.loads(response.read().decode("utf-8"))
            return resp_data["choices"][0]["message"]["content"]
    except Exception as e:
        return f"Error calling API: {str(e)}"

def call_deepseek_stream(system_prompt, user_prompt):
    if not DEEPSEEK_API_KEY:
        yield "DeepSeek API key is missing. Ensure you've set it up correctly in app.py to use this feature."
        return
        
    url = "https://api.deepseek.com/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}"
    }
    data = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "stream": True,
        "thinking": {"type": "enabled"}
    }
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(req) as response:
            for line in response:
                if line:
                    decoded = line.decode('utf-8').strip()
                    if decoded.startswith("data: "):
                        content = decoded[6:]
                        if content == "[DONE]":
                            break
                        try:
                            chunk = json.loads(content)
                            delta = chunk["choices"][0]["delta"]
                            
                            # Stream reasoning content if available (chain of thought)
                            reasoning = delta.get("reasoning_content", "")
                            if reasoning:
                                yield f"<span style='color:#a78bfa; opacity:0.8;'>{reasoning}</span>"
                                
                            # Stream actual answer
                            answer = delta.get("content", "")
                            if answer:
                                yield answer
                        except Exception as e:
                            pass
    except Exception as e:
        yield f"<br><span style='color:red'>Error calling API: {str(e)}</span>"

def call_gemini(system_prompt, user_prompt):
    if not GEMINI_API_KEY:
        raise Exception("GEMINI_API_KEY is missing. Please set it at the top of app.py.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    headers = {"Content-Type": "application/json"}
    data = {
        "system_instruction": {
            "parts": [{"text": system_prompt}]
        },
        "contents": [
            {"parts": [{"text": user_prompt}]}
        ],
        "generationConfig": {
            "temperature": 0.1
        }
    }
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"), headers=headers)
    with urllib.request.urlopen(req) as response:
        resp_data = json.loads(response.read().decode("utf-8"))
        return resp_data["candidates"][0]["content"]["parts"][0]["text"]

@app.route('/api/ai/parse_constraint', methods=['POST'])
def ai_parse_constraint():
    if not AI_ENABLED: return jsonify({"success": False, "error": "AI is disabled."})
    text = request.json.get("text", "")
    if not text: return jsonify({"success": False, "error": "No text provided."})

    system_prompt = (
        "You are an AI that translates natural language into JSON constraints for a school timetable. "
        "Explain your reasoning first, format it nicely in HTML without markdown. "
        "IMPORTANT: At the end of your response, output a structured JSON array of proposed database constraints to satisfy the user's request, wrapped in <json> and </json> tags. "
        "Rule Types: 'unavailable', 'max_per_day', 'max_consecutive', 'must_teach', 'cannot_teach', 'must_have_on_day', 'period_range', 'subject_gap', 'not_simultaneous', 'max_classes_per_period'. "
        "Example format: <json>[{\"rule_type\": \"unavailable\", \"teacher_code\": \"T6\", \"day\": \"Monday\", \"period\": 1, \"description\": \"AI Fix: Prevent T6 double booking Mon P1\"}]</json>\n"
        "CRITICAL: You MUST include a highly detailed, human-readable 'description' field for EVERY rule you propose so the user knows exactly what the rule does. "
        "If no constraints can be automatically applied, output <json>[]</json>."
    )
    
    # Inject database context
    try:
        conn = get_db()
        c = conn.cursor()
        t_list = ", ".join([r['code'] for r in c.execute("SELECT code FROM teachers WHERE code LIKE 'T%'").fetchall()])
        system_prompt += f"\n\nValid Teacher Codes (DO NOT invent others): {t_list}"
    except: pass
    
    try:
        return Response(stream_with_context(call_deepseek_stream(system_prompt, text)), content_type='text/plain')
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

@app.route('/api/ai/commit_constraints', methods=['POST'])
def commit_constraints_api():
    rules = request.json.get('rules', [])
    if not rules:
        return jsonify({'success': False, 'error': 'No rules provided'})
    
    try:
        conn = get_db()
        c = conn.cursor()
        for r in rules:
            tid = None
            if r.get("teacher_id"):
                t = c.execute("SELECT teacher_id FROM teachers WHERE code=?", (r.get("teacher_id"),)).fetchone()
                if t: tid = t[0]
                
            c.execute("""
                INSERT INTO constraints (rule_type, teacher_id, teacher2_id, class_id, subject_id, day, period, value, label, enabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """, (r.get('rule_type'), tid, r.get('teacher2_id'), r.get('class_id'), 
                  r.get('subject_id'), r.get('day'), r.get('period'), r.get('value'), r.get('description')))
        conn.commit()
        
        return jsonify({'success': True, 'message': 'Successfully applied constraints. Please click Generate Timetable.'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

def run_solver_thread():
    global solver_running, solver_status, solver_thinking_log
    solver_running = True
    solver_status = "Running Advanced Constraints Solver..."
    solver_thinking_log = []
    
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        
        c.execute("SELECT * FROM teachers")
        all_teachers = [dict(r) for r in c.fetchall()]
        
        c.execute("SELECT * FROM classes")
        all_classes = [dict(r) for r in c.fetchall()]
        
        c.execute("SELECT * FROM subjects")
        all_subjects = [dict(r) for r in c.fetchall()]
        
        c.execute("SELECT * FROM class_allotments")
        allotments = [dict(r) for r in c.fetchall()]
        
        solver = scheduler_v2.TimetableSolverV2(
            all_teachers, all_classes, all_subjects, allotments, periods_per_day=9
        )
        
        c.execute("SELECT * FROM constraints WHERE enabled=1")
        enabled_rules = c.fetchall()
        for rule in enabled_rules:
            val = str(rule["value"]) if rule["value"] is not None else None
            cr = scheduler_v2.ConstraintRule(
                rule_type=rule["rule_type"],
                teacher_id=rule["teacher_id"],
                teacher2_id=rule["teacher2_id"],
                class_id=rule["class_id"],
                subject_id=rule["subject_id"],
                day=rule["day"],
                period=rule["period"],
                value=val
            )
            solver.add_constraint(cr)

        def update_status(msg):
            global solver_status, solver_thinking_log
            solver_status = msg
            solver_thinking_log.append(msg)

        result = solver.solve(status_callback=update_status)
            
        if result is None:
            solver_status = "Error: No feasible timetable found with these constraints."
        else:
            c2 = conn.cursor()
            c2.execute("DELETE FROM timetable")
            for (class_id, day, period), items in result.items():
                for (teacher_id, subject_id) in items:
                    c2.execute("""
                        INSERT INTO timetable (class_id, teacher_id, subject_id, day, period_no)
                        VALUES (?, ?, ?, ?, ?)
                    """, (class_id, teacher_id, subject_id, day, period))
            conn.commit()
            auto_export_timetable(conn)
            violations = solver.get_violations(result)
            warns = f" ({len(violations)} warnings)" if violations else " (Perfect Match)"
            solver_status = f"Completed successfully{warns}. Timetable generated and exported."
    except Exception as e:
        solver_status = f"Solver crashed: {str(e)}"
    finally:
        solver_running = False

@app.route('/api/ai/analyze', methods=['POST'])
def ai_analyze_clash():
    if not AI_ENABLED: return jsonify({"success": False, "error": "AI is disabled."})
    
    text = request.json.get("text", "")
    system_prompt = (
        "You are a Timetable Scheduling Expert. The user will provide a list of constraint violations or errors from a backtracking solver. "
        "Analyze the root cause and provide 2-3 short, actionable tips to fix the timetable. Format the response nicely in HTML, without markdown.\n\n"
        "IMPORTANT: At the end of your response, output a structured JSON array of proposed database constraints to fix the issue, wrapped in <json> and </json> tags. "
        "Example format: <json>[{\"rule_type\": \"unavailable\", \"teacher_code\": \"T6\", \"day\": \"Monday\", \"period\": 1, \"description\": \"AI Fix: Prevent T6 double booking Mon P1\"}]</json>\n"
        "Valid rule_types: 'unavailable', 'max_per_day', 'max_consecutive', 'must_teach', 'cannot_teach'. "
        "CRITICAL: You can ONLY create Teacher availability rules (e.g. max 7 periods a day, unavailable on Monday). You CANNOT create rules for block periods or subject mappings. If the user asks for rules you cannot create (like 'only block of sci lab'), politely explain in your HTML response that the AI tab only supports Teacher constraints, but their advanced structural constraints are already hardcoded in the solver engine."
        "If no constraints can be automatically applied, output <json>[]</json>."
    )
    
    # Inject database context
    try:
        conn = get_db()
        c = conn.cursor()
        t_list = ", ".join([r['code'] for r in c.execute("SELECT code FROM teachers WHERE code LIKE 'T%'").fetchall()])
        system_prompt += f"\n\nValid Teacher Codes (DO NOT invent others): {t_list}"
    except: pass
    
    try:
        return Response(stream_with_context(call_deepseek_stream(system_prompt, f"Solver Status/Errors: {text}")), content_type='text/plain')
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

@app.route('/api/constraints/batch', methods=['POST'])
def add_constraints_batch():
    """Accepts an array of constraints from the AI and inserts them."""
    try:
        data = request.json
        constraints = data.get("constraints", [])
        if not constraints:
            return jsonify({"success": False, "error": "No constraints provided."})
            
        conn = get_db()
        c = conn.cursor()
        
        added_count = 0
        for rule in constraints:
            tid = None
            if rule.get("teacher_code"):
                t_row = c.execute("SELECT teacher_id FROM teachers WHERE code=?", (rule.get("teacher_code"),)).fetchone()
                if t_row:
                    tid = t_row["teacher_id"]
                else:
                    continue # Skip if teacher code is invalid
                    
            c.execute("""
                INSERT INTO constraints (rule_type, teacher_id, day, period, value, label, enabled)
                VALUES (?, ?, ?, ?, ?, ?, 1)
            """, (rule.get("rule_type"), tid, rule.get("day"), rule.get("period"), rule.get("value"), rule.get("label", "AI Generated Fix")))
            added_count += 1
            
        conn.commit()
        return jsonify({"success": True, "added": added_count})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

# ==========================================
# AI TOGGLE API
# ==========================================
@app.route('/api/ai/status', methods=['GET'])
def ai_status():
    return jsonify({"success": True, "enabled": AI_ENABLED, "key_set": bool(DEEPSEEK_API_KEY)})

@app.route('/api/ai/toggle', methods=['POST'])
def ai_toggle():
    global AI_ENABLED
    data = request.json
    AI_ENABLED = bool(data.get('enabled', False))
    return jsonify({"success": True, "enabled": AI_ENABLED})

@app.route('/api/ai/thinking', methods=['GET'])
def ai_thinking():
    """Return the solver's thinking log for display in the AI tab."""
    global solver_thinking_log, solver_running
    return jsonify({
        "success": True,
        "log": solver_thinking_log[-200:],  # last 200 entries
        "running": solver_running
    })

# ==========================================
# TEACHER TIMETABLE API
# ==========================================
@app.route('/api/teacher_timetable/<int:tid>', methods=['GET'])
def get_teacher_timetable(tid):
    try:
        conn = get_db()
        rows = conn.execute('''
            SELECT t.day, t.period_no, s.subject_name, (c.class_name || c.section) as class_label
            FROM timetable t
            JOIN subjects s ON t.subject_id = s.subject_id
            JOIN classes c ON t.class_id = c.class_id
            WHERE t.teacher_id = ?
            ORDER BY t.day, t.period_no
        ''', (tid,)).fetchall()
        teacher = conn.execute("SELECT name, code FROM teachers WHERE teacher_id=?", (tid,)).fetchone()
        return jsonify({
            "success": True,
            "data": [dict(r) for r in rows],
            "teacher_name": teacher['name'] if teacher else '',
            "teacher_code": teacher['code'] if teacher else ''
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

# ==========================================
# SMART SUBSTITUTION API
# ==========================================
@app.route('/api/smart_substitute', methods=['POST'])
def smart_substitute():
    try:
        data = request.json
        absent_id = int(data['absent_id'])
        date_str = data['date']
        day_of_week = dt_parse.strptime(date_str, '%Y-%m-%d').strftime('%A')
        conn = get_db()
        absent_schedule = conn.execute('''
            SELECT t.period_no, s.subject_name, (c.class_name || c.section) as class_label,
                   c.class_id, s.subject_id, c.class_name as grade
            FROM timetable t
            JOIN subjects s ON t.subject_id = s.subject_id
            JOIN classes c ON t.class_id = c.class_id
            WHERE t.teacher_id = ? AND t.day = ?
            ORDER BY t.period_no
        ''', (absent_id, day_of_week)).fetchall()
        if not absent_schedule:
            return jsonify({"success": True, "day": day_of_week, "absent_schedule": [], "recommendations": []})
        all_teachers = conn.execute(
            "SELECT teacher_id, name, code, department FROM teachers WHERE teacher_id != ?", (absent_id,)
        ).fetchall()
        busy_map = {}
        for row in conn.execute("SELECT teacher_id, period_no FROM timetable WHERE day=?", (day_of_week,)).fetchall():
            busy_map.setdefault(row['teacher_id'], set()).add(row['period_no'])
        recommendations = []
        for slot in absent_schedule:
            period = slot['period_no']
            class_id = slot['class_id']
            subject_id = slot['subject_id']
            grade = slot['grade']
            grade_num = int(grade) if grade.isdigit() else 12
            if grade_num <= 5: level = 'primary'
            elif grade_num <= 8: level = 'middle'
            else: level = 'senior'
            candidates = []
            for teacher in all_teachers:
                tid = teacher['teacher_id']
                if period in busy_map.get(tid, set()):
                    continue
                score = 0
                reasons = []
                sc = conn.execute("SELECT 1 FROM timetable WHERE teacher_id=? AND class_id=? LIMIT 1", (tid, class_id)).fetchone()
                if sc:
                    score += 40
                    reasons.append('Same Class')
                sg = conn.execute("SELECT 1 FROM timetable t JOIN classes c ON t.class_id=c.class_id WHERE t.teacher_id=? AND c.class_name=? LIMIT 1", (tid, grade)).fetchone()
                if sg and not sc:
                    score += 30
                    reasons.append('Same Grade')
                ss = conn.execute("SELECT 1 FROM teacher_subject WHERE teacher_id=? AND subject_id=? LIMIT 1", (tid, subject_id)).fetchone()
                if ss:
                    score += 20
                    reasons.append('Same Subject')
                tg = conn.execute("SELECT DISTINCT c.class_name FROM timetable t JOIN classes c ON t.class_id=c.class_id WHERE t.teacher_id=?", (tid,)).fetchall()
                for g_row in tg:
                    g = int(g_row[0]) if g_row[0].isdigit() else 12
                    if (level=='primary' and g<=5) or (level=='middle' and 5<g<=8) or (level=='senior' and g>8):
                        score += 10
                        reasons.append('Same Level')
                        break
                t_sched = conn.execute('''
                    SELECT t.period_no, s.subject_name, (c.class_name || c.section) as class_label
                    FROM timetable t JOIN subjects s ON t.subject_id=s.subject_id JOIN classes c ON t.class_id=c.class_id
                    WHERE t.teacher_id=? AND t.day=? ORDER BY t.period_no
                ''', (tid, day_of_week)).fetchall()
                candidates.append({
                    'teacher_id': tid, 'name': teacher['name'], 'code': teacher['code'],
                    'score': score, 'reasons': reasons, 'day_schedule': [dict(s) for s in t_sched]
                })
            candidates.sort(key=lambda x: x['score'], reverse=True)
            recommendations.append({
                'period': period, 'subject': slot['subject_name'],
                'class_label': slot['class_label'], 'candidates': candidates[:5]
            })
        return jsonify({
            "success": True, "day": day_of_week,
            "absent_schedule": [dict(s) for s in absent_schedule],
            "recommendations": recommendations
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

# ==========================================
# SUBSTITUTIONS API
# ==========================================
@app.route('/api/substitutions', methods=['GET'])
def get_substitutions():
    try:
        conn = get_db()
        query = '''
            SELECT s.sub_id, s.date, 
                   COALESCE(NULLIF(ta.name, ''), ta.code) as absent_teacher, 
                   COALESCE(NULLIF(ts.name, ''), ts.code) as sub_teacher, 
                   s.reason, s.status
            FROM substitutions s
            LEFT JOIN teachers ta ON s.absent_teacher_id = ta.teacher_id
            LEFT JOIN teachers ts ON s.substitute_teacher_id = ts.teacher_id
            ORDER BY s.date DESC
        '''
        rows = conn.execute(query).fetchall()
        return jsonify({"success": True, "data": [dict(r) for r in rows]})
    except Exception as e: return jsonify({"success": False, "error": str(e)})

@app.route('/api/substitutions', methods=['POST'])
def add_substitution():
    data = request.json
    try:
        absent_id = data.get('absent_id')
        sub_id = data.get('sub_id')
        date_str = data.get('date')
        inform = data.get('inform_teacher', False)
        teacher_email = data.get('teacher_email', '')
        period_no = data.get('period', 'N/A')

        conn = get_db()
        c = conn.cursor()
        c.execute("""
            INSERT INTO substitutions (date, absent_teacher_id, substitute_teacher_id, reason, status)
            VALUES (?, ?, ?, ?, ?)
        """, (date_str, absent_id, sub_id, 'Web Input', 'Assigned'))
        conn.commit()
        
        # Send Email Logic
        if inform and teacher_email:
            # Fetch names for the email
            t1 = c.execute("SELECT name FROM teachers WHERE teacher_id=?", (absent_id,)).fetchone()
            t2 = c.execute("SELECT name FROM teachers WHERE teacher_id=?", (sub_id,)).fetchone()
            absent_name = t1[0] if t1 else "Unknown"
            sub_name = t2[0] if t2 else "Unknown"
            
            html_body = f"""
            <html><body>
                <h2 style='color:#2c3e50;'>Substitution Assignment</h2>
                <p>Hello {sub_name},</p>
                <p>You have been assigned as a substitute for <strong>{absent_name}</strong>.</p>
                <ul>
                    <li><strong>Date:</strong> {date_str}</li>
                    <li><strong>Period:</strong> {period_no}</li>
                </ul>
                <p>Please ensure you report to the respective class on time.</p>
                <br><p>Regards,<br>NPS Timetable System</p>
            </body></html>
            """
            
            msg = MIMEMultipart("alternative")
            msg["Subject"] = f"Substitution Alert: Period {period_no}"
            msg["From"] = GMAIL_SENDER
            msg["To"] = teacher_email
            msg.attach(MIMEText(html_body, "html"))
            
            try:
                with smtplib.SMTP("smtp.gmail.com", 587) as server:
                    server.starttls()
                    server.login(GMAIL_SENDER, GMAIL_APP_PASS)
                    server.sendmail(GMAIL_SENDER, teacher_email, msg.as_string())
            except Exception as email_e:
                print("Email failed:", email_e)
                # We still return success but notify that email failed
                pass

        return jsonify({"success": True})
    except Exception as e: 
        return jsonify({"success": False, "error": str(e)})

# ==========================================
# EXPORT API ENDPOINTS
# ==========================================
@app.route('/api/export/timetable', methods=['POST'])
def export_timetable():
    try:
        data = request.json
        fmt = data.get('format', 'excel')
        class_name = data.get('class_name', 'ALL')
        
        conn = get_db()
        if class_name == 'ALL':
            rows = conn.execute('''
                SELECT (c.class_name || c.section) as class_name, t.day, t.period_no, s.subject_name, p.code as teacher_code
                FROM timetable t
                JOIN classes c ON t.class_id = c.class_id
                JOIN subjects s ON t.subject_id = s.subject_id
                JOIN teachers p ON t.teacher_id = p.teacher_id
                ORDER BY c.class_name, c.section, t.period_no, t.day
            ''').fetchall()
        else:
            rows = conn.execute('''
                SELECT (c.class_name || c.section) as class_name, t.day, t.period_no, s.subject_name, p.code as teacher_code
                FROM timetable t
                JOIN classes c ON t.class_id = c.class_id
                JOIN subjects s ON t.subject_id = s.subject_id
                JOIN teachers p ON t.teacher_id = p.teacher_id
                WHERE (c.class_name || c.section) = ?
                ORDER BY t.period_no, t.day
            ''', (class_name,)).fetchall()
            
        if not rows:
            return jsonify({"success": False, "error": "No timetable data found."})

        tt_dict = {}
        for r in rows:
            c_name = r['class_name']
            if c_name not in tt_dict:
                tt_dict[c_name] = {p: {d: "FREE" for d in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]} for p in range(1, 10)}
            tt_dict[c_name][r['period_no']][r['day']] = f"{r['subject_name']} ({r['teacher_code']})"

        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        
        if fmt == 'excel':
            wb = openpyxl.Workbook()
            wb.remove(wb.active)
            for c_name, periods in tt_dict.items():
                ws = wb.create_sheet(title=c_name)
                ws.append(["Period"] + days)
                for p in range(1, 10):
                    row = [f"Period {p}"] + [periods[p][d] for d in days]
                    ws.append(row)
            
            filename = f"Timetable_ALL.xlsx" if class_name == 'ALL' else f"Timetable_{class_name}.xlsx"
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
            wb.save(tmp.name)
            tmp.close()
            return send_file(tmp.name, as_attachment=True, download_name=filename,
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            
        elif fmt == 'pdf':
            pdf = FPDF()
            for c_name, periods in tt_dict.items():
                pdf.add_page()
                pdf.set_font("helvetica", "B", 16)
                pdf.cell(0, 10, f"Class {c_name} - Timetable", ln=True, align='C')
                pdf.ln(5)
                
                pdf.set_font("helvetica", "B", 10)
                col_w = 27
                pdf.cell(20, 10, "Period", border=1)
                for d in days:
                    pdf.cell(col_w, 10, d, border=1)
                pdf.ln()
                
                pdf.set_font("helvetica", "", 8)
                for p in range(1, 10):
                    pdf.cell(20, 10, f"P {p}", border=1)
                    for d in days:
                        txt = periods[p][d][:15]
                        pdf.cell(col_w, 10, txt, border=1)
                    pdf.ln()
                    
            filename = f"Timetable_ALL.pdf" if class_name == 'ALL' else f"Timetable_{class_name}.pdf"
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.pdf')
            pdf.output(tmp.name)
            tmp.close()
            return send_file(tmp.name, as_attachment=True, download_name=filename,
                             mimetype='application/pdf')
        
        else:
            return jsonify({"success": False, "error": "Invalid format"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})

@app.route('/api/export/substitutions', methods=['POST'])
def export_substitutions():
    try:
        data = request.json
        fmt = data.get('format', 'excel')
        date_val = data.get('date')
        
        if not date_val:
            return jsonify({"success": False, "error": "Date is required."})
        
        conn = get_db()
        rows = conn.execute('''
            SELECT s.date, 
                   t1.name as absent_teacher, 
                   t2.name as sub_teacher,
                   s.reason,
                   s.status
            FROM substitutions s
            JOIN teachers t1 ON s.absent_teacher_id = t1.teacher_id
            LEFT JOIN teachers t2 ON s.substitute_teacher_id = t2.teacher_id
            WHERE s.date = ?
            ORDER BY s.sub_id
        ''', (date_val,)).fetchall()
        
        if not rows:
            return jsonify({"success": False, "error": "No substitutions found for this date."})

        if fmt == 'excel':
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = f"Subs_{date_val}"
            ws.append(["Date", "Absent Teacher", "Substitute Teacher", "Reason", "Status"])
            for r in rows:
                ws.append([r['date'], r['absent_teacher'], r['sub_teacher'] or 'Pending', r['reason'] or '', r['status']])
            
            filename = f"Substitutions_{date_val}.xlsx"
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
            wb.save(tmp.name)
            tmp.close()
            return send_file(tmp.name, as_attachment=True, download_name=filename,
                             mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            
        elif fmt == 'pdf':
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("helvetica", "B", 16)
            pdf.cell(0, 10, f"Substitutions for {date_val}", ln=True, align='C')
            pdf.ln(5)
            
            pdf.set_font("helvetica", "B", 10)
            pdf.cell(50, 10, "Absent Teacher", border=1)
            pdf.cell(50, 10, "Substitute Teacher", border=1)
            pdf.cell(50, 10, "Reason", border=1)
            pdf.cell(30, 10, "Status", border=1)
            pdf.ln()
            
            pdf.set_font("helvetica", "", 10)
            for r in rows:
                pdf.cell(50, 10, str(r['absent_teacher']), border=1)
                pdf.cell(50, 10, str(r['sub_teacher'] or 'Pending'), border=1)
                pdf.cell(50, 10, str(r['reason'] or ''), border=1)
                pdf.cell(30, 10, str(r['status']), border=1)
                pdf.ln()
                
            filename = f"Substitutions_{date_val}.pdf"
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.pdf')
            pdf.output(tmp.name)
            tmp.close()
            return send_file(tmp.name, as_attachment=True, download_name=filename,
                             mimetype='application/pdf')
        
        return jsonify({"success": False, "error": "Invalid format."})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


if __name__ == '__main__':
    def open_browser():
        webbrowser.open('http://127.0.0.1:5001')
    threading.Timer(1.5, open_browser).start()
    app.run(debug=True, port=5001, use_reloader=False)
