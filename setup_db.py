import sqlite3

DATABASE = "campusfix.db"


def create_database():

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    # --------------------------------------------------
    # USERS TABLE
    # --------------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK(role IN ('Student', 'Maintenance')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # --------------------------------------------------
    # REPORTS TABLE
    # --------------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reports (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT,

            student_id INTEGER NOT NULL,

            building_number TEXT NOT NULL,

            room_number TEXT NOT NULL,

            category TEXT NOT NULL,

            urgency TEXT NOT NULL
                CHECK(
                    urgency IN (
                        'Low',
                        'Medium',
                        'High',
                        'Emergency'
                    )
                ),

            description TEXT NOT NULL,

            image_url TEXT,

            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK(
                    status IN (
                        'Pending',
                        'In Progress',
                        'Fixed'
                    )
                ),

            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (student_id)
                REFERENCES users(user_id)
        )
    """)

    # --------------------------------------------------
    # NOTIFICATIONS TABLE
    # --------------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            notification_id INTEGER PRIMARY KEY AUTOINCREMENT,

            student_id INTEGER NOT NULL,

            report_id INTEGER NOT NULL,

            message TEXT NOT NULL,

            is_read INTEGER NOT NULL DEFAULT 0,

            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (student_id)
                REFERENCES users(user_id),

            FOREIGN KEY (report_id)
                REFERENCES reports(report_id)
        )
    """)

    # Save database changes
    connection.commit()

    # Close connection
    connection.close()

    print("=" * 55)
    print("CAMPUSFIX DATABASE SETUP")
    print("=" * 55)

    print("Users table ready!")
    print("Reports table ready!")
    print("Notifications table ready!")

    print("=" * 55)


if __name__ == "__main__":
    create_database()