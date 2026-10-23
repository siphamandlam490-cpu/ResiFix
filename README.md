# ResiFix — Student Residence Maintenance Management System

**ResiFix** is a full-stack, mobile-first web application designed primarily for **student residents** in university accommodation to effortlessly log, track, and manage room maintenance requests. The platform bridges the gap between student residents and the campus maintenance team by providing real-time status updates, background phone alerts, and an in-page live camera module built to streamline repair workflows.

---

## 🎯 Target Audience & Workflows

1. **Student Residents (Primary Users):**
   * Submit maintenance issues directly from mobile phones or laptops.
   * Attach clear proof of damage using an in-page live camera or device gallery.
   * Receive real-time push notifications on their phones when repair progress updates.
   * Manage personal repair ticket history and clean up resolved reports.

2. **Maintenance Staff & Campus Admins:**
   * View, filter, and prioritize repair tickets across university residence buildings.
   * Inspect detailed ticket descriptions, location tags, and uploaded photo evidence.
   * Update repair status (*Pending*, *In Progress*, *Fixed*) with instant automated push alerts dispatched to students.
   * Access a complete registered user directory (`/maintenance/users`) to monitor account activity and student submissions.

---

## 🌟 Key Technical Features

* **In-Page WebRTC Camera Capture:** Uses `navigator.mediaDevices.getUserMedia` to allow students to snap pictures directly inside the dashboard without leaving the browser tab or losing form data.
* **Web Push & Service Worker Engine:** Powered by `pywebpush`, `py-vapid`, and a custom background Service Worker (`sw.js`) to deliver phone notification alerts even when the browser is closed.
* **Interactive Device Toggle:** Allows students to explicitly subscribe or unsubscribe individual mobile devices/browsers from background alerts.
* **Persistent Authentication:** Session lifetime management keeping users safely logged in for up to 30 days across mobile browser restarts.
* **Responsive Visual Identity:** Theme styled with a Navy & Emerald Green color palette and high-scannability status metrics.

---

## 📂 Project Architecture & File Structure

Based on the official workspace structure:

```text
CampusFix/
│
├── app.py                         # Primary Flask backend (Routes, Authentication, Web Push API)
├── campusfix.db                    # Relational SQLite database (Users, Reports, Subscriptions)
├── setup_db.py                    # Database initialisation script & schema builder
├── vapid_keys.json                # Secure VAPID keypair for Web Push Protocol authentication
├── requirements.txt               # Production Python package dependencies
├── Procfile                       # Production entrypoint for Gunicorn server deployment
├── .gitignore                     # Git tracking exclusions (Virtual env, secret keys)
├── MOBILE_SETUP.txt               # Developer guide for mobile tunnel testing & local HTTPS
│
├── static/
│   ├── css/
│   │   └── style.css              # Custom styling (Navy & Emerald Green palette)
│   ├── images/
│   │   └── logo.jpg               # ResiFix brand assets
│   ├── uploads/                   # Local media directory for student maintenance photos
│   └── sw.js                      # Service Worker script for offline push notifications
│
└── templates/
    ├── login.html                 # Unified user login portal
    ├── register.html              # Student & Maintenance registration interface
    ├── student_dashboard.html     # Primary Student Resident workspace & ticket logger
    ├── maintenance_dashboard.html# Maintenance Team control center & ticket filters
    ├── maintenance_report_detail.html # Comprehensive ticket inspection view
    └── maintenance_users.html     # Administrative directory listing registered accounts