<div align="center">
  <img src="https://img.icons8.com/color/96/000000/calendar--v1.png" alt="Timetable Logo" width="80" height="80">
  <h1>CS Timetable Application</h1>
  <p>An enterprise-grade, constraint-satisfaction based automated scheduling system for educational institutions.</p>

  [![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org)
  [![OR-Tools](https://img.shields.io/badge/OR--Tools-Constraint_Solver-ff69b4.svg)](https://developers.google.com/optimization)
</div>

<br>

## 🚀 Overview

The **CS Timetable Application** is a powerful standalone Windows application designed to algorithmically generate flawless school timetables. Powered by Google's **OR-Tools Constraint Programming solver**, it mathematically guarantees perfectly balanced schedules while satisfying highly complex, rigid rulesets that would take humans weeks to resolve manually.

### ✨ Key Features

- **Algorithmic Perfection**: Uses Constraint Programming (CP-SAT) to ensure zero conflicts and zero overlaps.
- **Strict Constraint Enforcement**:
  - Max 2 periods per day for any subject (Max 3 in designated worst-case scenarios).
  - No continuous periods for the same subject unless explicitly designated as a double block.
  - Enforced period capping (e.g., Saturday is exclusively for Core Subjects, maximum of 6 periods).
  - Perfect teacher load-balancing (Max 7 periods/day per teacher).
- **Curriculum Accuracy**: Flawlessly models specialized streams (e.g., removing Economics from 10th Grade, enforcing pure Physics/Chemistry/Biology for 12B Science streams).
- **Database Driven**: Uses a robust embedded SQLite architecture (`school.db`) to persist configurations and constraints.
- **Ultra-Lean Standalone Binary**: The entire application, including the ML constraint solvers and local database, is bundled into a single `<45MB` portable executable (`cstimetableapp.exe`) for instantaneous deployment.

---

## 📥 Installation & Usage

Because the application has been packed into a highly compressed, standalone executable, no installation or python environment is required!

1. Download the `CSTimetableApp_Final.zip` from this repository.
2. Extract the ZIP file to any folder on your Windows machine.
3. Double-click `cstimetableapp.exe` to launch the application!
4. The system will automatically spin up the embedded Flask server and open the dashboard in your default browser.

> **Note:** The SQLite database (`school.db`) must remain in the same directory as the executable to load the pre-seeded constraints.

---

<div align="center">
  <i>Developed to bring algorithmic intelligence to complex scheduling logistics.</i>
</div>
